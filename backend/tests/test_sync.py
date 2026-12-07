from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.cli import EXIT_OK, run_sync
from app.main import app
from app.sync import RadarClient, SyncError, sync_once


@pytest.fixture
def radar():
    return RadarClient("http://testserver", http=TestClient(app))


def _files(folder):
    return [(p.relative_to(folder).as_posix(), p) for p in sorted(folder.rglob("*.md"))]


def test_sync_uploads_new_files_skips_unchanged_and_versions_changed(tmp_path, radar) -> None:
    project = radar.resolve_project("Sync project", create=True)
    (tmp_path / "policy.md").write_text("User data is retained for 30 days.", encoding="utf-8")
    (tmp_path / "faq.md").write_text("User data is retained for 90 days.", encoding="utf-8")

    first = sync_once(radar, project["id"], _files(tmp_path), analyze="deterministic")
    second = sync_once(radar, project["id"], _files(tmp_path), analyze="deterministic")
    (tmp_path / "faq.md").write_text("User data is retained for 30 days.", encoding="utf-8")
    third = sync_once(radar, project["id"], _files(tmp_path), analyze="deterministic")

    assert sorted(first.uploaded) == ["faq.md", "policy.md"]
    assert first.run["new_findings"] == 1
    assert (second.unchanged, second.changed, second.run) == (2, False, None)  # nothing sent, no run
    assert third.updated == ["faq.md"]
    assert third.run["resolved_findings"] == 1
    docs = radar.request("GET", f"/api/projects/{project['id']}/documents")
    assert {d["filename"]: d["version"] for d in docs} == {"policy.md": 1, "faq.md": 2}


def test_sync_reports_or_prunes_files_removed_locally(tmp_path, radar) -> None:
    project = radar.resolve_project("Prune project", create=True)
    (tmp_path / "a.md").write_text("User data is retained for 30 days.", encoding="utf-8")
    (tmp_path / "b.md").write_text("Logs are retained for 90 days.", encoding="utf-8")
    sync_once(radar, project["id"], _files(tmp_path))
    (tmp_path / "b.md").unlink()

    reported = sync_once(radar, project["id"], _files(tmp_path))
    pruned = sync_once(radar, project["id"], _files(tmp_path), prune=True)

    assert reported.missing == ["b.md"] and reported.deleted == []
    assert pruned.deleted == ["b.md"]
    docs = radar.request("GET", f"/api/projects/{project['id']}/documents")
    assert [d["filename"] for d in docs] == ["a.md"]


def test_code_without_facts_is_not_reported_or_resent(tmp_path, radar) -> None:
    project = radar.resolve_project("Code project", create=True)
    helper = tmp_path / "helpers.py"
    helper.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    rejected = {}

    first = sync_once(radar, project["id"], [("helpers.py", helper)], rejected=rejected)
    second = sync_once(radar, project["id"], [("helpers.py", helper)], rejected=rejected)

    assert first.errors == [] and "helpers.py" in rejected
    assert second.unchanged == 1


def test_unknown_project_needs_create(radar) -> None:
    with pytest.raises(SyncError, match="Use --create"):
        radar.resolve_project("Does not exist", create=False)


def test_cli_sync_command(tmp_path, capsys) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "policy.md").write_text("User data is retained for 30 days.", encoding="utf-8")
    args = SimpleNamespace(folder=tmp_path / "docs", server="http://testserver", project="CLI sync",
                           create=True, prune=False, analyze="deterministic", watch=None)

    code = run_sync(args, client=RadarClient("http://testserver", http=TestClient(app)))

    output = capsys.readouterr().out
    assert code == EXIT_OK
    assert "uploaded 1, updated 0, unchanged 0" in output
    assert "+ policy.md" in output
    assert "analysis completed: 0 new" in output

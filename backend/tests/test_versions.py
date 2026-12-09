from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def _project() -> str:
    return client.post("/api/projects", json={"name": "Versions"}).json()["id"]


def _upload(project_id: str, filename: str, text: str):
    return client.post(
        f"/api/projects/{project_id}/sources",
        files={"file": (filename, text.encode(), "text/markdown")},
    )


def test_reupload_creates_a_new_version_and_only_current_versions_are_listed() -> None:
    project_id = _project()
    first = _upload(project_id, "policy.md", "User data is retained for 30 days.").json()
    second = _upload(project_id, "policy.md", "User data is retained for 60 days.").json()

    assert (first["version"], second["version"]) == (1, 2)
    assert second["supersedes_id"] == first["id"]
    current = client.get(f"/api/projects/{project_id}/documents").json()
    assert [(d["filename"], d["version"]) for d in current] == [("policy.md", 2)]
    everything = client.get(
        f"/api/projects/{project_id}/documents", params={"include_superseded": True}
    ).json()
    assert sorted((d["version"], d["superseded"]) for d in everything) == [(1, True), (2, False)]


def test_identical_reupload_is_rejected() -> None:
    project_id = _project()
    _upload(project_id, "policy.md", "User data is retained for 30 days.")

    response = _upload(project_id, "policy.md", "User data is retained for 30 days.")

    assert response.status_code == 400
    assert "identical to its current version" in response.json()["detail"]


def test_fixing_a_document_resolves_its_findings_on_the_next_run() -> None:
    project_id = _project()
    _upload(project_id, "policy.md", "User data is retained for 30 days.")
    _upload(project_id, "faq.md", "User data is retained for 90 days.")
    findings = client.post(f"/api/projects/{project_id}/analyze").json()
    assert len(findings) == 1

    _upload(project_id, "faq.md", "User data is retained for 30 days.")
    findings = client.post(f"/api/projects/{project_id}/analyze").json()

    assert len(findings) == 1
    finding = findings[0]
    assert finding["status"] == "resolved"
    assert finding["outdated"] is True
    assert "'faq.md' version 1 was replaced" in finding["resolution_note"]


def test_confirmed_findings_are_not_auto_resolved() -> None:
    project_id = _project()
    _upload(project_id, "policy.md", "User data is retained for 30 days.")
    _upload(project_id, "faq.md", "User data is retained for 90 days.")
    finding = client.post(f"/api/projects/{project_id}/analyze").json()[0]
    client.patch(f"/api/projects/{project_id}/findings/{finding['id']}", json={"status": "confirmed"})

    _upload(project_id, "faq.md", "User data is retained for 30 days.")
    finding = client.post(f"/api/projects/{project_id}/analyze").json()[0]

    assert finding["status"] == "confirmed"
    assert finding["outdated"] is True


def test_new_version_conflicts_are_detected() -> None:
    project_id = _project()
    _upload(project_id, "policy.md", "User data is retained for 30 days.")
    _upload(project_id, "faq.md", "User data is retained for 30 days.")
    assert client.post(f"/api/projects/{project_id}/analyze").json() == []

    _upload(project_id, "faq.md", "User data is retained for 45 days.")
    findings = client.post(f"/api/projects/{project_id}/analyze").json()

    assert len(findings) == 1
    assert {findings[0]["claim_a"]["value"], findings[0]["claim_b"]["value"]} == {"30 days", "45 days"}


def test_changes_between_versions() -> None:
    project_id = _project()
    _upload(
        project_id,
        "policy.md",
        "User data is retained for 30 days.\n\nPasswords must be at least 8 characters.\n\n"
        "The maximum upload size is 10 MB.",
    )
    second = _upload(
        project_id,
        "policy.md",
        "User data is retained for 30 days.\n\nPasswords must be at least 12 characters.\n\n"
        "Sessions expire after 15 minutes.",
    ).json()

    changes = client.get(f"/api/projects/{project_id}/sources/{second['id']}/changes").json()

    assert changes["version"] == 2 and changes["previous_version"] == 1
    assert changes["unchanged_count"] == 1
    assert [(c["before"]["value"], c["after"]["value"]) for c in changes["changed"]] == [
        ("at least '8 characters'", "at least '12 characters'")
    ]
    assert [c["text"] for c in changes["added"]] == ["Sessions expire after 15 minutes."]
    assert [c["text"] for c in changes["removed"]] == ["The maximum upload size is 10 MB."]


def test_first_version_has_everything_added() -> None:
    project_id = _project()
    first = _upload(project_id, "policy.md", "User data is retained for 30 days.").json()

    changes = client.get(f"/api/projects/{project_id}/sources/{first['id']}/changes").json()

    assert changes["previous_version"] is None
    assert len(changes["added"]) == 1


def test_resolved_issues_sort_last_and_explain_why() -> None:
    project_id = _project()
    _upload(project_id, "policy.md", "User data is retained for 30 days.\n\nPasswords must be at least 12 characters.")
    _upload(project_id, "faq.md", "User data is retained for 90 days.")
    _upload(project_id, "old.md", "Passwords must be at least 8 characters.")
    client.post(f"/api/projects/{project_id}/analyze")

    _upload(project_id, "old.md", "Passwords must be at least 12 characters.")
    client.post(f"/api/projects/{project_id}/analyze")
    groups = client.get(f"/api/projects/{project_id}/finding-groups").json()

    assert [group["status"] for group in groups] == ["needs_review", "resolved"]
    assert groups[0]["resolution_note"] is None
    assert "'old.md' version 1 was replaced" in groups[1]["resolution_note"]


def test_run_history_records_created_and_resolved_findings() -> None:
    project_id = _project()
    _upload(project_id, "policy.md", "User data is retained for 30 days.")
    _upload(project_id, "faq.md", "User data is retained for 90 days.")
    first = client.post(f"/api/projects/{project_id}/analysis-runs").json()

    _upload(project_id, "faq.md", "User data is retained for 30 days.")
    second = client.post(f"/api/projects/{project_id}/analysis-runs").json()

    history = client.get(f"/api/projects/{project_id}/analysis-runs").json()
    assert [run["id"] for run in history] == [second["id"], first["id"]]
    assert (history[1]["new_findings"], history[1]["resolved_findings"]) == (1, 0)
    assert (history[0]["new_findings"], history[0]["resolved_findings"]) == (0, 1)
    finding = client.get(f"/api/projects/{project_id}/findings").json()[0]
    assert (finding["run_id"], finding["resolved_run_id"]) == (first["id"], second["id"])


def test_search_covers_current_versions_only() -> None:
    project_id = _project()
    _upload(project_id, "policy.md", "Retention of user data is 30 days.")
    _upload(project_id, "policy.md", "Retention of user data is 45 days.")
    client.post(f"/api/projects/{project_id}/rules", json={"text": "Retention of user data must be at most 60 days."})

    results = client.get(f"/api/projects/{project_id}/search", params={"query": "retention of user data"}).json()

    assert [r["content"] for r in results] == ["Retention of user data is 45 days."]

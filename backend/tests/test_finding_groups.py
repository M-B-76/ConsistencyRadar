import asyncio
from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage


@pytest.fixture
def service(tmp_path):
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'groups.db').as_posix()}",
        storage=LocalSourceStorage(tmp_path / "storage"),
    )
    yield service
    service.dispose()


def _upload(service, project_id, filename, text):
    upload = UploadFile(
        file=BytesIO(text.encode()), filename=filename, headers=Headers({"content-type": "text/plain"})
    )
    asyncio.run(service.ingest(project_id, upload))


def _analyzed_project(service, documents: dict[str, str]):
    project = service.create_project("Groups")
    for filename, text in documents.items():
        _upload(service, project.id, filename, text)
    service.analyze(project.id)
    return project


def test_one_drifting_value_is_one_issue_with_a_majority(service) -> None:
    documents = {f"policy-{index}.md": "User data is retained for 30 days." for index in range(4)}
    documents["old-faq.md"] = "User data is retained for 90 days."
    project = _analyzed_project(service, documents)

    findings = service.list_findings(project.id)
    groups = service.finding_groups(project.id)

    assert len(findings) == 4  # the outlier conflicts with each agreeing claim
    assert len(groups) == 1
    issue = groups[0]
    assert issue.finding_count == 4
    assert issue.claim_count == 5
    assert [value.claim_count for value in issue.values] == [4, 1]
    assert issue.values[1].filenames == ["old-faq.md"]
    assert "4 claims state '30 days'" in issue.recommendation
    assert "old-faq.md" in issue.recommendation
    assert set(issue.title.split()) == {"data", "retain", "user"}


def test_unrelated_conflicts_are_separate_issues(service) -> None:
    project = _analyzed_project(
        service,
        {
            "a.md": "User data is retained for 30 days. Passwords must be at least 12 characters.",
            "b.md": "User data is retained for 90 days. Passwords must be at least 8 characters.",
        },
    )

    assert len(service.finding_groups(project.id)) == 2


def test_group_status_updates_every_member(service) -> None:
    documents = {f"p{index}.md": "User data is retained for 30 days." for index in range(3)}
    documents["x.md"] = "User data is retained for 90 days."
    project = _analyzed_project(service, documents)
    group = service.finding_groups(project.id)[0]

    updated = service.update_group_status(project.id, group.id, "dismissed")

    assert updated.status == "dismissed"
    assert {finding.status for finding in service.list_findings(project.id)} == {"dismissed"}
    with pytest.raises(KeyError):
        service.update_group_status(project.id, "issue-missing", "dismissed")


def test_findings_carry_recommendations(service) -> None:
    project = _analyzed_project(
        service,
        {
            "requirements.md": "Personal data must not be retained for more than 30 days.",
            "implementation.md": "Personal data is retained for 90 days.",
        },
    )

    finding = service.list_findings(project.id)[0]

    assert "maximum" in finding.recommendation
    assert "implementation.md" in finding.recommendation


def test_two_rules_recommend_choosing_an_authority(service) -> None:
    project = _analyzed_project(
        service,
        {
            "policy-a.md": "Passwords must be at least 12 characters.",
            "policy-b.md": "Passwords must be at least 8 characters.",
        },
    )

    finding = service.list_findings(project.id)[0]
    group = service.finding_groups(project.id)[0]

    assert "authoritative" in finding.recommendation
    assert "without a clear majority" in group.recommendation

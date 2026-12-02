import asyncio
from io import BytesIO

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.main import app
from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage

client = TestClient(app)


@pytest.fixture
def service(tmp_path):
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'rules.db').as_posix()}",
        storage=LocalSourceStorage(tmp_path / "storage"),
    )
    yield service
    service.dispose()


def _project(service, documents: dict[str, str]):
    project = service.create_project("Rules")
    for filename, text in documents.items():
        upload = UploadFile(
            file=BytesIO(text.encode()), filename=filename, headers=Headers({"content-type": "text/plain"})
        )
        asyncio.run(service.ingest(project.id, upload))
    return project


def _violations(service, project_id):
    service.analyze(project_id)
    return [f for f in service.list_findings(project_id) if f.finding_type == "compliance_violation"]


@pytest.mark.parametrize(
    ("rule", "document", "violates"),
    [
        ("Passwords must be at least 12 characters.", "Minimum password length = 8", True),
        ("Passwords must be at least 12 characters.", "Passwords must be at least 16 characters.", False),
        ("Passwords must be at least 12 characters.", "Passwords must be at least 12 characters.", False),
        ("Personal data must not be retained for more than 30 days.", "Personal data is retained for 90 days.", True),
        ("Personal data must not be retained for more than 30 days.", "Personal data is retained for 14 days.", False),
        ("Personal data must not be retained for more than 30 days.", "Personal data is retained for 1 month.", False),
        ("TLS 1.2 is the minimum required protocol version.", "The gateway accepts TLS 1.0 connections.", True),
        ("Sessions must expire after 15 minutes.", "Sessions expire after 1 hour.", True),
        ("Audit logs must be retained for at least 1 year.", "Access logs are retained for 30 days.", False),
    ],
)
def test_rule_semantics(service, rule, document, violates) -> None:
    project = _project(service, {"doc.md": document})
    service.create_rule(project.id, rule)

    assert bool(_violations(service, project.id)) is violates


def test_violation_links_rule_and_evidence(service) -> None:
    project = _project(service, {"config.md": "Minimum password length = 8"})
    rule = service.create_rule(project.id, "Passwords must be at least 12 characters.", "CRITICAL")

    violation = _violations(service, project.id)[0]

    assert violation.severity == "CRITICAL"
    assert violation.claim_a.text == rule.text
    assert violation.claim_a.filename == "compliance-rules.txt"
    assert violation.claim_b.filename == "config.md"
    assert "at least '12 characters'" in violation.explanation
    assert "compliance exception" in violation.recommendation
    group = service.finding_groups(project.id)[0]
    assert group.finding_types == ["compliance_violation"]


def test_rules_are_not_compared_as_document_claims(service) -> None:
    project = _project(service, {"doc.md": "Passwords must be at least 16 characters."})
    service.create_rule(project.id, "Passwords must be at least 12 characters.")

    service.analyze(project.id)

    assert service.list_findings(project.id) == []
    assert [doc.filename for doc in service.list_documents(project.id)] == ["doc.md"]


def test_unparseable_rule_is_rejected_with_guidance(service) -> None:
    project = _project(service, {})

    with pytest.raises(ValueError, match="at least 12 characters"):
        service.create_rule(project.id, "Be careful with passwords.")


def test_disabled_rules_are_skipped_and_deleted_rules_remove_findings(service) -> None:
    project = _project(service, {"config.md": "Minimum password length = 8"})
    rule = service.create_rule(project.id, "Passwords must be at least 12 characters.")

    service.update_rule(project.id, rule.id, enabled=False, severity=None)
    assert _violations(service, project.id) == []

    service.update_rule(project.id, rule.id, enabled=True, severity="LOW")
    assert _violations(service, project.id)[0].severity == "LOW"

    assert service.delete_rule(project.id, rule.id) == 1
    assert service.list_rules(project.id) == []
    assert service.list_findings(project.id) == []


def test_rules_api_round_trip() -> None:
    project_id = client.post("/api/projects", json={"name": "Rules API"}).json()["id"]

    created = client.post(
        f"/api/projects/{project_id}/rules",
        json={"text": "Passwords must be at least 12 characters.", "severity": "HIGH"},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["bound"] == "min"
    assert body["normalized_value"] == "12"

    assert client.post(f"/api/projects/{project_id}/rules", json={"text": "Be nice."}).status_code == 400
    assert client.post(
        f"/api/projects/{project_id}/rules", json={"text": "Passwords must be long.", "severity": "URGENT"}
    ).status_code == 422

    listed = client.get(f"/api/projects/{project_id}/rules").json()
    assert [rule["id"] for rule in listed] == [body["id"]]

    patched = client.patch(f"/api/projects/{project_id}/rules/{body['id']}", json={"enabled": False})
    assert patched.json()["enabled"] is False

    assert client.delete(f"/api/projects/{project_id}/rules/{body['id']}").status_code == 204
    assert client.delete(f"/api/projects/{project_id}/rules/{body['id']}").status_code == 404

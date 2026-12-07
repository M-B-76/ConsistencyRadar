import asyncio
from io import BytesIO

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from starlette.datastructures import Headers

from app.main import app
from app.models.entities import AnalysisRun, Chunk, Claim, Document, Finding, Project, Rule, Source
from app.services.ingestion.service import ActiveRunError, IngestionService
from app.services.storage.local import LocalSourceStorage

client = TestClient(app)


@pytest.fixture
def service(tmp_path):
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'delete.db').as_posix()}", storage=LocalSourceStorage(tmp_path / "storage")
    )
    service.storage_root = tmp_path / "storage"
    yield service
    service.dispose()


def _upload(service, project_id, filename, text):
    upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                        headers=Headers({"content-type": "text/markdown"}))
    return asyncio.run(service.ingest(project_id, upload))


def _count(service, model, **filters) -> int:
    with service._session_factory() as session:
        statement = select(func.count()).select_from(model)
        for name, value in filters.items():
            statement = statement.where(getattr(model, name) == value)
        return session.scalar(statement)


def _project_with_findings(service, name="Delete me"):
    project = service.create_project(name)
    _upload(service, project.id, "a.md", "User data is retained for 30 days.")
    _upload(service, project.id, "b.md", "User data is retained for 90 days.\n\nMinimum password length = 8")
    service.create_rule(project.id, "Passwords must be at least 12 characters.")
    service.analyze(project.id)
    return project


def test_deleting_a_project_removes_everything_and_its_files(service) -> None:
    keep = _project_with_findings(service, "Keep me")
    gone = _project_with_findings(service, "Delete me")
    before_keep = len(service.list_findings(keep.id))

    counts = service.delete_project(gone.id)

    assert counts["findings"] >= 2
    assert _count(service, Project, id=gone.id) == 0
    assert _count(service, Source, project_id=gone.id) == 0
    assert _count(service, Finding, project_id=gone.id) == 0
    assert _count(service, Rule, project_id=gone.id) == 0
    assert not (service.storage_root / "projects" / gone.id).exists()
    # The other project is untouched, and no orphan rows remain.
    assert len(service.list_findings(keep.id)) == before_keep
    assert _count(service, Document) == 3  # a.md, b.md, and the rules document of "Keep me"
    with service._session_factory() as session:
        orphan_chunks = session.scalar(
            select(func.count()).select_from(Chunk).where(~Chunk.document_id.in_(select(Document.id)))
        )
        orphan_claims = session.scalar(
            select(func.count()).select_from(Claim).where(~Claim.chunk_id.in_(select(Chunk.id)))
        )
    assert (orphan_chunks, orphan_claims) == (0, 0)


def test_deleting_a_source_removes_its_findings_and_file(service) -> None:
    project = _project_with_findings(service)
    source = next(d for d in service.list_documents(project.id) if d.filename == "b.md")
    with service._session_factory() as session:
        key = session.get(Source, source.source_id).storage_key

    service.delete_source(project.id, source.source_id)

    assert [d.filename for d in service.list_documents(project.id)] == ["a.md"]
    assert service.list_findings(project.id) == []  # both findings involved b.md
    assert len(service.list_rules(project.id)) == 1  # rules are kept
    assert not (service.storage_root / key).exists()


def test_deleting_the_current_version_restores_the_previous_one(service) -> None:
    project = service.create_project("Versions")
    _upload(service, project.id, "policy.md", "User data is retained for 30 days.")
    second = _upload(service, project.id, "policy.md", "User data is retained for 60 days.")

    service.delete_source(project.id, second.id)

    current = service.list_documents(project.id)
    assert [(d.filename, d.version, d.superseded) for d in current] == [("policy.md", 1, False)]


def test_deleting_all_versions(service) -> None:
    project = service.create_project("All versions")
    _upload(service, project.id, "policy.md", "User data is retained for 30 days.")
    second = _upload(service, project.id, "policy.md", "User data is retained for 60 days.")

    counts = service.delete_source(project.id, second.id, all_versions=True)

    assert counts["sources"] == 2
    assert service.list_documents(project.id, include_superseded=True) == []


def test_deletion_is_refused_while_an_analysis_runs(service) -> None:
    project = _project_with_findings(service)
    service.create_analysis_run(project.id, "deterministic")

    with pytest.raises(ActiveRunError):
        service.delete_project(project.id)
    assert _count(service, AnalysisRun, project_id=project.id) == 1


def test_rules_source_cannot_be_deleted_as_a_document(service) -> None:
    project = _project_with_findings(service)
    with service._session_factory() as session:
        rules_source = session.scalar(
            select(Source.id).where(Source.project_id == project.id, Source.source_type == "rules")
        )

    with pytest.raises(KeyError):
        service.delete_source(project.id, rules_source)


def test_delete_api() -> None:
    project_id = client.post("/api/projects", json={"name": "API delete"}).json()["id"]
    source = client.post(
        f"/api/projects/{project_id}/sources", files={"file": ("a.md", b"User data is retained for 30 days.", "text/markdown")}
    ).json()

    assert client.delete(f"/api/projects/{project_id}/sources/{source['id']}").status_code == 200
    assert client.delete(f"/api/projects/{project_id}/sources/{source['id']}").status_code == 404
    response = client.delete(f"/api/projects/{project_id}")
    assert response.status_code == 200
    assert client.get(f"/api/projects/{project_id}").status_code == 404

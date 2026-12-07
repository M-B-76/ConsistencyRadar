from fastapi.testclient import TestClient

from app.main import app
from app.services.ingestion.service import IngestionService


client = TestClient(app)


def test_health_check() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_check_reports_an_unavailable_database(monkeypatch) -> None:
    from app.api.routes import ingestion_service

    monkeypatch.setattr(ingestion_service, "database_available", lambda: False)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"


def test_root_points_to_api_resources() -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.json()["docs"] == "/docs"


def test_cors_allows_local_frontend() -> None:
    response = client.get(
        "/health",
        headers={"Origin": "http://localhost:5500"},
    )

    assert response.headers["access-control-allow-origin"] == "http://localhost:5500"


def test_create_project_and_upload_markdown() -> None:
    project_response = client.post("/api/projects", json={"name": "Demo"})
    project_id = project_response.json()["id"]

    response = client.post(
        f"/api/projects/{project_id}/sources",
        files={"file": ("policy.md", b"# Retention\nData is retained for 30 days.", "text/markdown")},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["source_type"] == "markdown"
    assert body["file_size"] == len(b"# Retention\nData is retained for 30 days.")
    assert body["download_url"].endswith(f"/sources/{body['id']}/download")
    assert body["documents"][0]["content"] == "# Retention\nData is retained for 30 days."
    assert len(body["documents"][0]["content_hash"]) == 64

    download = client.get(body["download_url"])
    assert download.status_code == 200
    assert download.content == b"# Retention\nData is retained for 30 days."

    documents = client.get(f"/api/projects/{project_id}/documents")
    assert documents.status_code == 200
    assert documents.json()[0]["id"] == body["documents"][0]["id"]

    chunks = client.get(
        f"/api/projects/{project_id}/documents/{body['documents'][0]['id']}/chunks"
    )
    assert chunks.status_code == 200
    assert chunks.json()[0]["content"] == "# Retention\nData is retained for 30 days."
    assert chunks.json()[0]["start_offset"] == 0

    search = client.get(
        f"/api/projects/{project_id}/search",
        params={"query": "retention 30 days"},
    )
    assert search.status_code == 200
    assert search.json()[0]["filename"] == "policy.md"
    assert search.json()[0]["score"] > 0

    claims = client.get(
        f"/api/projects/{project_id}/documents/{body['documents'][0]['id']}/claims"
    )
    assert claims.status_code == 200
    assert claims.json()[0]["value"] == "30 days"


def test_analysis_returns_evidence_backed_finding() -> None:
    project_id = client.post("/api/projects", json={"name": "Analysis"}).json()["id"]
    for filename, content in (
        ("privacy.md", b"User data is retained for 30 days."),
        ("data-policy.md", b"User data is retained for 90 days."),
    ):
        client.post(
            f"/api/projects/{project_id}/sources",
            files={"file": (filename, content, "text/markdown")},
        )

    response = client.post(f"/api/projects/{project_id}/analyze")

    assert response.status_code == 200
    assert len(response.json()) == 1
    finding = response.json()[0]
    assert finding["finding_type"] == "contradiction"
    assert finding["claim_a"]["value"] == "30 days"
    assert finding["claim_b"]["value"] == "90 days"
    assert finding["claim_a"]["download_url"].endswith(
        f"/sources/{finding['claim_a']['source_id']}/download"
    )
    assert finding["status"] == "needs_review"

    repeated = client.post(f"/api/projects/{project_id}/analyze")
    assert len(repeated.json()) == 1

    finding_id = finding["id"]
    updated = client.patch(
        f"/api/projects/{project_id}/findings/{finding_id}",
        json={"status": "confirmed"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "confirmed"

    invalid = client.patch(
        f"/api/projects/{project_id}/findings/{finding_id}",
        json={"status": "invalid"},
    )
    assert invalid.status_code == 422

    summary = client.get(f"/api/projects/{project_id}/findings/summary")
    assert summary.status_code == 200
    assert summary.json() == {
        "total": 1,
        "by_severity": {"HIGH": 1},
        "by_status": {"confirmed": 1},
    }


def test_upload_rejects_unsupported_files() -> None:
    project_id = client.post("/api/projects", json={"name": "Demo"}).json()["id"]

    response = client.post(
        f"/api/projects/{project_id}/sources",
        files={"file": ("policy.exe", b"content", "application/octet-stream")},
    )

    assert response.status_code == 400
    assert "Unsupported file type" in response.json()["detail"]


def test_documents_persist_across_service_instances(tmp_path) -> None:
    database_url = f"sqlite:///{tmp_path / 'test.db'}"
    first_service = IngestionService(database_url)
    project = first_service.create_project("Persistent project")

    import asyncio
    from fastapi import UploadFile
    from io import BytesIO
    from starlette.datastructures import Headers

    upload = UploadFile(
        file=BytesIO(b"Retention is 30 days."),
        filename="policy.txt",
        headers=Headers({"content-type": "text/plain"}),
    )
    source = asyncio.run(first_service.ingest(project.id, upload))
    document_id = source.documents[0].id

    second_service = IngestionService(database_url)
    document = second_service.get_document(project.id, document_id)

    assert document.content == "Retention is 30 days."


def test_overlapping_chunks_do_not_duplicate_claims(tmp_path) -> None:
    import asyncio
    from fastapi import UploadFile
    from io import BytesIO
    from starlette.datastructures import Headers
    from app.services.storage.local import LocalSourceStorage

    service = IngestionService(
        f"sqlite:///{(tmp_path / 'chunks.db').as_posix()}",
        storage=LocalSourceStorage(tmp_path / "storage"),
    )
    # ~40 sentences in one paragraph: forces several overlapping chunks.
    sentences = [f"Queue {index} messages are retained for {index + 1} days." for index in range(40)]
    text = " ".join(sentences)
    project = service.create_project("Overlap")
    upload = UploadFile(file=BytesIO(text.encode()), filename="long.txt",
                        headers=Headers({"content-type": "text/plain"}))

    source = asyncio.run(service.ingest(project.id, upload))
    document_id = source.documents[0].id
    claims = service.list_claims(project.id, document_id)
    chunks = service.list_chunks(project.id, document_id)
    service.dispose()

    assert len(chunks) > 1
    assert len(claims) == 40
    assert [claim.text for claim in claims] == sentences
    for claim in claims:
        assert text[claim.start_offset : claim.end_offset] == claim.text


def test_projects_can_be_listed_and_reopened() -> None:
    created = client.post("/api/projects", json={"name": "Reopen me"}).json()

    listed = client.get("/api/projects").json()
    fetched = client.get(f"/api/projects/{created['id']}")

    assert listed[0]["id"] == created["id"]  # newest first
    assert fetched.json()["name"] == "Reopen me"
    assert client.get("/api/projects/missing").status_code == 404


def test_dashboard_is_served_by_the_api() -> None:
    assert client.get("/").json()["dashboard"] == "/app/"
    page = client.get("/app/")
    assert page.status_code == 200
    assert "<title>Consistency Radar</title>" in page.text
    assert client.get("/app/app.js").status_code == 200
    assert client.get("/app", follow_redirects=False).headers["location"] == "/app/"

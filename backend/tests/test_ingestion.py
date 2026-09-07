from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_health_check() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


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
    assert body["documents"][0]["content"] == "# Retention\nData is retained for 30 days."
    assert len(body["documents"][0]["content_hash"]) == 64


def test_upload_rejects_unsupported_files() -> None:
    project_id = client.post("/api/projects", json={"name": "Demo"}).json()["id"]

    response = client.post(
        f"/api/projects/{project_id}/sources",
        files={"file": ("policy.docx", b"content", "application/octet-stream")},
    )

    assert response.status_code == 400
    assert "Unsupported file type" in response.json()["detail"]

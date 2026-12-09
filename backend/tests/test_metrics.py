from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_metrics_report_requests_and_database_counts() -> None:
    project = client.post("/api/projects", json={"name": "Metrics <secret name>"}).json()
    for name, text in {"a.md": b"User data is retained for 30 days.", "b.md": b"User data is retained for 90 days."}.items():
        client.post(f"/api/projects/{project['id']}/sources", files={"file": (name, text, "text/markdown")})
    client.post(f"/api/projects/{project['id']}/analysis-runs")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    assert "# TYPE radar_http_requests_total counter" in body
    assert 'radar_http_requests_total{method="POST",status="2xx"}' in body
    assert 'radar_findings{status="needs_review",severity="HIGH"}' in body
    assert 'radar_analysis_runs{status="completed",provider="deterministic"}' in body
    assert "secret name" not in body and "retained" not in body


def test_metrics_need_the_token_in_token_mode(monkeypatch) -> None:
    monkeypatch.setenv("API_TOKEN", "metrics-test-token")
    protected = TestClient(app)

    assert protected.get("/metrics").status_code == 401
    assert protected.get("/metrics", headers={"Authorization": "Bearer metrics-test-token"}).status_code == 200

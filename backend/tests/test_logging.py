import json
import logging

from fastapi.testclient import TestClient

from app.core.logging import JsonFormatter
from app.main import app

client = TestClient(app)
SECRET_TEXT = "Quarterly retention of zebra records is 30 days."


def test_requests_and_analysis_are_logged_without_document_content(caplog) -> None:
    caplog.set_level(logging.INFO, logger="consistency_radar")
    project_id = client.post("/api/projects", json={"name": "Logged"}).json()["id"]
    client.post(
        f"/api/projects/{project_id}/sources",
        files={"file": ("private-name.md", SECRET_TEXT.encode(), "text/markdown")},
    )
    client.post(f"/api/projects/{project_id}/analysis-runs?token=should-not-appear")

    events = {record.getMessage(): record for record in caplog.records}
    assert {"request", "source ingested", "analysis started", "analysis completed"} <= set(events)
    assert events["source ingested"].claims == 1
    requests = [r for r in caplog.records if r.getMessage() == "request"]
    assert any(r.method == "POST" and r.status == 202 for r in requests)
    everything = "\n".join(json.dumps(vars(r), default=str) for r in caplog.records)
    assert "zebra" not in everything
    assert "private-name" not in everything
    assert "should-not-appear" not in everything  # query strings are not logged


def test_json_formatter_includes_extra_fields() -> None:
    record = logging.LogRecord("consistency_radar.http", logging.INFO, "", 0, "request", (), None)
    record.status = 200

    payload = json.loads(JsonFormatter().format(record))

    assert payload["event"] == "request"
    assert payload["status"] == 200
    assert payload["level"] == "info"

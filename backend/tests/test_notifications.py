import asyncio
import json
from io import BytesIO

import httpx
import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services import notifications
from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage


@pytest.fixture
def sent():
    return []


@pytest.fixture
def service(tmp_path, sent, monkeypatch):
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "https://hooks.example.test/T000/B000")
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://radar.local:8010")
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'notify.db').as_posix()}",
        storage=LocalSourceStorage(tmp_path / "storage"),
        notifier=lambda message, url: sent.append((url, message)) or True,
    )
    yield service
    service.dispose()


def _run(service, documents: dict[str, str], name="Notify"):
    project = service.create_project(name)
    for filename, text in documents.items():
        upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                            headers=Headers({"content-type": "text/markdown"}))
        asyncio.run(service.ingest(project.id, upload))
    run = service.create_analysis_run(project.id, "deterministic")
    service.execute_analysis_run(run.id)
    return project, run


CONFLICT = {"a.md": "User data is retained for 30 days.", "b.md": "User data is retained for 90 days."}


def test_new_high_findings_send_a_message_without_document_text(service, sent) -> None:
    project, run = _run(service, CONFLICT)

    assert len(sent) == 1
    url, message = sent[0]
    assert url == "https://hooks.example.test/T000/B000"
    assert message["new_findings"] == 1 and message["by_severity"] == {"HIGH": 1}
    assert message["run_id"] == run.id
    assert f"http://radar.local:8010/app/?project={project.id}" in message["text"]
    assert "retained" not in json.dumps(message)  # no document text by default


def test_text_is_included_only_when_enabled(service, sent, monkeypatch) -> None:
    monkeypatch.setenv("NOTIFY_INCLUDE_TEXT", "true")

    _run(service, CONFLICT)

    assert "User data is retained for 30 days." in sent[0][1]["text"]
    assert sent[0][1]["findings"][0]["severity"] == "HIGH"


def test_nothing_is_sent_below_the_threshold_or_without_new_findings(service, sent, monkeypatch) -> None:
    monkeypatch.setenv("NOTIFY_MIN_SEVERITY", "CRITICAL")
    _run(service, CONFLICT, "Below threshold")
    monkeypatch.setenv("NOTIFY_MIN_SEVERITY", "HIGH")
    _run(service, {"a.md": "User data is retained for 30 days."}, "No findings")

    assert sent == []


def test_no_webhook_configured_sends_nothing(service, sent, monkeypatch) -> None:
    monkeypatch.delenv("NOTIFY_WEBHOOK_URL")

    _run(service, CONFLICT)

    assert sent == []


def test_a_failing_webhook_does_not_fail_the_run(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "https://hooks.example.test/broken")
    broken = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    service = IngestionService(
        f"sqlite:///{(tmp_path / 'broken.db').as_posix()}",
        storage=LocalSourceStorage(tmp_path / "storage"),
        notifier=lambda message, url: notifications.send(message, url, client=broken),
    )
    try:
        project, run = _run(service, CONFLICT)
        assert service.get_analysis_run(project.id, run.id).status == "completed"
    finally:
        service.dispose()

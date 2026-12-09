import asyncio
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.cli import EXIT_OK, run_worker
from app.main import app
from app.models.entities import AnalysisRun
from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage


@pytest.fixture
def make_service(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CLAIM_EXTRACTION", "false")
    monkeypatch.setenv("UNSUPPORTED_CLAIM_CHECK", "false")
    services = []

    def factory(llm=None):
        service = IngestionService(
            f"sqlite:///{(tmp_path / 'worker.db').as_posix()}",
            storage=LocalSourceStorage(tmp_path / "storage"),
            llm_factory=lambda _provider: llm,
        )
        services.append(service)
        return service

    yield factory
    for service in services:
        service.dispose()


def _project(service):
    project = service.create_project("Worker")
    for filename, text in {"a.md": "User data is retained for 30 days.", "b.md": "User data is retained for 90 days."}.items():
        upload = UploadFile(file=BytesIO(text.encode()), filename=filename, headers=Headers({"content-type": "text/markdown"}))
        asyncio.run(service.ingest(project.id, upload))
    return project


def _age(service, run_id, hours=2):
    with service.sessions() as session:
        run = session.get(AnalysisRun, run_id)
        run.updated_at = datetime.now(timezone.utc) - timedelta(hours=hours)
        session.commit()


def test_a_run_is_claimed_once(make_service) -> None:
    service = make_service()
    project = _project(service)
    run = service.create_analysis_run(project.id, "deterministic")

    assert service.claim_next_run("worker-a") == run.id
    assert service.claim_next_run("worker-b") is None
    service.execute_analysis_run(run.id)  # inline path: already claimed, does nothing
    assert service.get_analysis_run(project.id, run.id).status == "running"

    service.execute_claimed_run(run.id, "worker-a")
    finished = service.get_analysis_run(project.id, run.id)
    assert (finished.status, finished.attempts, finished.finding_count) == ("completed", 1, 1)


def test_queued_runs_can_be_cancelled(make_service) -> None:
    service = make_service()
    project = _project(service)
    run = service.create_analysis_run(project.id, "deterministic")

    cancelled = service.cancel_analysis_run(project.id, run.id)

    assert cancelled.status == "cancelled"
    assert service.claim_next_run("worker") is None
    with pytest.raises(ValueError, match="already cancelled"):
        service.cancel_analysis_run(project.id, run.id)


def test_running_runs_stop_at_the_next_progress_update(make_service, monkeypatch) -> None:
    monkeypatch.setenv("CLAIM_SIMILARITY_THRESHOLD", "0")  # the paraphrase pair goes to the model
    holder = {}

    class CancellingLLM:
        model_name = "cancelling"

        def complete(self, messages):
            # Simulate the user pressing Cancel while the model is working.
            holder["service"].cancel_analysis_run(holder["project"], holder["run"])
            return json.dumps({"relationship": "unrelated", "severity": "INFO", "confidence": 0.5,
                               "explanation": "-", "conflict": ""})

    service = make_service(CancellingLLM())
    project = service.create_project("Cancel while running")
    for filename, text in {"a.md": "User data is retained for 30 days.",
                           "b.md": "Customer records are kept for 90 days."}.items():
        upload = UploadFile(file=BytesIO(text.encode()), filename=filename, headers=Headers({"content-type": "text/markdown"}))
        asyncio.run(service.ingest(project.id, upload))
    run = service.create_analysis_run(project.id, "ollama")
    holder.update(service=service, project=project.id, run=run.id)

    service.execute_analysis_run(run.id)

    stopped = service.get_analysis_run(project.id, run.id)
    assert stopped.status == "cancelled"
    assert "cancelled" in stopped.error


def test_stale_runs_are_requeued_then_failed(make_service, monkeypatch) -> None:
    monkeypatch.setenv("ANALYSIS_TIMEOUT_SECONDS", "60")
    service = make_service()
    project = _project(service)
    run = service.create_analysis_run(project.id, "deterministic")

    assert service.claim_next_run("lost-worker") == run.id
    _age(service, run.id)
    assert service.requeue_stale_runs() == 1
    requeued = service.get_analysis_run(project.id, run.id)
    assert requeued.status == "queued" and "lost-worker" in requeued.error

    assert service.claim_next_run("lost-again") == run.id
    _age(service, run.id)
    service.requeue_stale_runs()
    assert service.get_analysis_run(project.id, run.id).status == "failed"


def test_worker_mode_api_only_queues_and_the_worker_runs(make_service, monkeypatch) -> None:
    monkeypatch.setenv("RUN_EXECUTION", "worker")
    client = TestClient(app)
    project = client.post("/api/projects", json={"name": "Queued"}).json()
    for name, text in {"a.md": b"User data is retained for 30 days.", "b.md": b"User data is retained for 90 days."}.items():
        client.post(f"/api/projects/{project['id']}/sources", files={"file": (name, text, "text/markdown")})

    run = client.post(f"/api/projects/{project['id']}/analysis-runs").json()
    assert client.get(f"/api/projects/{project['id']}/analysis-runs/{run['id']}").json()["status"] == "queued"

    from app.api.routes import ingestion_service

    code = run_worker(SimpleNamespace(name="test-worker", poll=0.01, once=True), service=ingestion_service)

    assert code == EXIT_OK
    done = client.get(f"/api/projects/{project['id']}/analysis-runs/{run['id']}").json()
    assert (done["status"], done["finding_count"]) == ("completed", 1)


def test_cancel_api() -> None:
    client = TestClient(app)
    project = client.post("/api/projects", json={"name": "Cancel API"}).json()
    run = client.post(f"/api/projects/{project['id']}/analysis-runs").json()  # inline: completes at once

    response = client.post(f"/api/projects/{project['id']}/analysis-runs/{run['id']}/cancel")

    assert response.status_code == 409

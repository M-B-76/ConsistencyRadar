import asyncio
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.main import app
from app.models.entities import AnalysisRun
from app.services.ingestion.service import ActiveRunError, IngestionService
from app.services.storage.local import LocalSourceStorage


client = TestClient(app)


class FakeLLM:
    """Answers every comparison with the configured relationship and counts calls."""

    model_name = "fake-model"

    def __init__(self, relationship: str = "contradiction", raw: str | None = None, error=None):
        self.relationship = relationship
        self.raw = raw
        self.error = error
        self.calls = 0

    def complete(self, messages):
        self.calls += 1
        if self.error:
            raise self.error
        if self.raw is not None:
            return self.raw
        return json.dumps(
            {
                "relationship": self.relationship,
                "conflict": "" if self.relationship == "unrelated" else "30 days vs 90 days",
                "severity": "HIGH",
                "confidence": 0.9,
                "explanation": "The values differ.",
            }
        )


@pytest.fixture
def make_service(tmp_path, monkeypatch):
    # These tests count comparison calls; LLM claim extraction has its own tests.
    monkeypatch.setenv("LLM_CLAIM_EXTRACTION", "false")
    services = []

    def factory(llm=None):
        service = IngestionService(
            f"sqlite:///{(tmp_path / 'runs.db').as_posix()}",
            storage=LocalSourceStorage(tmp_path / "storage"),
            llm_factory=lambda _provider: llm,
        )
        services.append(service)
        return service

    yield factory
    for service in services:
        service.dispose()


def _upload(service, project_id, filename, text):
    upload = UploadFile(
        file=BytesIO(text.encode()), filename=filename, headers=Headers({"content-type": "text/plain"})
    )
    return asyncio.run(service.ingest(project_id, upload))


def _project_with_conflict(service):
    """Two claims the deterministic rules flag on their own."""
    project = service.create_project("Runs")
    _upload(service, project.id, "a.txt", "User data is retained for 30 days.")
    _upload(service, project.id, "b.txt", "User data is retained for 90 days.")
    return project


def _project_with_paraphrase(service, monkeypatch):
    """Two claims only a semantic comparison can relate."""
    monkeypatch.setenv("CLAIM_SIMILARITY_THRESHOLD", "0")
    project = service.create_project("Paraphrase")
    _upload(service, project.id, "a.txt", "User data is retained for 30 days.")
    _upload(service, project.id, "b.txt", "Customer records are kept for 90 days.")
    return project


def test_analysis_run_is_queued_and_can_be_read():
    project = client.post("/api/projects", json={"name": "Run test"}).json()

    response = client.post(
        f"/api/projects/{project['id']}/analysis-runs?provider=deterministic"
    )

    assert response.status_code == 202
    run = response.json()
    assert run["project_id"] == project["id"]

    stored = client.get(f"/api/projects/{project['id']}/analysis-runs/{run['id']}")
    assert stored.status_code == 200
    # TestClient runs background tasks before returning, so the run has finished.
    assert stored.json()["status"] == "completed"
    assert stored.json()["phase"] == "completed"
    assert set(stored.json()["timings"]) >= {"loading_claims", "deterministic", "saving_findings"}


def test_deterministic_run_reports_counts(make_service):
    service = make_service()
    project = _project_with_conflict(service)

    run = service.create_analysis_run(project.id, "deterministic")
    service.execute_analysis_run(run.id)
    stored = service.get_analysis_run(project.id, run.id)

    assert stored.status == "completed"
    assert stored.claim_count == 2
    assert stored.finding_count == 1


def test_second_run_is_rejected_while_one_is_active(make_service):
    service = make_service()
    project = service.create_project("Busy")
    first = service.create_analysis_run(project.id, "deterministic")

    with pytest.raises(ActiveRunError) as error:
        service.create_analysis_run(project.id, "deterministic")

    assert error.value.run.id == first.id


def test_api_returns_409_with_active_run_id():
    project = client.post("/api/projects", json={"name": "Conflict"}).json()
    from app.api.routes import ingestion_service

    active = ingestion_service.create_analysis_run(project["id"], "deterministic")

    response = client.post(f"/api/projects/{project['id']}/analysis-runs")

    assert response.status_code == 409
    assert response.json()["detail"]["run_id"] == active.id
    ingestion_service.execute_analysis_run(active.id)


def test_stale_active_run_is_abandoned(make_service, monkeypatch):
    service = make_service()
    project = service.create_project("Stale")
    stale = service.create_analysis_run(project.id, "deterministic")
    with service._session_factory() as session:
        run = session.get(AnalysisRun, stale.id)
        run.updated_at = datetime.now(timezone.utc) - timedelta(hours=2)
        session.commit()
    monkeypatch.setenv("ANALYSIS_TIMEOUT_SECONDS", "60")

    fresh = service.create_analysis_run(project.id, "deterministic")

    assert fresh.id != stale.id
    assert service.get_analysis_run(project.id, stale.id).status == "failed"


def test_interrupted_runs_are_recovered_at_startup(make_service):
    service = make_service()
    project = service.create_project("Restart")
    run = service.create_analysis_run(project.id, "deterministic")

    assert service.recover_interrupted_runs() == 1
    recovered = service.get_analysis_run(project.id, run.id)
    assert recovered.status == "failed"
    assert "restarted" in recovered.error


def test_llm_decisions_are_cached_across_runs(make_service, monkeypatch):
    llm = FakeLLM()
    service = make_service(llm)
    project = _project_with_paraphrase(service, monkeypatch)

    first = service.create_analysis_run(project.id, "ollama")
    service.execute_analysis_run(first.id)
    first_run = service.get_analysis_run(project.id, first.id)
    calls_after_first = llm.calls

    second = service.create_analysis_run(project.id, "ollama")
    service.execute_analysis_run(second.id)
    second_run = service.get_analysis_run(project.id, second.id)

    assert first_run.status == "completed"
    assert first_run.compared_pair_count == calls_after_first >= 1
    assert first_run.progress_current == first_run.progress_total == first_run.candidate_pair_count
    assert "llm_request_mean" in first_run.timings
    assert llm.calls == calls_after_first, "second run must not call the model again"
    assert second_run.cached_pair_count == first_run.compared_pair_count
    assert second_run.finding_count == 1


def test_connection_failure_fails_run_with_message(make_service, monkeypatch):
    service = make_service(FakeLLM(error=RuntimeError("Cannot connect to Ollama chat at http://x.")))
    project = _project_with_paraphrase(service, monkeypatch)

    run = service.create_analysis_run(project.id, "ollama")
    service.execute_analysis_run(run.id)
    stored = service.get_analysis_run(project.id, run.id)

    assert stored.status == "failed"
    assert "Cannot connect" in stored.error
    assert stored.phase == "semantic"


def test_invalid_json_for_every_pair_fails_run(make_service, monkeypatch):
    service = make_service(FakeLLM(raw="not json"))
    project = _project_with_paraphrase(service, monkeypatch)

    run = service.create_analysis_run(project.id, "ollama")
    service.execute_analysis_run(run.id)
    stored = service.get_analysis_run(project.id, run.id)

    assert stored.status == "failed"
    assert "invalid JSON" in stored.error


def test_timeout_saves_progress_and_explains(make_service, monkeypatch):
    service = make_service(FakeLLM())
    project = _project_with_paraphrase(service, monkeypatch)
    monkeypatch.setenv("ANALYSIS_TIMEOUT_SECONDS", "0.000001")

    run = service.create_analysis_run(project.id, "ollama")
    service.execute_analysis_run(run.id)
    stored = service.get_analysis_run(project.id, run.id)

    assert stored.status == "failed"
    assert "ANALYSIS_TIMEOUT_SECONDS" in stored.error
    assert "start the analysis again" in stored.error


def test_invalid_pair_limit_is_rejected_before_queueing(make_service, monkeypatch):
    service = make_service()
    project = service.create_project("Config")
    monkeypatch.setenv("ANALYSIS_MAX_PAIRS", "0")

    with pytest.raises(ValueError, match="ANALYSIS_MAX_PAIRS"):
        service.create_analysis_run(project.id, "deterministic")


def test_upload_reports_ingestion_stats_and_lists_paginate(make_service):
    service = make_service()
    project = service.create_project("Stats")
    source = _upload(service, project.id, "a.txt", "User data is retained for 30 days.")
    _upload(service, project.id, "b.txt", "Logs are retained for 90 days.")

    assert source.ingestion.chunk_count == 1
    assert source.ingestion.claim_count == 1
    assert set(source.ingestion.timings) == {"parse", "chunk_and_extract", "embed", "store"}

    first_page = service.list_documents(project.id, limit=1)
    second_page = service.list_documents(project.id, limit=1, offset=1)
    assert len(first_page) == len(second_page) == 1
    assert first_page[0].id != second_page[0].id


def test_deterministic_conflicts_are_kept_without_asking_the_model(make_service):
    llm = FakeLLM(relationship="unrelated")
    service = make_service(llm)
    project = _project_with_conflict(service)

    run = service.create_analysis_run(project.id, "ollama")
    service.execute_analysis_run(run.id)
    stored = service.get_analysis_run(project.id, run.id)

    assert stored.status == "completed"
    assert stored.finding_count == 1
    assert llm.calls == 0


def test_external_llm_providers_need_project_permission(make_service) -> None:
    from app.services.ingestion.service import ExternalLLMNotAllowed

    llm = FakeLLM()
    service = make_service(llm)
    project = _project_with_conflict(service)
    assert project.allow_external_llm is False

    with pytest.raises(ExternalLLMNotAllowed, match="does not allow"):
        service.create_analysis_run(project.id, "azure")
    with pytest.raises(ExternalLLMNotAllowed):
        service.analyze(project.id, "azure")
    assert llm.calls == 0
    service.create_analysis_run(project.id, "ollama")  # the local provider is allowed

    service.recover_interrupted_runs()
    assert service.update_project(project.id, allow_external_llm=True).allow_external_llm is True
    service.analyze(project.id, "azure")


def test_external_llm_refusal_is_403_over_the_api():
    project = client.post("/api/projects", json={"name": "Private"}).json()

    assert client.post(f"/api/projects/{project['id']}/analysis-runs?provider=azure").status_code == 403
    assert client.post(f"/api/projects/{project['id']}/analyze?provider=azure").status_code == 403
    updated = client.patch(f"/api/projects/{project['id']}", json={"allow_external_llm": True})
    assert updated.json()["allow_external_llm"] is True

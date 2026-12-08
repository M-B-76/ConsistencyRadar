import asyncio
import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.analysis.evidence_check import check_claim, is_checkable
from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage

CLAIM = "The platform supports 50000 concurrent users."


class EvidenceLLM:
    """Gives a fixed evidence verdict; other prompts (comparisons) get 'unrelated'."""

    model_name = "scripted"

    def __init__(self, verdict="unsupported", excerpt=None):
        self.verdict = verdict
        self.excerpt = excerpt
        self.evidence_prompts = []

    def complete(self, messages):
        if "backed by evidence" in messages[0]["content"]:
            self.evidence_prompts.append(messages[1]["content"])
            return json.dumps({"verdict": self.verdict, "excerpt": self.excerpt, "confidence": 0.8,
                               "explanation": "No benchmark mentions concurrent users."})
        return json.dumps({"relationship": "unrelated", "severity": "INFO", "confidence": 0.5,
                           "explanation": "Different topics."})


@pytest.fixture
def make_service(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CLAIM_EXTRACTION", "false")
    services = []

    def factory(llm):
        service = IngestionService(
            f"sqlite:///{(tmp_path / 'evidence.db').as_posix()}",
            storage=LocalSourceStorage(tmp_path / "storage"),
            llm_factory=lambda _provider: llm,
        )
        services.append(service)
        return service

    yield factory
    for service in services:
        service.dispose()


def _project(service, documents):
    project = service.create_project("Evidence")
    for filename, text in documents.items():
        upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                            headers=Headers({"content-type": "text/markdown"}))
        asyncio.run(service.ingest(project.id, upload))
    return project


DOCUMENTS = {
    "marketing.md": CLAIM,
    "benchmark.md": "Load tests reached 7,500 concurrent users before latency degraded.",
}


def test_capability_claims_are_selected() -> None:
    claim = lambda text: SimpleNamespace(text=text)

    assert is_checkable(claim(CLAIM))
    assert is_checkable(claim("The service is SOC 2 certified."))
    assert is_checkable(claim("Uptime is 99.99% per month."))
    assert not is_checkable(claim("User data is retained for 30 days."))


def test_unsupported_claim_is_recorded_with_the_searched_excerpts(make_service) -> None:
    llm = EvidenceLLM("unsupported")
    service = make_service(llm)
    project = _project(service, DOCUMENTS)

    service.analyze(project.id, "ollama")
    checks = service.evidence_checks(project.id)

    assert len(checks) == 1
    check = checks[0]
    assert check.claim.text == CLAIM
    assert (check.verdict, check.status) == ("unsupported", "needs_review")
    assert [excerpt["filename"] for excerpt in check.searched] == ["benchmark.md"]
    assert "Claim: " + CLAIM in llm.evidence_prompts[0]
    assert "[1] (benchmark.md) Load tests reached" in llm.evidence_prompts[0]


def test_supported_claims_are_hidden_by_default_and_cached(make_service) -> None:
    llm = EvidenceLLM("supported", excerpt=1)
    service = make_service(llm)
    project = _project(service, DOCUMENTS)

    service.analyze(project.id, "ollama")
    service.analyze(project.id, "ollama")

    assert service.evidence_checks(project.id) == []
    supported = service.evidence_checks(project.id, include_supported=True)
    assert [(c.verdict, c.cited_excerpt, c.status) for c in supported] == [("supported", 1, "resolved")]
    assert len(llm.evidence_prompts) == 1  # the second run reuses the verdict


def test_support_without_a_cited_excerpt_counts_as_unsupported() -> None:
    claim = SimpleNamespace(text=CLAIM)
    chunk = SimpleNamespace(id="c", document_id="d", document=SimpleNamespace(filename="b.md"),
                            page_number=None, section=None, start_offset=0, end_offset=10, content="Load tests.")

    result = check_claim(claim, [chunk], EvidenceLLM("supported", excerpt=None))

    assert result.verdict == "unsupported"
    assert result.explanation.startswith("No excerpt was cited")


def test_single_document_projects_and_deterministic_runs_are_not_checked(make_service) -> None:
    llm = EvidenceLLM()
    service = make_service(llm)
    single = _project(service, {"marketing.md": CLAIM})
    service.analyze(single.id, "ollama")
    both = _project(service, DOCUMENTS)
    service.analyze(both.id, "deterministic")

    assert llm.evidence_prompts == []


def test_review_status_and_deletion(make_service) -> None:
    service = make_service(EvidenceLLM("unsupported"))
    project = _project(service, DOCUMENTS)
    service.analyze(project.id, "ollama")
    check = service.evidence_checks(project.id)[0]

    updated = service.update_evidence_check_status(project.id, check.id, "confirmed")
    assert updated.status == "confirmed"

    service.delete_source(project.id, check.claim.source_id)
    assert service.evidence_checks(project.id, include_supported=True) == []


def test_unsupported_claims_appear_in_reports(make_service) -> None:
    service = make_service(EvidenceLLM("unsupported"))
    project = _project(service, DOCUMENTS)
    service.analyze(project.id, "ollama")

    markdown = service.report(project.id, "markdown")
    html = service.report(project.id, "html")
    data = json.loads(service.report(project.id, "json"))

    assert "## Unsupported claims" in markdown
    assert f'"{CLAIM}" (marketing.md)' in markdown
    assert "Searched: benchmark.md." in markdown
    assert "<h2>Unsupported claims</h2>" in html
    assert data["unsupported_claims"][0]["verdict"] == "unsupported"

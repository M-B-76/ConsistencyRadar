import asyncio
import json
from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.claims.llm_extractor import extract_statements, locate
from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage

REPORT = (
    "All customer data is stored exclusively within the European Union. "
    "No production information is replicated outside the EU.\n\n"
    + "Background text about the company history and its offices. " * 25
    + "\n\nEncrypted customer-data replicas are automatically created in Singapore and Virginia."
)


class ScriptedLLM:
    """Answers extraction prompts with fixed statements and comparisons with a fixed verdict."""

    model_name = "scripted"

    def __init__(self, statements_by_marker: dict[str, list[dict]], relationship="contradiction"):
        self.statements_by_marker = statements_by_marker
        self.relationship = relationship
        self.extraction_calls = 0
        self.comparison_calls = 0

    def complete(self, messages):
        if "extract checkable claims" in messages[0]["content"]:
            self.extraction_calls += 1
            text = messages[1]["content"]
            claims = [c for marker, items in self.statements_by_marker.items() if marker in text for c in items]
            return json.dumps({"claims": claims})
        self.comparison_calls += 1
        return json.dumps({
            "relationship": self.relationship, "severity": "HIGH", "confidence": 0.9,
            "explanation": "One statement keeps data in the EU, the other replicates it abroad.",
        })


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAIM_SIMILARITY_THRESHOLD", "0")
    holder = {}

    def factory(llm):
        holder["service"] = IngestionService(
            f"sqlite:///{(tmp_path / 'extract.db').as_posix()}",
            storage=LocalSourceStorage(tmp_path / "storage"),
            llm_factory=lambda _provider: llm,
        )
        return holder["service"]

    yield factory
    if "service" in holder:
        holder["service"].dispose()


def _upload(service, project_id, text):
    upload = UploadFile(file=BytesIO(text.encode()), filename="report.txt",
                        headers=Headers({"content-type": "text/plain"}))
    return asyncio.run(service.ingest(project_id, upload))


def test_locate_tolerates_whitespace_and_trailing_punctuation() -> None:
    text = "Data is stored\n  in the EU only. Other text."

    assert locate(text, "Data is stored in the EU only") == (0, len("Data is stored\n  in the EU only."))
    assert locate(text, "Data is kept in the EU only") is None
    assert locate(text, "short") is None


def test_only_verbatim_statements_are_kept() -> None:
    llm = ScriptedLLM({"European": [
        {"text": "All customer data is stored exclusively within the European Union.", "category": "policy",
         "subject": "customer data", "value": "EU only"},
        {"text": "Customer data never leaves Europe.", "category": "policy"},  # invented
        {"text": "All customer data is stored exclusively within the European Union.", "category": "policy"},  # duplicate
        {"text": "No production information is replicated outside the EU.", "category": "bogus"},
    ]})

    statements, rejected = extract_statements(REPORT.split("\n\n")[0], llm)

    assert [s.text for s in statements] == [
        "All customer data is stored exclusively within the European Union.",
        "No production information is replicated outside the EU.",
    ]
    assert statements[1].category == "technical_fact"  # unknown category normalized
    assert rejected == 2


def test_invalid_extraction_json_raises() -> None:
    class Broken:
        def complete(self, messages):
            return "not json"

    with pytest.raises(ValueError, match="claim extraction JSON"):
        extract_statements("Some text that is long enough.", Broken())


def test_analysis_extracts_statements_and_compares_them_within_a_document(service) -> None:
    llm = ScriptedLLM({
        "European": [{"text": "All customer data is stored exclusively within the European Union.",
                      "category": "policy", "subject": "customer data", "value": "EU only"}],
        "Singapore": [{"text": "Encrypted customer-data replicas are automatically created in Singapore and Virginia.",
                       "category": "technical_fact", "subject": "replicas", "value": "Singapore and Virginia"}],
    })
    svc = service(llm)
    project = svc.create_project("Residency")
    source = _upload(svc, project.id, REPORT)
    assert svc.list_claims(project.id, source.documents[0].id) == []  # no numbers: rules extract nothing

    findings = svc.analyze(project.id, "ollama")

    claims = svc.list_claims(project.id, source.documents[0].id)
    assert {c.value_kind for c in claims} == {"statement"}
    for claim in claims:
        assert REPORT[claim.start_offset:claim.end_offset] == claim.text
    assert len(findings) == 1
    assert {findings[0].claim_a.text, findings[0].claim_b.text} == {c.text for c in claims}
    assert findings[0].detector == "llm:ollama:scripted"


def test_chunks_are_extracted_once_per_model(service) -> None:
    llm = ScriptedLLM({"European": [{"text": "All customer data is stored exclusively within the European Union.",
                                     "category": "policy"}]}, relationship="unrelated")
    svc = service(llm)
    project = svc.create_project("Once")
    _upload(svc, project.id, REPORT)

    svc.analyze(project.id, "ollama")
    first = llm.extraction_calls
    svc.analyze(project.id, "ollama")

    assert first >= 1
    assert llm.extraction_calls == first


def test_extraction_can_be_disabled(service, monkeypatch) -> None:
    monkeypatch.setenv("LLM_CLAIM_EXTRACTION", "false")
    llm = ScriptedLLM({})
    svc = service(llm)
    project = svc.create_project("Off")
    _upload(svc, project.id, REPORT)

    svc.analyze(project.id, "ollama")

    assert llm.extraction_calls == 0

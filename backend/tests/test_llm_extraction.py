import asyncio
import json
import re
from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from app.services.claims.llm_extractor import extract_statements
from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage

REPORT = (
    "All customer data is stored exclusively within the European Union. "
    "No production information is replicated outside the EU.\n\n"
    + "Background text about the company history and its offices. " * 25
    + "\n\nEncrypted customer-data replicas are automatically created in Singapore and Virginia."
)
_NUMBERED_LINE = re.compile(r"^\[(\d+)\] (.*)$", re.MULTILINE)


class ScriptedLLM:
    """Selects fixed sentences when extracting, and gives a fixed verdict when comparing."""

    model_name = "scripted"

    def __init__(self, sentences: list[str], relationship="contradiction"):
        self.sentences = sentences
        self.relationship = relationship
        self.extraction_calls = 0
        self.comparison_calls = 0

    def complete(self, messages):
        if "numbered list of sentences" in messages[0]["content"]:
            self.extraction_calls += 1
            numbers = {text: int(number) for number, text in _NUMBERED_LINE.findall(messages[1]["content"])}
            claims = [
                {"sentence": numbers[text], "category": "policy", "subject": "customer data"}
                for text in self.sentences if text in numbers
            ]
            return json.dumps({"claims": claims})
        self.comparison_calls += 1
        return json.dumps({
            "relationship": self.relationship, "severity": "HIGH", "confidence": 0.9,
            "conflict": "EU only vs replicas in Singapore",
            "explanation": "One statement keeps data in the EU, the other replicates it abroad.",
        })


class FixedAnswer:
    def __init__(self, answer):
        self.answer = answer
        self.prompt = None

    def complete(self, messages):
        self.prompt = messages[1]["content"]
        return json.dumps(self.answer)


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


EU_ONLY = "All customer data is stored exclusively within the European Union."
NO_REPLICAS = "No production information is replicated outside the EU."
REPLICAS = "Encrypted customer-data replicas are automatically created in Singapore and Virginia."


def test_model_selects_sentences_by_number_and_text_comes_from_the_source() -> None:
    text = REPORT.split("\n\n")[0]
    llm = FixedAnswer({"claims": [
        {"sentence": 2, "category": "bogus", "subject": "production data"},
        {"sentence": 1, "category": "policy", "subject": "customer data", "value": "EU only"},
        {"sentence": 1, "category": "policy"},  # duplicate
        {"sentence": 9, "category": "policy"},  # no such sentence
        {"sentence": "two", "category": "policy"},  # not a number
    ]})

    statements, rejected = extract_statements(text, llm)

    assert llm.prompt.splitlines() == [f"[1] {EU_ONLY}", f"[2] {NO_REPLICAS}"]
    assert [s.text for s in statements] == [EU_ONLY, NO_REPLICAS]
    for statement in statements:
        assert text[statement.start_offset:statement.end_offset] == statement.text
    assert statements[1].category == "technical_fact"  # unknown category normalized
    assert rejected == 3


def test_invalid_extraction_json_raises() -> None:
    class Broken:
        def complete(self, messages):
            return "not json"

    with pytest.raises(ValueError, match="claim extraction JSON"):
        extract_statements("Some text that is long enough.", Broken())


def test_analysis_extracts_statements_and_compares_them_within_a_document(service) -> None:
    llm = ScriptedLLM([EU_ONLY, REPLICAS])
    svc = service(llm)
    project = svc.create_project("Residency")
    source = _upload(svc, project.id, REPORT)
    assert svc.list_claims(project.id, source.documents[0].id) == []  # no numbers: rules extract nothing

    findings = svc.analyze(project.id, "ollama")

    claims = svc.list_claims(project.id, source.documents[0].id)
    assert sorted(c.text for c in claims) == sorted([EU_ONLY, REPLICAS])
    assert {c.value_kind for c in claims} == {"statement"}
    for claim in claims:
        assert REPORT[claim.start_offset:claim.end_offset] == claim.text
    assert len(findings) == 1
    assert {findings[0].claim_a.text, findings[0].claim_b.text} == {EU_ONLY, REPLICAS}
    assert findings[0].detector == "llm:ollama:scripted"


def test_sentences_in_the_same_chunk_are_compared(service) -> None:
    llm = ScriptedLLM([EU_ONLY, NO_REPLICAS])
    svc = service(llm)
    project = svc.create_project("Same chunk")
    _upload(svc, project.id, f"{EU_ONLY} {NO_REPLICAS}")

    svc.analyze(project.id, "ollama")

    assert llm.comparison_calls == 1


def test_chunks_are_extracted_once_per_model(service) -> None:
    llm = ScriptedLLM([EU_ONLY], relationship="unrelated")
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
    llm = ScriptedLLM([])
    svc = service(llm)
    project = svc.create_project("Off")
    _upload(svc, project.id, REPORT)

    svc.analyze(project.id, "ollama")

    assert llm.extraction_calls == 0

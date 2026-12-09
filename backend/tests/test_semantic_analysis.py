import json

import pytest

from app.models.entities import Claim
from app.services.analysis.semantic import compare_with_llm


class FakeProvider:
    model_name = "test"

    def __init__(self, response: str):
        self.response = response
        self.messages = []

    def complete(self, messages):
        self.messages = messages
        return self.response


def make_claim(claim_id: str, text: str) -> Claim:
    return Claim(
        id=claim_id,
        chunk_id="chunk",
        text=text,
        category="policy",
        subject="user data",
        predicate="retained",
        value="30 days",
        start_offset=0,
        end_offset=len(text),
        confidence=0.8,
    )


def test_semantic_comparison_validates_structured_response() -> None:
    provider = FakeProvider(
        json.dumps(
            {
                "relationship": "contradiction",
                "conflict": "30 days vs 90 days",
                "severity": "HIGH",
                "confidence": 0.94,
                "explanation": "The retention periods differ.",
            }
        )
    )

    decision = compare_with_llm(
        make_claim("a", "User data is retained for 30 days."),
        make_claim("b", "User data is retained for 90 days."),
        provider,
    )

    assert decision.relationship == "contradiction"
    assert json.loads(provider.messages[1]["content"])["claim_a"]["id"] == "a"


def test_semantic_comparison_rejects_invalid_response() -> None:
    with pytest.raises(ValueError, match="invalid semantic comparison"):
        compare_with_llm(make_claim("a", "a"), make_claim("b", "b"), FakeProvider("{}"))


def test_a_conflict_the_model_cannot_name_is_not_reported() -> None:
    provider = FakeProvider(json.dumps({
        "relationship": "potential_inconsistency", "conflict": "", "severity": "MEDIUM",
        "confidence": 0.7, "explanation": "They might conflict.",
    }))

    decision = compare_with_llm(make_claim("a", "A."), make_claim("b", "B."), provider)

    assert decision.relationship == "unrelated"


def test_the_named_conflict_is_added_to_the_explanation() -> None:
    provider = FakeProvider(json.dumps({
        "relationship": "contradiction", "conflict": "30 days vs 90 days", "severity": "HIGH",
        "confidence": 0.9, "explanation": "The retention periods differ.",
    }))

    decision = compare_with_llm(make_claim("a", "A."), make_claim("b", "B."), provider)

    assert decision.explanation == "The retention periods differ. Conflict: 30 days vs 90 days."


@pytest.mark.parametrize("explanation", [
    "The claims are about different performance metrics and do not directly contradict each other.",
    "The claims refer to different environments and the rates are not directly comparable.",
])
def test_a_verdict_its_own_explanation_denies_is_not_reported(explanation) -> None:
    provider = FakeProvider(json.dumps({
        "relationship": "potential_inconsistency", "conflict": "8,000 users vs 99.99%",
        "severity": "MEDIUM", "confidence": 0.8, "explanation": explanation,
    }))

    decision = compare_with_llm(make_claim("a", "A."), make_claim("b", "B."), provider)

    assert decision.relationship == "unrelated"

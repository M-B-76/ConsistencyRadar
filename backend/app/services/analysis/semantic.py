"""Optional Azure-backed semantic claim comparison."""

import json
from dataclasses import dataclass

from app.models.entities import Claim
from app.services.llm.provider import LLMProvider


@dataclass(frozen=True)
class SemanticDecision:
    relationship: str
    severity: str
    confidence: float
    explanation: str


def compare_with_llm(
    claim_a: Claim,
    claim_b: Claim,
    provider: LLMProvider,
) -> SemanticDecision:
    messages = [
        {
            "role": "system",
            "content": (
                "You compare two claims taken from documents and decide whether they can "
                "both be true at the same time. Use exactly one relationship:\n"
                "- contradiction: they cannot both be true (different values for the same "
                "thing, opposite requirements, incompatible facts).\n"
                "- potential_inconsistency: they probably conflict, but it depends on "
                "context that is not given.\n"
                "- unrelated: they are about different things, OR they are consistent: the "
                "same value in other words or units, a value within a stated limit, a "
                "compatible minimum and maximum, or one claim restating or adding detail "
                "to the other.\n"
                "Return JSON only with relationship, severity (CRITICAL, HIGH, MEDIUM, LOW, "
                "INFO), confidence (0 to 1), and explanation (one sentence). Do not invent "
                "evidence."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "claim_a": {"id": claim_a.id, "text": claim_a.text},
                    "claim_b": {"id": claim_b.id, "text": claim_b.text},
                }
            ),
        },
    ]
    raw_response = provider.complete(messages)
    try:
        payload = json.loads(raw_response)
        relationship = payload["relationship"]
        severity = payload["severity"]
        confidence = float(payload["confidence"])
        explanation = payload["explanation"]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("LLM returned invalid semantic comparison JSON.") from error

    if relationship not in {"contradiction", "potential_inconsistency", "unrelated"}:
        raise ValueError("LLM returned an invalid relationship.")
    if severity not in {"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"}:
        raise ValueError("LLM returned an invalid severity.")
    if not 0 <= confidence <= 1:
        raise ValueError("LLM confidence must be between 0 and 1.")
    if not isinstance(explanation, str) or not explanation.strip():
        raise ValueError("LLM explanation must be a non-empty string.")

    return SemanticDecision(relationship, severity, confidence, explanation)

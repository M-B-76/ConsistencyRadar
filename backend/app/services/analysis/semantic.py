"""LLM comparison of two claims (Ollama or Azure OpenAI)."""

import json
import re
from dataclasses import dataclass

from app.models.entities import Claim
from app.services.llm.provider import LLMProvider

_SYSTEM_PROMPT = (
    "You compare two claims taken from documents and decide whether they can both be true at "
    "the same time. Use only the two claims: do not bring in outside facts.\n"
    "Claims are unrelated when they are about different things: different systems, products, "
    "environments (for example staging and production), customer tiers, regions, user groups, "
    "or time periods.\n"
    "Claims are also unrelated when they are consistent: the same value in other words or "
    "units, a value within a stated limit, a compatible minimum and maximum, one claim "
    "restating, summarising, or adding detail to the other, or one claim only giving a reason "
    "or background.\n"
    "Relationship:\n"
    "- contradiction: they cannot both be true.\n"
    "- potential_inconsistency: they probably conflict, but it depends on context that is not "
    "given.\n"
    "- unrelated: otherwise.\n"
    "Return JSON only with relationship, conflict (exactly what differs, naming both sides, "
    'for example "15 minutes vs 60 minutes" or "EU only vs replicas in Singapore"; empty '
    "when unrelated), severity (CRITICAL, HIGH, MEDIUM, LOW, INFO), confidence (0 to 1), and "
    "explanation (one sentence)."
)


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
        {"role": "system", "content": _SYSTEM_PROMPT},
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

    conflict = payload.get("conflict")
    if relationship != "unrelated" and not (isinstance(conflict, str) and conflict.strip()):
        # Evidence first: a conflict the model cannot name is not reported.
        return SemanticDecision("unrelated", "INFO", confidence, explanation)
    if relationship != "unrelated" and _explanation_denies_conflict(explanation):
        # The model's own reasoning says there is no conflict; trust the reasoning, not the label.
        return SemanticDecision("unrelated", "INFO", confidence, explanation)
    if relationship != "unrelated" and conflict.strip().lower() not in explanation.lower():
        explanation = f"{explanation.rstrip('.')}. Conflict: {conflict.strip()}."
    return SemanticDecision(relationship, severity, confidence, explanation)


_DENIALS = re.compile(
    r"\b(?:do|does|did)\s+not\s+(?:directly\s+|necessarily\s+)?(?:contradict|conflict)"
    r"|\b(?:don't|doesn't)\s+(?:directly\s+|necessarily\s+)?(?:contradict|conflict)"
    r"|\bno\s+(?:direct\s+)?(?:contradiction|conflict)\b"
    r"|\bnot\s+(?:directly\s+)?(?:comparable|contradictory|in\s+conflict)\b"
    r"|\b(?:refer|refers|apply|applies)\s+to\s+different\s+(?:environments|systems|products|metrics)\b"
    r"|\bboth\s+claims\s+agree\b",
    re.IGNORECASE,
)


def _explanation_denies_conflict(explanation: str) -> bool:
    """True when the explanation itself says the claims do not conflict."""
    return bool(_DENIALS.search(explanation))

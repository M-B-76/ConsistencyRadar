"""Deterministic comparison of normalized claim candidates."""

from dataclasses import dataclass
import re

from app.models.entities import Claim


@dataclass(frozen=True)
class ClaimConflict:
    claim_a: Claim
    claim_b: Claim
    severity: str
    confidence: float
    explanation: str


def compare_claims(claims: list[Claim]) -> list[ClaimConflict]:
    conflicts: list[ClaimConflict] = []
    for index, first in enumerate(claims):
        for second in claims[index + 1 :]:
            if not _same_subject_and_predicate(first, second):
                continue
            if _normalize_value(first.value) == _normalize_value(second.value):
                continue
            severity, confidence_factor = _severity(first.category, second.category)
            conflicts.append(
                ClaimConflict(
                    claim_a=first,
                    claim_b=second,
                    severity=severity,
                    confidence=round(
                        min(first.confidence, second.confidence) * confidence_factor, 4
                    ),
                    explanation=(
                        f"Both claims describe '{first.subject}' and '{first.predicate}', "
                        f"but specify different values: '{first.value}' and '{second.value}'."
                    ),
                )
            )
    return conflicts


# Normative claims state what must be true; a conflict between two of them means
# the sources cannot both be followed, so it is the most important to review.
_NORMATIVE_CATEGORIES = {"requirement", "policy"}


def _severity(first_category: str, second_category: str) -> tuple[str, float]:
    """Return (severity, confidence factor) for a conflict between two categories."""
    if first_category != second_category:
        # e.g. a requirement vs. a stated technical fact: likely related, but the
        # mismatch may be intentional, so treat it as a potential inconsistency.
        return "MEDIUM", 0.85
    if first_category in _NORMATIVE_CATEGORIES:
        return "HIGH", 1.0
    return "MEDIUM", 1.0


def _same_subject_and_predicate(first: Claim, second: Claim) -> bool:
    return (
        _normalize_text(first.subject) == _normalize_text(second.subject)
        and _normalize_text(first.predicate) == _normalize_text(second.predicate)
    )


def _normalize_text(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.lower()))


def _normalize_value(value: str) -> str:
    return _normalize_text(value)

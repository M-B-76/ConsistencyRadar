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
            conflicts.append(
                ClaimConflict(
                    claim_a=first,
                    claim_b=second,
                    severity="HIGH",
                    confidence=min(first.confidence, second.confidence),
                    explanation=(
                        f"Both claims describe '{first.subject}' and '{first.predicate}', "
                        f"but specify different values: '{first.value}' and '{second.value}'."
                    ),
                )
            )
    return conflicts


def _same_subject_and_predicate(first: Claim, second: Claim) -> bool:
    return (
        _normalize_text(first.subject) == _normalize_text(second.subject)
        and _normalize_text(first.predicate) == _normalize_text(second.predicate)
    )


def _normalize_text(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.lower()))


def _normalize_value(value: str) -> str:
    return _normalize_text(value)

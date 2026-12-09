from types import SimpleNamespace

from app.models.entities import Claim
from app.services.analysis.comparator import compare_claims
from app.services.claims.extractor import extract_claims


def _claim(text: str) -> Claim:
    return Claim(id=text, chunk_id="c", text=text, category="requirement", subject="", predicate="",
                 value="", start_offset=0, end_offset=len(text), confidence=0.8)


def _single(text: str):
    claims = extract_claims(text)
    assert len(claims) == 1, claims
    return claims[0]


def test_date_formats_are_normalized() -> None:
    assert _single("Reports must be submitted by 31 March 2025.").normalized_value == "2025-03-31"
    assert _single("Reports must be submitted by March 31, 2025.").normalized_value == "2025-03-31"
    assert _single("Reports must be submitted by 2025-03-31.").normalized_value == "2025-03-31"
    assert _single("The policy applies from January 2026.").normalized_value == "2026-01"
    assert _single("Reports must be submitted by 31st of March 2025.").dimension == "date"


def test_date_bounds() -> None:
    assert _single("Reports must be submitted by 31 March 2025.").bound == "max"
    assert _single("The policy is effective from 1 January 2026.").bound == "min"
    assert _single("The audit must take place on 5 May 2025.").bound == "exact"


def test_dates_without_rule_language_are_not_claims() -> None:
    assert extract_claims("This report was published on 3 May 2024.") == []
    # A month name followed by a year is a date, not a versioned identifier.
    assert _single("Support ends in March 2026 according to the policy.").value_kind == "date"


def test_different_deadlines_conflict_and_equal_precision_agrees() -> None:
    conflicts = compare_claims([
        _claim("Expense reports must be submitted by 31 March 2025."),
        _claim("Expense reports must be submitted by 15 April 2025."),
    ])
    agreeing = compare_claims([
        _claim("Expense reports must be submitted by March 2025."),
        _claim("Expense reports must be submitted by 31 March 2025."),
    ])

    assert len(conflicts) == 1
    assert agreeing == []

from app.models.entities import Claim
from app.services.analysis.comparator import compare_claims


def claim(
    claim_id: str, value: str, subject: str = "user data", category: str = "policy"
) -> Claim:
    return Claim(
        id=claim_id,
        chunk_id="chunk",
        text=f"{subject} retained for {value}.",
        category=category,
        subject=subject,
        predicate="retained",
        value=value,
        start_offset=0,
        end_offset=10,
        confidence=0.9,
    )


def test_comparator_detects_different_values_for_same_attribute() -> None:
    conflicts = compare_claims([claim("a", "30 days"), claim("b", "90 days")])

    assert len(conflicts) == 1
    assert conflicts[0].severity == "HIGH"
    assert conflicts[0].claim_a.value == "30 days"


def test_comparator_does_not_compare_different_subjects() -> None:
    conflicts = compare_claims(
        [claim("a", "30 days", "user data"), claim("b", "90 days", "audit logs")]
    )

    assert conflicts == []


def test_comparator_rates_technical_fact_conflicts_as_medium() -> None:
    conflicts = compare_claims(
        [
            claim("a", "30 days", category="technical_fact"),
            claim("b", "90 days", category="technical_fact"),
        ]
    )

    assert conflicts[0].severity == "MEDIUM"
    assert conflicts[0].confidence == 0.9


def test_comparator_lowers_confidence_across_categories() -> None:
    conflicts = compare_claims(
        [
            claim("a", "30 days", category="requirement"),
            claim("b", "90 days", category="technical_fact"),
        ]
    )

    assert conflicts[0].severity == "MEDIUM"
    assert conflicts[0].confidence < 0.9

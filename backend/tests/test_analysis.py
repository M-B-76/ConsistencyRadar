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


def _from_text(claim_id: str, text: str) -> Claim:
    return Claim(
        id=claim_id, chunk_id="chunk", text=text, category="requirement", subject="",
        predicate="", value="", start_offset=0, end_offset=len(text), confidence=0.8,
    )


def _conflicts(first: str, second: str):
    return compare_claims([_from_text("a", first), _from_text("b", second)])


def test_equivalent_values_in_different_units_do_not_conflict() -> None:
    assert _conflicts("The session timeout must be 60 minutes.", "The session timeout must be 1 hour.") == []


def test_different_values_in_different_units_conflict_with_normalized_explanation() -> None:
    conflicts = _conflicts("The session timeout must be 60 minutes.", "The session timeout must be 2 hours.")

    assert len(conflicts) == 1
    assert "3600 s vs 7200 s" in conflicts[0].explanation


def test_values_respecting_a_bound_do_not_conflict() -> None:
    assert _conflicts("Debug logs must not be kept longer than 14 days.", "Debug logs are retained for 7 days.") == []
    assert _conflicts("The minimum password length is 12 characters.", "The maximum password length is 64 characters.") == []


def test_values_violating_a_bound_conflict() -> None:
    assert _conflicts("Debug logs must not be kept longer than 14 days.", "Debug logs are retained for 30 days.")
    assert _conflicts("Production clusters must run at least 3 replicas.", "The production cluster runs 2 replicas.")


def test_versions_compare_as_versions_not_decimals() -> None:
    assert _conflicts("The service requires Python 3.10.", "The service requires Python 3.1.")
    assert _conflicts("The service requires Python 3.10.", "The service requires Python 3.10.") == []


def test_claims_about_different_scopes_do_not_conflict() -> None:
    assert _conflicts(
        "In staging, the API rate limit is 1000 requests per minute.",
        "In production, the API rate limit is 100 requests per minute.",
    ) == []

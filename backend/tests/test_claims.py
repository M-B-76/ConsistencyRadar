from app.services.claims.extractor import extract_claims


def test_extract_claim_preserves_evidence_offsets() -> None:
    text = "User data is retained for 30 days."

    claims = extract_claims(text)

    assert len(claims) == 1
    claim = claims[0]
    assert claim.category == "policy"
    assert claim.value == "30 days"
    assert text[claim.start_offset : claim.end_offset] == claim.text


def test_extracts_requirements_and_ignores_unstructured_sentences() -> None:
    claims = extract_claims(
        "Passwords must be at least 12 characters. "
        "This system is useful. "
        "The service supports 1000 users."
    )

    assert [claim.category for claim in claims] == ["requirement", "technical_fact"]
    assert [claim.value for claim in claims] == ["12 characters", "1000 users"]

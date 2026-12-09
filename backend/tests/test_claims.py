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


def _single(text: str):
    claims = extract_claims(text)
    assert len(claims) == 1, claims
    return claims[0]


def test_decimal_points_do_not_split_sentences() -> None:
    claim = _single("The service requires Python 3.10.")

    assert claim.value_kind == "version"
    assert claim.dimension == "version:python"
    assert claim.normalized_value == "3.10"


def test_thousands_separators_are_one_number() -> None:
    assert _single("The system supports 10,000 concurrent users.").normalized_value == "10000"


def test_spelled_out_numbers_are_parsed() -> None:
    claim = _single("Employees must work from the office at least four days per week.")

    assert claim.normalized_value == str(4 * 86400)
    assert claim.dimension == "duration/week"
    assert claim.bound == "min"
    assert _single("Records are retained for twenty-one days.").normalized_value == str(21 * 86400)


def test_units_are_normalized_to_base_units() -> None:
    assert _single("The session timeout must be 2 hours.").normalized_value == "7200"
    assert _single("The maximum upload size is 10 MB.").normalized_value == "10000000"
    fahrenheit = _single("The maximum storage temperature is 77°F.")
    assert fahrenheit.dimension == "temperature"
    assert fahrenheit.normalized_value == "25"


def test_bounds_are_detected() -> None:
    assert _single("Passwords must be at least 12 characters.").bound == "min"
    assert _single("The client retries failed requests up to 5 times.").bound == "max"
    assert _single("Personal data must not be retained for more than 30 days.").bound == "max"
    assert _single("TLS 1.2 is the minimum required protocol version.").bound == "min"
    assert _single("User data is retained for 30 days.").bound == "exact"


def test_config_lines_become_claims() -> None:
    claim = _single("Minimum password length = 8")

    assert claim.dimension == "number"
    assert set(claim.key_terms) == {"password", "length"}


def test_key_terms_are_stemmed_and_normalized() -> None:
    kept = _single("Backup copies are kept for 30 days.")
    retained = _single("Backups are retained for 7 days.")

    assert set(retained.key_terms) <= set(kept.key_terms)
    assert "retain" in kept.key_terms


def test_bare_numbers_without_claim_language_are_ignored() -> None:
    assert extract_claims("Chapter 3 introduces the team.") == []


def test_summary_sentences_are_not_claims() -> None:
    text = (
        "Employees must work from the office at least four days per week. "
        "This means that the handbook requires at least four days per week in the office. "
        "In summary, staff must be present at least four days per week."
    )

    assert [claim.text for claim in extract_claims(text)] == [
        "Employees must work from the office at least four days per week."
    ]

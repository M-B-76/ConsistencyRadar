"""Rule-based recommendations attached to findings and issue groups.

Recommendations describe the next review action; they never claim which
source is correct unless the evidence (a majority of agreeing claims, or an
explicit rule) supports it.
"""

from __future__ import annotations

_NORMATIVE = {"requirement", "policy"}
_BOUND_WORDS = {"min": "minimum", "max": "maximum"}


def recommend_for_pair(finding_type: str, claim_a, claim_b, relationship: str | None = None) -> str:
    """Recommendation for a single finding between two claims."""
    advice = _pair_advice(finding_type, claim_a, claim_b, relationship)
    return advice + _outdated_hint(claim_a, claim_b)


def _outdated_hint(claim_a, claim_b) -> str:
    """Name the older document when both are dated and different (spec: outdated information)."""
    dated = [(_date(claim), _file(claim)) for claim in (claim_a, claim_b)]
    if any(date is None for date, _file_name in dated) or dated[0][1] == dated[1][1]:
        return ""
    (first_date, first_file), (second_date, second_file) = dated
    if first_date == second_date:
        return ""
    (old_date, old_file), (new_date, new_file) = sorted(dated)
    return (
        f" '{old_file}' (updated {old_date}) is older than '{new_file}' (updated {new_date}) "
        "and may be outdated."
    )


def _pair_advice(finding_type: str, claim_a, claim_b, relationship: str | None) -> str:
    if finding_type == "compliance_violation":
        return (
            f"Update '{_file(claim_b)}' so it satisfies the rule, or record an approved "
            "compliance exception with its justification."
        )

    bound_a, bound_b = _bound(claim_a), _bound(claim_b)
    if relationship == "potential_inconsistency":
        prefix = "These statements may both hold under different conditions. "
    else:
        prefix = ""

    if (bound_a == "exact") != (bound_b == "exact"):
        limit, stated = (claim_a, claim_b) if bound_a != "exact" else (claim_b, claim_a)
        word = _BOUND_WORDS.get(_bound(limit), "limit")
        return prefix + (
            f"Verify the value stated in '{_file(stated)}' against the {word} in "
            f"'{_file(limit)}'; update the value, or the limit if it is outdated."
        )

    normative_a, normative_b = claim_a.category in _NORMATIVE, claim_b.category in _NORMATIVE
    if normative_a and normative_b:
        return prefix + (
            "Both sources state a rule. Decide which one is authoritative, then update "
            "the other document so they agree."
        )
    if normative_a != normative_b:
        rule, other = (claim_a, claim_b) if normative_a else (claim_b, claim_a)
        return prefix + (
            f"Verify that '{_file(other)}' follows the requirement in '{_file(rule)}'; "
            "update the description or implementation, or record an exception."
        )
    return prefix + "Confirm which value is current and update the outdated document."


def recommend_for_group(
    value_groups: list[dict], has_rule: bool = False, dates: dict[str, str] | None = None
) -> str:
    """Recommendation for an issue group, given claims grouped by value (largest first).

    ``dates`` maps filenames to their last-update date, when known.
    """
    if has_rule:
        return (
            "Bring the non-compliant sources into line with the rule, or record an approved "
            "compliance exception."
        )
    if len(value_groups) >= 2:
        top, second = value_groups[0], value_groups[1]
        if top["claim_count"] >= 2 and top["claim_count"] > second["claim_count"]:
            outliers = sum(group["claim_count"] for group in value_groups[1:])
            files = sorted({file for group in value_groups[1:] for file in group["filenames"]})
            return (
                f"{top['claim_count']} claims state {top['label']}. Review the {outliers} "
                f"differing claim(s) in {', '.join(repr(f) for f in files)}; they are likely "
                "outdated unless the majority is wrong."
            )
    dated = sorted(((date, name) for name, date in (dates or {}).items() if date), reverse=True)
    if len(dated) >= 2 and dated[0][0] != dated[-1][0]:
        newest_date, newest = dated[0]
        return (
            f"Sources disagree without a clear majority. The most recently updated source is "
            f"'{newest}' ({newest_date}); check whether the older sources are outdated."
        )
    return "Sources disagree without a clear majority. Select an authoritative source and align the others."


def _bound(claim) -> str:
    return getattr(claim, "bound", None) or "exact"


def _date(claim) -> str | None:
    try:
        return claim.chunk.document.document_date
    except AttributeError:
        return None


def _file(claim) -> str:
    try:
        return claim.chunk.document.filename
    except AttributeError:
        return "the other source"

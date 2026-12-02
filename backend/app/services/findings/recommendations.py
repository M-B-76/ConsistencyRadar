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


def recommend_for_group(value_groups: list[dict], has_rule: bool = False) -> str:
    """Recommendation for an issue group, given claims grouped by value (largest first)."""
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
    return "Sources disagree without a clear majority. Select an authoritative source and align the others."


def _bound(claim) -> str:
    return getattr(claim, "bound", None) or "exact"


def _file(claim) -> str:
    try:
        return claim.chunk.document.filename
    except AttributeError:
        return "the other source"

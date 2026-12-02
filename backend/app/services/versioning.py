"""Compare the claims of two versions of the same source.

Claims are matched by attribute (the same key terms and a compatible
dimension, as in contradiction detection). A matched pair whose value or
bound differs is a change; unmatched claims were added or removed.
"""

from __future__ import annotations

from app.models.entities import Claim
from app.services.analysis.comparator import (
    comparable_dimensions,
    describe_structure,
    same_attribute,
    structure_of,
)


def diff_claims(previous: list[Claim], current: list[Claim]) -> dict:
    old = [(claim, structure_of(claim)) for claim in previous]
    old = [(claim, structure) for claim, structure in old if structure]
    unmatched_old = list(range(len(old)))
    changed, unchanged, added = [], 0, []

    for claim in current:
        structure = structure_of(claim)
        if structure is None:
            continue
        match = _best_match(structure, old, unmatched_old)
        if match is None:
            added.append(_claim_summary(claim, structure))
            continue
        unmatched_old.remove(match)
        old_claim, old_structure = old[match]
        if (old_structure.value, old_structure.bound) == (structure.value, structure.bound):
            unchanged += 1
        else:
            changed.append(
                {
                    "before": _claim_summary(old_claim, old_structure),
                    "after": _claim_summary(claim, structure),
                }
            )
    removed = [_claim_summary(*old[index]) for index in unmatched_old]
    return {"changed": changed, "added": added, "removed": removed, "unchanged_count": unchanged}


def _best_match(structure, old, candidates: list[int]) -> int | None:
    """Prefer identical key terms, then any claim about the same attribute."""
    compatible = [
        index for index in candidates
        if comparable_dimensions(structure, old[index][1]) and same_attribute(structure, old[index][1])
    ]
    exact = [index for index in compatible if old[index][1].terms == structure.terms]
    pool = exact or compatible
    return pool[0] if pool else None


def _claim_summary(claim: Claim, structure) -> dict:
    return {
        "claim_id": claim.id,
        "text": claim.text,
        "value": describe_structure(structure),
        "page_number": claim.page_number,
        "section": claim.section,
    }

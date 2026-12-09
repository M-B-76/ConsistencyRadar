"""Deterministic comparison of normalized claims.

Two claims are compared only when they describe the same attribute (matching
key terms) with compatible dimensions (e.g. both durations). Values are then
compared after unit normalization, taking bounds into account: "at least 12"
and "at most 64" are compatible, "at most 30 days" and "90 days" are not.
"""

from dataclasses import dataclass
import math
import re

from app.models.entities import Claim
from app.services.claims.extractor import parse_sentence


@dataclass(frozen=True)
class ClaimConflict:
    claim_a: Claim
    claim_b: Claim
    severity: str
    confidence: float
    explanation: str


@dataclass(frozen=True)
class _Structure:
    kind: str
    dimension: str
    value: str
    bound: str
    terms: frozenset[str]
    unit: str | None = None
    written: str = ""


def compare_claims(claims: list[Claim]) -> list[ClaimConflict]:
    structures = [(claim, _structure(claim)) for claim in claims]
    structures = [(claim, structure) for claim, structure in structures if structure]
    conflicts: list[ClaimConflict] = []
    for (first, first_structure), (second, second_structure) in _candidate_pairs(structures):
        if not _same_attribute(first_structure, second_structure):
            continue
        if not _values_conflict(first_structure, second_structure):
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
                explanation=_explanation(first, first_structure, second, second_structure),
            )
        )
    return conflicts


def _candidate_pairs(structures):
    """Yield only pairs with compatible dimensions, in the original claim order.

    Grouping by dimension avoids comparing every claim with every other claim:
    a duration can never conflict with a data size.
    """
    groups: dict[str, list[int]] = {}
    for index, (_claim, structure) in enumerate(structures):
        groups.setdefault(structure.dimension, []).append(index)
    pairs: list[tuple[int, int]] = []
    names = sorted(groups)
    for position, name in enumerate(names):
        members = groups[name]
        pairs.extend(
            (members[i], members[j]) for i in range(len(members)) for j in range(i + 1, len(members))
        )
        for other in names[position + 1 :]:
            if _comparable(structures[members[0]][1], structures[groups[other][0]][1]):
                pairs.extend((i, j) for i in members for j in groups[other])
    for i, j in sorted((min(i, j), max(i, j)) for i, j in pairs):
        yield structures[i], structures[j]


def _structure(claim: Claim) -> _Structure | None:
    """Use the stored normalization, or derive it for claims stored before it existed."""
    if claim.dimension and claim.normalized_value is not None:
        return _Structure(
            claim.value_kind or "number",
            claim.dimension,
            claim.normalized_value,
            claim.bound or "exact",
            frozenset(claim.key_terms or ()),
            claim.unit,
            claim.value,
        )
    parsed = parse_sentence(claim.text)
    if parsed is None or parsed.dimension is None or parsed.normalized_value is None:
        return None
    return _Structure(
        parsed.value_kind or "number",
        parsed.dimension,
        parsed.normalized_value,
        parsed.bound or "exact",
        frozenset(parsed.key_terms),
        parsed.unit,
        parsed.value,
    )


def _same_attribute(first: _Structure, second: _Structure) -> bool:
    """Key terms must match, or one claim must be a more specific version of the other.

    When each claim mentions something the other does not ("audit logs" vs.
    "access logs", "staging" vs. "production"), they likely describe different
    things, so only a near-identical set of terms is accepted.
    """
    a, b = first.terms, second.terms
    if not a or not b:
        return False
    if first.kind == "text" and second.kind == "text":
        # Text-valued settings come from configuration keys: only the same key matches.
        return a == b
    if a == b:
        return True
    shared = a & b
    if (a <= b or b <= a) and len(shared) >= 2:
        return True
    return len(shared) / len(a | b) >= 0.8


def _comparable(first: _Structure, second: _Structure) -> bool:
    if first.dimension == second.dimension:
        return True
    # A bare number ("Minimum password length = 8") can match any counted quantity.
    dimensions = {first.dimension, second.dimension}
    if "number" in dimensions:
        other = (dimensions - {"number"}).pop()
        return other.startswith("count:")
    return False


def _values_conflict(first: _Structure, second: _Structure) -> bool:
    a, b = _sortable(first), _sortable(second)
    if a is None or b is None:
        return first.value != second.value  # normalized strings
    if first.kind == "date" and second.kind == "date":
        # "March 2025" and "2025-03-31" agree at month precision: compare the common part.
        length = min(len(a), len(b))
        a, b = a[:length], b[:length]
    bounds = (first.bound, second.bound)
    if first.bound == second.bound:
        return not _equal(a, b)
    if bounds == ("min", "exact"):
        return b < a
    if bounds == ("exact", "min"):
        return a < b
    if bounds == ("max", "exact"):
        return b > a
    if bounds == ("exact", "max"):
        return a > b
    if bounds == ("min", "max"):
        return a > b
    if bounds == ("max", "min"):
        return b > a
    return False


def _sortable(structure: _Structure):
    if structure.kind in {"version", "date"}:
        separator = "-" if structure.kind == "date" else "."
        try:
            return tuple(int(part) for part in structure.value.split(separator))
        except ValueError:
            return None
    try:
        return float(structure.value)
    except ValueError:
        return None


def _equal(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9)
    return a == b


_BOUND_PHRASES = {"min": "at least ", "max": "at most ", "exact": ""}


def _explanation(first: Claim, a: _Structure, second: Claim, b: _Structure) -> str:
    topic = ", ".join(sorted(a.terms & b.terms)) or first.subject
    description = (
        f"Both claims describe the same attribute ({topic}), but claim A states "
        f"{_BOUND_PHRASES[a.bound]}'{a.written}' while claim B states "
        f"{_BOUND_PHRASES[b.bound]}'{b.written}'."
    )
    written_units_differ = _unit_words(a.written) != _unit_words(b.written)
    if a.kind == "quantity" and a.dimension == b.dimension and written_units_differ:
        unit = f" {a.unit}" if a.unit else ""
        description += f" Normalized: {a.value}{unit} vs {b.value}{unit}."
    return description


def _unit_words(value: str) -> str:
    return re.sub(r"[\d.,\s]+", "", value.lower())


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


def describe_structure(structure: _Structure) -> str:
    """Human-readable value with its bound, e.g. "at least '12 characters'"."""
    return f"{_BOUND_PHRASES[structure.bound]}'{structure.written}'"


# Building blocks shared with the compliance rule checker.
structure_of = _structure
same_attribute = _same_attribute
comparable_dimensions = _comparable
sortable_value = _sortable


_ENVIRONMENTS = {
    "production": re.compile(r"\b(?:production|prod)\b", re.IGNORECASE),
    "staging": re.compile(r"\b(?:staging|pre-?production|preprod)\b", re.IGNORECASE),
    "development": re.compile(r"\b(?:development|dev)\s+(?:environment|server|cluster|instance)s?\b|\bdev\b", re.IGNORECASE),
    "test": re.compile(r"\b(?:test(?:ing)?|qa)\s+(?:environment|server|cluster|instance)s?\b", re.IGNORECASE),
    "sandbox": re.compile(r"\bsandbox\b", re.IGNORECASE),
}


def environments(text: str) -> frozenset[str]:
    return frozenset(name for name, pattern in _ENVIRONMENTS.items() if pattern.search(text or ""))


def different_scopes(first: Claim, second: Claim) -> bool:
    """True when the claims are about different environments ("staging" vs. "production").

    Values that differ between environments are expected, so such pairs are
    neither conflicts nor worth asking the model about.
    """
    a, b = environments(first.text), environments(second.text)
    return bool(a and b and not (a & b))


def rules_can_decide(first: Claim, second: Claim) -> bool:
    """True when both claims state comparable values for the same attribute.

    The deterministic comparison is then authoritative, whatever it concluded:
    equal values in other units, or a value inside a stated limit, are not
    conflicts, and the model is not asked to second-guess that.
    """
    a, b = _structure(first), _structure(second)
    return bool(a and b and _comparable(a, b) and _same_attribute(a, b))

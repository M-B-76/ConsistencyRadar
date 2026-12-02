"""Check claims against explicit compliance rules.

A rule is parsed like any claim ("Passwords must be at least 12 characters"
becomes: password length, min, 12 characters). Unlike claim-vs-claim
contradictions, compliance is directional: a document requiring *at least 16*
characters satisfies a rule of *at least 12*.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.entities import Claim
from app.services.analysis.comparator import (
    describe_structure,
    same_attribute,
    sortable_value,
    structure_of,
    comparable_dimensions,
)


@dataclass(frozen=True)
class RuleViolation:
    claim_a: Claim  # the rule
    claim_b: Claim  # the violating claim
    severity: str
    confidence: float
    explanation: str
    finding_type: str = "compliance_violation"
    detector: str = "rule"


def find_violations(rule_claim: Claim, severity: str, claims: list[Claim]) -> list[RuleViolation]:
    rule = structure_of(rule_claim)
    if rule is None:
        return []
    violations = []
    for claim in claims:
        structure = structure_of(claim)
        if structure is None or not _rule_applies(rule, structure):
            continue
        if not comparable_dimensions(rule, structure):
            continue
        if not _violates(rule, structure):
            continue
        violations.append(
            RuleViolation(
                claim_a=rule_claim,
                claim_b=claim,
                severity=severity,
                confidence=claim.confidence,
                explanation=(
                    f"The rule requires {describe_structure(rule)}, but "
                    f"'{claim.chunk.document.filename}' states {describe_structure(structure)}."
                ),
            )
        )
    return violations


def _rule_applies(rule, claim) -> bool:
    """Same attribute; for a named version ("TLS 1.2", "Python 3.11") the name suffices.

    A rule about a named technology applies to any statement of its version,
    however the sentence is phrased. Claim-vs-claim comparison stays stricter,
    because two documents may legitimately describe different deployments.
    """
    if rule.kind == "version" and claim.kind == "version":
        return rule.dimension == claim.dimension
    return same_attribute(rule, claim)


def _violates(rule, claim) -> bool:
    required, stated = sortable_value(rule), sortable_value(claim)
    if required is None or stated is None:
        return rule.value != claim.value
    if rule.bound == "min":
        # Exact/min below the minimum allow too little; a maximum below it can never comply.
        return stated < required
    if rule.bound == "max":
        return stated > required
    # Exact rule: an exact value must match; a range must not exclude it.
    if claim.bound == "exact":
        return stated != required
    if claim.bound == "min":
        return stated > required
    return stated < required

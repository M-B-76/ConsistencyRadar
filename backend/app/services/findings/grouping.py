"""Group findings into issues.

A single drifting value conflicts with every claim that agrees with the usual
value, so one real issue can produce many pairwise findings. Findings that
share claims (directly or transitively) are grouped into one issue, and the
claims are summarized by value so the outliers stand out.
"""

from __future__ import annotations

from collections import Counter

from app.models.entities import Finding
from app.services.findings.recommendations import recommend_for_group

SEVERITY_ORDER = ["INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"]
_CLOSED_STATUSES = {"resolved", "dismissed"}
_BOUND_PREFIX = {"min": "at least ", "max": "at most ", "exact": ""}


def group_findings(findings: list[Finding]) -> list[dict]:
    parent: dict[str, str] = {}

    def find(item: str) -> str:
        parent.setdefault(item, item)
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(first: str, second: str) -> None:
        root_a, root_b = find(first), find(second)
        if root_a != root_b:
            parent[max(root_a, root_b)] = min(root_a, root_b)

    for finding in findings:
        union(finding.claim_a_id, finding.claim_b_id)

    components: dict[str, list[Finding]] = {}
    for finding in findings:
        components.setdefault(find(finding.claim_a_id), []).append(finding)

    groups = [_summarize(root, members) for root, members in components.items()]
    # Open issues first, then by severity and size.
    groups.sort(
        key=lambda group: (
            group["status"] in _CLOSED_STATUSES,
            -SEVERITY_ORDER.index(group["severity"]),
            -group["finding_count"],
            group["id"],
        )
    )
    return groups


def group_id_for(findings: list[Finding], finding_id: str) -> str | None:
    for group in group_findings(findings):
        if finding_id in group["finding_ids"]:
            return group["id"]
    return None


def _summarize(root: str, findings: list[Finding]) -> dict:
    claims = {}
    for finding in findings:
        claims[finding.claim_a.id] = finding.claim_a
        claims[finding.claim_b.id] = finding.claim_b

    rule_claim_ids = {
        finding.claim_a_id for finding in findings if finding.finding_type == "compliance_violation"
    }
    by_value: dict[tuple, dict] = {}
    ordered = sorted(
        claims.values(), key=lambda claim: (claim.chunk.document.filename, claim.start_offset, claim.id)
    )
    for claim in ordered:
        bound = claim.bound or "exact"
        key = (claim.normalized_value or claim.value.lower(), bound, claim.dimension)
        group = by_value.setdefault(
            key,
            {"label": f"{_BOUND_PREFIX.get(bound, '')}'{claim.value}'", "claim_count": 0,
             "filenames": [], "claims": [], "includes_rule": False},
        )
        filename = claim.chunk.document.filename
        group["claim_count"] += 1
        group["includes_rule"] = group["includes_rule"] or claim.id in rule_claim_ids
        if filename not in group["filenames"]:
            group["filenames"].append(filename)
        group["claims"].append(
            {
                "id": claim.id,
                "text": claim.text,
                "filename": filename,
                "page_number": claim.page_number,
                "section": claim.section,
            }
        )
    # The rule's value first, then by how many claims state each value.
    value_groups = sorted(
        by_value.values(),
        key=lambda group: (not group["includes_rule"], -group["claim_count"], group["label"]),
    )

    statuses = Counter(finding.status for finding in findings)
    severity = max((finding.severity for finding in findings), key=SEVERITY_ORDER.index)
    has_rule = bool(rule_claim_ids)
    representative = (
        claims[min(rule_claim_ids)] if rule_claim_ids else claims[value_groups[0]["claims"][0]["id"]]
    )
    return {
        "id": f"issue-{root}",
        "title": _title(representative),
        "severity": severity,
        "status": next(iter(statuses)) if len(statuses) == 1 else "mixed",
        "status_counts": dict(statuses),
        "finding_count": len(findings),
        "claim_count": len(claims),
        "finding_types": sorted({finding.finding_type for finding in findings}),
        "max_confidence": max(finding.confidence for finding in findings),
        "values": value_groups,
        "recommendation": recommend_for_group(
            value_groups, has_rule,
            {claim.chunk.document.filename: claim.chunk.document.document_date for claim in claims.values()},
        ),
        "finding_ids": sorted(finding.id for finding in findings),
        "resolution_note": next(
            (finding.resolution_note for finding in findings if finding.resolution_note), None
        ) if all(finding.status in _CLOSED_STATUSES for finding in findings) else None,
    }


def _title(representative) -> str:
    """Name the issue after a representative claim with its value blanked out.

    "User data is retained for 30 days." becomes "User data is retained for …",
    which reads better than stemmed key terms and does not favour either value.
    Compliance issues are named after their rule.
    """
    text = representative.text.strip().rstrip(".")
    if representative.value and representative.value in text:
        text = text.replace(representative.value, "…", 1)
    return text if len(text) <= 90 else text[:87].rstrip() + "…"

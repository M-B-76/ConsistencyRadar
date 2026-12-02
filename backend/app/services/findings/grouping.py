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
    groups.sort(
        key=lambda group: (-SEVERITY_ORDER.index(group["severity"]), -group["finding_count"], group["id"])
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

    by_value: dict[tuple, dict] = {}
    for claim in sorted(claims.values(), key=lambda claim: claim.id):
        bound = claim.bound or "exact"
        key = (claim.normalized_value or claim.value.lower(), bound, claim.dimension)
        group = by_value.setdefault(
            key,
            {"label": f"{_BOUND_PREFIX.get(bound, '')}'{claim.value}'", "claim_count": 0,
             "filenames": [], "claims": []},
        )
        filename = claim.chunk.document.filename
        group["claim_count"] += 1
        if filename not in group["filenames"]:
            group["filenames"].append(filename)
        group["claims"].append(
            {"id": claim.id, "text": claim.text, "filename": filename, "page_number": claim.page_number}
        )
    value_groups = sorted(by_value.values(), key=lambda group: -group["claim_count"])

    statuses = Counter(finding.status for finding in findings)
    severity = max((finding.severity for finding in findings), key=SEVERITY_ORDER.index)
    has_rule = any(finding.finding_type == "compliance_violation" for finding in findings)
    return {
        "id": f"issue-{root}",
        "title": _title(claims.values()),
        "severity": severity,
        "status": next(iter(statuses)) if len(statuses) == 1 else "mixed",
        "status_counts": dict(statuses),
        "finding_count": len(findings),
        "claim_count": len(claims),
        "finding_types": sorted({finding.finding_type for finding in findings}),
        "max_confidence": max(finding.confidence for finding in findings),
        "values": value_groups,
        "recommendation": recommend_for_group(value_groups, has_rule),
        "finding_ids": sorted(finding.id for finding in findings),
    }


def _title(claims) -> str:
    """Name the issue by the key terms most of its claims share."""
    counts = Counter(term for claim in claims for term in set(claim.key_terms or ()))
    if counts:
        needed = max(1, len(list(claims)) // 2)
        common = [term for term, count in counts.most_common() if count >= needed][:4]
        if common:
            return " ".join(sorted(common))
    first = next(iter(claims))
    return first.subject or first.text[:60]

"""Measure detection quality from reviewer decisions.

A reviewer who confirms a finding labels it a true positive; dismissing it
labels a false positive. Precision per detector and per kind of value shows
where the engine is trustworthy and where it needs work, complementing the
synthetic benchmark with real usage.
"""

from __future__ import annotations

from collections import defaultdict

from app.models.entities import Finding


def detector_of(finding: Finding) -> str:
    if finding.detector:
        return finding.detector
    # Findings stored before detectors were recorded.
    return "rule" if finding.finding_type == "compliance_violation" else "unknown"


def quality_report(findings: list[Finding]) -> dict:
    by_detector: dict[str, list[Finding]] = defaultdict(list)
    by_dimension: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        by_detector[detector_of(finding)].append(finding)
        dimension = (finding.claim_b.dimension or "unknown").split(":")[0].split("/")[0]
        by_dimension[dimension].append(finding)
    return {
        "overall": _stats(findings),
        "by_detector": {name: _stats(items) for name, items in sorted(by_detector.items())},
        "by_value_kind": {name: _stats(items) for name, items in sorted(by_dimension.items())},
    }


def _stats(findings: list[Finding]) -> dict:
    counts = defaultdict(int)
    for finding in findings:
        counts[finding.status] += 1
    confirmed, dismissed = counts["confirmed"], counts["dismissed"]
    reviewed = confirmed + dismissed
    return {
        "findings": len(findings),
        "confirmed": confirmed,
        "dismissed": dismissed,
        "resolved": counts["resolved"],
        "needs_review": counts["needs_review"],
        # Resolved findings were real issues that got fixed; they count as confirmed.
        "precision": round((confirmed + counts["resolved"]) / (reviewed + counts["resolved"]), 4)
        if reviewed + counts["resolved"]
        else None,
        "dismissal_rate": round(dismissed / reviewed, 4) if reviewed else None,
    }

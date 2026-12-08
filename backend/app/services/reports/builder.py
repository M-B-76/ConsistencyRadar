"""Audit reports: Markdown, printable HTML, CSV, and JSON.

The report is organised by issue (grouped findings) so a reader sees each
problem once, with the evidence for every finding underneath it.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from html import escape
from io import StringIO
import json

FORMATS = {
    "markdown": ("text/markdown; charset=utf-8", "md"),
    "html": ("text/html; charset=utf-8", "html"),
    "csv": ("text/csv; charset=utf-8", "csv"),
    "json": ("application/json", "json"),
}


def build_report(data: dict, report_format: str) -> str:
    if report_format == "markdown":
        return _markdown(data)
    if report_format == "html":
        return _html(data)
    if report_format == "csv":
        return _csv(data)
    if report_format == "json":
        return json.dumps(data, indent=2, default=str)
    raise ValueError(f"format must be one of: {', '.join(FORMATS)}.")


def report_data(
    project, sources, rules, groups, findings, statuses: set[str] | None, unsupported=()
) -> dict:
    """Assemble the report content; ``statuses`` limits which findings are included."""
    included = [f for f in findings if statuses is None or f.status in statuses]
    included_ids = {f.id for f in included}
    findings_by_id = {f.id: f for f in included}
    issues = []
    for group in groups:
        members = [findings_by_id[i] for i in group.finding_ids if i in included_ids]
        if members:
            issues.append({"group": group, "findings": members})
    by_severity: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for finding in included:
        by_severity[finding.severity] = by_severity.get(finding.severity, 0) + 1
        by_status[finding.status] = by_status.get(finding.status, 0) + 1
    return {
        "project": {"id": project.id, "name": project.name},
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status_filter": sorted(statuses) if statuses else None,
        "sources": [{"filename": d.filename, "source_type": d.source_type} for d in sources],
        "rules": [
            {"text": r.text, "severity": r.severity, "enabled": r.enabled} for r in rules
        ],
        "summary": {
            "issues": len(issues),
            "findings": len(included),
            "by_severity": by_severity,
            "by_status": by_status,
        },
        "issues": [
            {
                **issue["group"].model_dump(exclude={"finding_ids"}),
                "findings": [finding.model_dump(mode="json") for finding in issue["findings"]],
            }
            for issue in issues
        ],
        "unsupported_claims": [
            check.model_dump(mode="json") for check in unsupported
            if statuses is None or check.status in statuses
        ],
    }


def _location(claim: dict) -> str:
    parts = [claim["filename"]]
    if claim.get("page_number"):
        parts.append(f"page {claim['page_number']}")
    if claim.get("section"):
        parts.append(f"section \"{claim['section']}\"")
    return ", ".join(parts)


def _status(value: str) -> str:
    return value.replace("_", " ")


def _markdown(data: dict) -> str:
    lines = [
        f"# Consistency report: {data['project']['name']}",
        "",
        f"Generated {data['generated_at']}"
        + (f" · statuses: {', '.join(data['status_filter'])}" if data["status_filter"] else ""),
        "",
        "## Summary",
        "",
        f"- Issues: {data['summary']['issues']}",
        f"- Findings: {data['summary']['findings']}",
        "- By severity: " + (", ".join(f"{k} {v}" for k, v in sorted(data["summary"]["by_severity"].items())) or "none"),
        "- By status: " + (", ".join(f"{_status(k)} {v}" for k, v in sorted(data["summary"]["by_status"].items())) or "none"),
        "",
        "## Sources",
        "",
        *[f"- {s['filename']} ({s['source_type']})" for s in data["sources"]],
    ]
    if data["rules"]:
        lines += ["", "## Compliance rules", ""]
        lines += [
            f"- [{r['severity']}] {r['text']}" + ("" if r["enabled"] else " (disabled)") for r in data["rules"]
        ]
    lines += ["", "## Issues", ""]
    if not data["issues"]:
        lines.append("No findings.")
    for number, issue in enumerate(data["issues"], start=1):
        lines += [
            f"### {number}. {issue['title']} — {issue['severity']}",
            "",
            f"{issue['finding_count']} finding(s) across {issue['claim_count']} claims · status: {_status(issue['status'])}",
            "",
            "| Value | Claims | Sources |",
            "|---|---|---|",
            *[
                f"| {_md_cell(v['label'])} | {v['claim_count']} | {_md_cell(', '.join(v['filenames']))} |"
                for v in issue["values"]
            ],
            "",
            f"**Recommendation:** {issue['recommendation']}",
            "",
        ]
        for finding in issue["findings"]:
            lines += [
                f"- **{finding['finding_type'].replace('_', ' ')}** · {finding['severity']} · "
                f"{round(finding['confidence'] * 100)}% · {_status(finding['status'])}",
                f"  - {finding['explanation']}",
                f"  - A: \"{finding['claim_a']['text']}\" ({_location(finding['claim_a'])})",
                f"  - B: \"{finding['claim_b']['text']}\" ({_location(finding['claim_b'])})",
            ]
        lines.append("")
    if data["unsupported_claims"]:
        lines += ["## Unsupported claims", ""]
        for check in data["unsupported_claims"]:
            searched = ", ".join(sorted({excerpt["filename"] for excerpt in check["searched"]})) or "nothing"
            lines += [
                f"- **{check['verdict']}** · {round(check['confidence'] * 100)}% · {_status(check['status'])}",
                f"  - \"{check['claim']['text']}\" ({_location(check['claim'])})",
                f"  - {check['explanation']} Searched: {searched}.",
            ]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|")


def _csv(data: dict) -> str:
    buffer = StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "issue", "issue_severity", "finding_id", "type", "severity", "confidence", "status",
        "claim_a", "source_a", "page_a", "section_a", "claim_b", "source_b", "page_b",
        "section_b", "explanation", "recommendation",
    ])
    for issue in data["issues"]:
        for f in issue["findings"]:
            a, b = f["claim_a"], f["claim_b"]
            writer.writerow([
                issue["title"], issue["severity"], f["id"], f["finding_type"], f["severity"],
                f["confidence"], f["status"],
                a["text"], a["filename"], a.get("page_number") or "", a.get("section") or "",
                b["text"], b["filename"], b.get("page_number") or "", b.get("section") or "",
                f["explanation"], f.get("recommendation") or "",
            ])
    return buffer.getvalue()


_SEVERITY_COLORS = {"CRITICAL": "#b42318", "HIGH": "#c4320a", "MEDIUM": "#b54708", "LOW": "#475467", "INFO": "#475467"}


def _html(data: dict) -> str:
    e = escape
    summary = data["summary"]
    issues_html = []
    for number, issue in enumerate(data["issues"], start=1):
        values = "".join(
            f"<tr><td>{e(v['label'])}</td><td>{v['claim_count']}</td><td>{e(', '.join(v['filenames']))}</td></tr>"
            for v in issue["values"]
        )
        findings = "".join(
            f"""<li><p><strong>{e(f['finding_type'].replace('_', ' '))}</strong> · {e(f['severity'])} ·
            {round(f['confidence'] * 100)}% · {e(_status(f['status']))}</p>
            <p>{e(f['explanation'])}</p>
            <blockquote>{e(f['claim_a']['text'])}<cite>{e(_location(f['claim_a']))}</cite></blockquote>
            <blockquote>{e(f['claim_b']['text'])}<cite>{e(_location(f['claim_b']))}</cite></blockquote></li>"""
            for f in issue["findings"]
        )
        color = _SEVERITY_COLORS.get(issue["severity"], "#475467")
        issues_html.append(
            f"""<section class="issue" style="border-left-color:{color}">
            <h3>{number}. {e(issue['title'])} <span style="color:{color}">{e(issue['severity'])}</span></h3>
            <p class="meta">{issue['finding_count']} finding(s) across {issue['claim_count']} claims ·
            status: {e(_status(issue['status']))}</p>
            <table><thead><tr><th>Value</th><th>Claims</th><th>Sources</th></tr></thead><tbody>{values}</tbody></table>
            <p class="recommendation"><strong>Recommendation:</strong> {e(issue['recommendation'])}</p>
            <ol class="findings">{findings}</ol></section>"""
        )
    rules = "".join(
        f"<li>[{e(r['severity'])}] {e(r['text'])}{'' if r['enabled'] else ' (disabled)'}</li>"
        for r in data["rules"]
    )
    unsupported_html = "".join(
        f"<li><p><strong>{e(c['verdict'])}</strong> · {round(c['confidence'] * 100)}% · "
        f"{e(_status(c['status']))}</p><blockquote>{e(c['claim']['text'])}"
        f"<cite>{e(_location(c['claim']))}</cite></blockquote><p>{e(c['explanation'])}</p></li>"
        for c in data["unsupported_claims"]
    )
    sources = "".join(
        f"<li>{e(s['filename'])} ({e(s['source_type'])})</li>" for s in data["sources"]
    )
    severities = ", ".join(f"{e(k)} {v}" for k, v in sorted(summary["by_severity"].items())) or "none"
    statuses = ", ".join(f"{e(_status(k))} {v}" for k, v in sorted(summary["by_status"].items())) or "none"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Consistency report: {e(data['project']['name'])}</title>
<style>
body {{ color: #101828; font: 14px/1.5 system-ui, sans-serif; margin: 0 auto; max-width: 900px; padding: 32px 16px; }}
h1 {{ font-size: 26px; margin: 0 0 4px; }} h2 {{ border-bottom: 1px solid #d0d5dd; margin-top: 32px; padding-bottom: 4px; }}
.meta {{ color: #475467; }} .issue {{ border-left: 4px solid; break-inside: avoid; margin: 20px 0; padding: 4px 0 4px 16px; }}
table {{ border-collapse: collapse; margin: 8px 0; width: 100%; }} th, td {{ border: 1px solid #d0d5dd; padding: 4px 8px; text-align: left; }}
blockquote {{ background: #f9fafb; border-left: 3px solid #d0d5dd; margin: 6px 0; padding: 6px 10px; }}
cite {{ color: #475467; display: block; font-size: 12px; font-style: normal; }}
.recommendation {{ background: #eff8ff; padding: 8px 10px; }} .findings li {{ margin-bottom: 12px; }}
@media print {{ body {{ padding: 0; }} }}
</style></head><body>
<h1>Consistency report: {e(data['project']['name'])}</h1>
<p class="meta">Generated {e(data['generated_at'])}{' · statuses: ' + e(', '.join(data['status_filter'])) if data['status_filter'] else ''}</p>
<h2>Summary</h2>
<p>{summary['issues']} issue(s), {summary['findings']} finding(s). By severity: {severities}. By status: {statuses}.</p>
<h2>Sources</h2><ul>{sources}</ul>
{f'<h2>Compliance rules</h2><ul>{rules}</ul>' if rules else ''}
<h2>Issues</h2>{''.join(issues_html) or '<p>No findings.</p>'}
{f'<h2>Unsupported claims</h2><ol class="findings">{unsupported_html}</ol>' if unsupported_html else ''}
</body></html>
"""

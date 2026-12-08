"""Notify a webhook when an analysis run finds new important findings.

Configuration (all optional; nothing is sent without NOTIFY_WEBHOOK_URL):

* ``NOTIFY_WEBHOOK_URL``: an incoming-webhook URL. The body is Slack-compatible
  (``{"text": ...}``) and also carries structured fields for other receivers.
* ``NOTIFY_MIN_SEVERITY``: lowest severity that triggers a message (HIGH).
* ``NOTIFY_INCLUDE_TEXT``: include the claims of new findings. Off by default,
  because a webhook usually leaves the local network and documents may be
  confidential; by default only counts, the project name, and a link are sent.
* ``PUBLIC_BASE_URL``: base URL used for the dashboard link.

A failing webhook never fails the analysis; it is logged instead.
"""

from __future__ import annotations

import os

import httpx

from app.core.logging import get_logger

SEVERITIES = ["INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"]
_ICONS = {"CRITICAL": "🔴", "HIGH": "🟠", "MEDIUM": "🟡", "LOW": "⚪", "INFO": "⚪"}
logger = get_logger("notifications")


def notification_settings() -> dict | None:
    url = os.getenv("NOTIFY_WEBHOOK_URL", "").strip()
    if not url:
        return None
    minimum = os.getenv("NOTIFY_MIN_SEVERITY", "HIGH").strip().upper()
    if minimum not in SEVERITIES:
        raise ValueError(f"NOTIFY_MIN_SEVERITY must be one of {', '.join(SEVERITIES)}.")
    return {
        "url": url,
        "min_severity": minimum,
        "include_text": os.getenv("NOTIFY_INCLUDE_TEXT", "").lower() in {"1", "true", "yes"},
        "base_url": os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
    }


def build_message(project, run_id: str, findings, settings: dict) -> dict | None:
    """The webhook payload for a run's new findings, or None when nothing qualifies."""
    threshold = SEVERITIES.index(settings["min_severity"])
    important = [f for f in findings if SEVERITIES.index(f.severity) >= threshold]
    if not important:
        return None
    counts = {severity: 0 for severity in reversed(SEVERITIES)}
    for finding in important:
        counts[finding.severity] += 1
    top = max(important, key=lambda f: SEVERITIES.index(f.severity)).severity
    summary = ", ".join(f"{count} {severity.lower()}" for severity, count in counts.items() if count)
    link = f"{settings['base_url']}/app/?project={project.id}"
    lines = [
        f"{_ICONS[top]} Consistency Radar: {len(important)} new finding(s) in project "
        f"\"{project.name}\" ({summary}).",
        f"Review: {link}",
    ]
    details = []
    if settings["include_text"]:
        for finding in important[:5]:
            lines.append(f"• [{finding.severity}] \"{finding.claim_a.text[:140]}\" vs \"{finding.claim_b.text[:140]}\"")
            details.append({
                "severity": finding.severity, "type": finding.finding_type,
                "claim_a": finding.claim_a.text, "claim_b": finding.claim_b.text,
            })
        if len(important) > 5:
            lines.append(f"…and {len(important) - 5} more.")
    return {
        "text": "\n".join(lines),
        "project_id": project.id,
        "project_name": project.name,
        "run_id": run_id,
        "new_findings": len(important),
        "by_severity": {k: v for k, v in counts.items() if v},
        "url": link,
        "findings": details,
    }


def send(message: dict, url: str, client: httpx.Client | None = None) -> bool:
    try:
        response = (client or httpx.Client(timeout=10.0)).post(url, json=message)
        response.raise_for_status()
        return True
    except httpx.HTTPError as error:
        logger.warning(
            "notification failed",
            extra={"run_id": message.get("run_id"), "error_type": error.__class__.__name__},
        )
        return False

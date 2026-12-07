"""Keep a server project in step with a local folder (continuous monitoring).

    consistency-radar sync docs/ --server http://127.0.0.1:8010 --project "Security docs" \\
        --create --analyze ollama --watch 300

Each pass uploads files that are new or whose content changed (a changed file
becomes a new version on the server, which retires findings based on the old
text), reports files that disappeared locally (deleting them with --prune),
and, when something changed, starts an analysis and prints what it found and
resolved. Unchanged files are detected by content hash and not sent again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import os
from pathlib import Path
import time

import httpx


class SyncError(RuntimeError):
    pass


@dataclass
class SyncResult:
    uploaded: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: int = 0
    missing: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    run: dict | None = None

    @property
    def changed(self) -> bool:
        return bool(self.uploaded or self.updated or self.deleted)


class RadarClient:
    """Minimal API client; ``http`` can be any httpx-compatible client (e.g. a test client)."""

    def __init__(self, server: str, token: str | None = None, http: httpx.Client | None = None) -> None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.http = http or httpx.Client(base_url=server.rstrip("/"), timeout=120.0)
        self.http.headers.update(headers)

    def request(self, method: str, path: str, **kwargs):
        try:
            response = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise SyncError(f"Cannot reach the server: {error}") from error
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text[:200]
            message = detail.get("message") if isinstance(detail, dict) else detail
            raise SyncError(f"{method} {path} failed ({response.status_code}): {message}")
        return response.json() if response.content else None

    def resolve_project(self, project: str, create: bool) -> dict:
        projects = self.request("GET", "/api/projects")
        for item in projects:
            if project in (item["id"], item["name"]):
                return item
        if not create:
            raise SyncError(f"No project with id or name '{project}'. Use --create to create it.")
        return self.request("POST", "/api/projects", json={"name": project})


def sync_once(
    client: RadarClient,
    project_id: str,
    files: list[tuple[str, Path]],
    prune: bool = False,
    analyze: str | None = None,
    run_timeout: float = 3600.0,
    rejected: dict[str, str] | None = None,
) -> SyncResult:
    """One pass: ``files`` are (name on the server, local path) pairs.

    ``rejected`` remembers files the server refused (name -> content hash), so a
    watch loop does not resend an unchanged file that has nothing to analyse.
    """
    rejected = rejected if rejected is not None else {}
    result = SyncResult()
    current = {doc["filename"]: doc for doc in client.request("GET", f"/api/projects/{project_id}/documents")}
    local_names = set()
    for name, path in files:
        local_names.add(name)
        content = path.read_bytes()
        digest = sha256(content).hexdigest()
        existing = current.get(name)
        if (existing is not None and existing["content_hash"] == digest) or rejected.get(name) == digest:
            result.unchanged += 1
            continue
        try:
            client.request(
                "POST", f"/api/projects/{project_id}/sources",
                files={"file": (name, content, "application/octet-stream")},
            )
        except SyncError as error:
            rejected[name] = digest
            if "No checkable facts" not in str(error):  # e.g. code without constants: not an error
                result.errors.append(f"{name}: {error}")
            continue
        (result.updated if existing is not None else result.uploaded).append(name)

    for name, doc in current.items():
        if name in local_names:
            continue
        if prune:
            client.request(
                "DELETE", f"/api/projects/{project_id}/sources/{doc['source_id']}",
                params={"all_versions": "true"},
            )
            result.deleted.append(name)
        else:
            result.missing.append(name)

    if analyze and result.changed:
        result.run = _run_analysis(client, project_id, analyze, run_timeout)
    return result


def _run_analysis(client: RadarClient, project_id: str, provider: str, timeout: float) -> dict:
    try:
        run = client.request("POST", f"/api/projects/{project_id}/analysis-runs", params={"provider": provider})
    except SyncError as error:
        if "(409)" not in str(error):
            raise
        return {"status": "skipped", "error": "an analysis is already running for this project"}
    deadline = time.monotonic() + timeout
    while True:
        run = client.request("GET", f"/api/projects/{project_id}/analysis-runs/{run['id']}")
        if run["status"] not in {"queued", "running"}:
            break
        if time.monotonic() > deadline:
            return {**run, "status": "still running"}
        time.sleep(2)
    history = client.request("GET", f"/api/projects/{project_id}/analysis-runs", params={"limit": 20})
    return next((entry for entry in history if entry["id"] == run["id"]), run)


def describe(result: SyncResult) -> list[str]:
    lines = [
        f"uploaded {len(result.uploaded)}, updated {len(result.updated)}, unchanged {result.unchanged}"
        + (f", deleted {len(result.deleted)}" if result.deleted else "")
    ]
    lines += [f"  + {name}" for name in result.uploaded]
    lines += [f"  ~ {name}" for name in result.updated]
    lines += [f"  - {name}" for name in result.deleted]
    if result.missing:
        lines.append(f"  {len(result.missing)} file(s) exist only on the server (use --prune to delete): "
                     + ", ".join(result.missing))
    lines += [f"  error: {error}" for error in result.errors]
    if result.run:
        run = result.run
        if run.get("status") == "completed":
            lines.append(f"analysis completed: {run.get('new_findings', 0)} new, "
                         f"{run.get('resolved_findings', 0)} resolved, {run.get('finding_count', 0)} total findings")
        else:
            lines.append(f"analysis {run.get('status')}: {run.get('error') or ''}".rstrip(": "))
    return lines


def token_from_environment() -> str | None:
    return os.getenv("API_TOKEN") or None

"""Command-line consistency check for CI pipelines and pull requests.

    consistency-radar check docs/ README.md --rules compliance-rules.txt --fail-on HIGH

Ingests the given files (directories are searched recursively for supported
formats) into a temporary database, runs the deterministic analysis plus any
compliance rules, prints a report, and exits with status 1 when a finding at
or above ``--fail-on`` severity is found. Nothing is sent over the network.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from io import BytesIO
from pathlib import Path
import shutil
import sys
import tempfile
import time

SEVERITIES = ["INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"]
EXIT_OK, EXIT_FINDINGS, EXIT_ERROR = 0, 1, 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="consistency-radar", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Check files for contradictions and rule violations.")
    check.add_argument("paths", nargs="+", type=Path, help="Files or directories to check.")
    check.add_argument("--rules", type=Path, help="Text file with one compliance rule per line.")
    check.add_argument(
        "--fail-on", choices=[*SEVERITIES, "never"], default="HIGH",
        help="Exit with status 1 if a finding has at least this severity (default: HIGH).",
    )
    check.add_argument(
        "--format", choices=["text", "markdown", "json", "html", "csv"], default="text",
        help="Report format printed to stdout (default: text).",
    )
    check.add_argument("--output", type=Path, help="Write the report to this file instead of stdout.")

    sync = commands.add_parser("sync", help="Upload a folder's new and changed files to a server project.")
    sync.add_argument("folder", type=Path, help="Folder to mirror into the project.")
    sync.add_argument("--server", default="http://127.0.0.1:8000", help="API base URL.")
    sync.add_argument("--project", required=True, help="Project id or name.")
    sync.add_argument("--create", action="store_true", help="Create the project if it does not exist.")
    sync.add_argument("--prune", action="store_true", help="Delete server sources whose file was removed locally.")
    sync.add_argument(
        "--analyze", choices=["deterministic", "ollama", "azure"],
        help="Start an analysis with this provider when something changed.",
    )
    sync.add_argument("--watch", type=float, metavar="SECONDS", help="Repeat every SECONDS until interrupted.")

    worker = commands.add_parser("worker", help="Execute queued analysis runs (RUN_EXECUTION=worker).")
    worker.add_argument("--poll", type=float, default=2.0, help="Seconds between queue checks (default: 2).")
    worker.add_argument("--once", action="store_true", help="Process the queue until empty, then exit.")
    worker.add_argument("--name", help="Worker name shown on runs (default: host and process id).")

    user = commands.add_parser("create-user", help="Create a user account (AUTH_MODE=users).")
    user.add_argument("username")
    user.add_argument("--admin", action="store_true", help="Grant access to all projects and user management.")
    user.add_argument(
        "--password-env", metavar="VARIABLE",
        help="Read the password from this environment variable instead of prompting.",
    )
    args = parser.parse_args(argv)
    # Document text can hold characters the console encoding cannot show
    # (e.g. a cp1252 Windows pipe); replace them instead of crashing.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if args.command == "sync":
        return run_sync(args)
    if args.command == "create-user":
        return run_create_user(args)
    if args.command == "worker":
        return run_worker(args)
    return run_check(args)


def run_worker(args, service=None) -> int:
    """Claim and execute queued runs from the database configured by DATABASE_URL.

    Several workers can share a database: a run is claimed with a conditional
    update, so it is executed once. Runs whose worker stopped reporting progress
    are queued again (at most twice) by the next worker that checks.
    """
    import socket

    from app.services.ingestion.service import IngestionService

    name = args.name or f"{socket.gethostname()}:{os.getpid()}"
    own_service = service is None
    service = service or IngestionService()
    print(f"Worker {name} started.", flush=True)
    try:
        while True:
            service.requeue_stale_runs()
            run_id = service.claim_next_run(name)
            if run_id is None:
                if args.once:
                    return EXIT_OK
                time.sleep(args.poll)
                continue
            print(f"[{time.strftime('%H:%M:%S')}] running {run_id}", flush=True)
            # Already claimed: execute without claiming again.
            service.execute_claimed_run(run_id, name)
    except KeyboardInterrupt:
        return EXIT_OK
    finally:
        if own_service:
            service.dispose()


def run_create_user(args) -> int:
    """Create an account in the database configured by DATABASE_URL."""
    import getpass

    from app.services import accounts
    from app.services.ingestion.service import IngestionService

    if args.password_env:
        password = os.environ.get(args.password_env, "")
    else:
        password = getpass.getpass(f"Password for {args.username}: ")
        if password != getpass.getpass("Repeat the password: "):
            print("The passwords do not match.", file=sys.stderr)
            return EXIT_ERROR
    service = IngestionService()
    try:
        with service.sessions() as session:
            user = accounts.create_user(session, args.username, password, is_admin=args.admin)
            session.commit()
            print(f"Created {'administrator' if user.is_admin else 'user'} '{user.username}'.")
        return EXIT_OK
    except accounts.AccountError as error:
        print(str(error), file=sys.stderr)
        return EXIT_ERROR
    finally:
        service.dispose()


def run_sync(args, client=None) -> int:
    from app.services.parsing.parser import source_type_for
    from app.sync import RadarClient, SyncError, describe, sync_once, token_from_environment

    if not args.folder.is_dir():
        print(f"Not a folder: {args.folder}", file=sys.stderr)
        return EXIT_ERROR
    client = client or RadarClient(args.server, token_from_environment())
    rejected: dict[str, str] = {}
    try:
        project = client.resolve_project(args.project, args.create)
        print(f"Project: {project['name']} ({project['id']})")
        while True:
            files = [
                (path.relative_to(args.folder).as_posix(), path)
                for path in _collect([args.folder], source_type_for)
            ]
            result = sync_once(client, project["id"], files, args.prune, args.analyze, rejected=rejected)
            stamp = time.strftime("%H:%M:%S")
            for line in describe(result):
                print(f"[{stamp}] {line}")
            if not args.watch:
                return EXIT_ERROR if result.errors else EXIT_OK
            time.sleep(args.watch)
    except SyncError as error:
        print(str(error), file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return EXIT_OK


def run_check(args) -> int:
    # Configure before importing the service: the deterministic engine only,
    # offline embeddings, and a throwaway database and storage folder.
    workdir = Path(tempfile.mkdtemp(prefix="consistency-radar-check-"))
    os.environ["EMBEDDING_PROVIDER"] = "hash"
    from app.services.ingestion.service import IngestionService
    from app.services.parsing.parser import SUPPORTED_TYPES, source_type_for
    from app.services.storage.local import LocalSourceStorage

    files = _collect(args.paths, source_type_for)
    if not files:
        print("No supported files found (" + ", ".join(sorted(SUPPORTED_TYPES)) + ").", file=sys.stderr)
        return EXIT_ERROR

    service = IngestionService(
        f"sqlite:///{(workdir / 'check.db').as_posix()}",
        storage=LocalSourceStorage(workdir / "storage"),
    )
    try:
        project = service.create_project("consistency check")
        problems = _ingest(service, project.id, files)
        if args.rules:
            problems += _add_rules(service, project.id, args.rules)
        service.analyze(project.id)
        findings = service.list_findings(project.id)
        if args.format == "text":
            report = _text_report(service.finding_groups(project.id), findings, len(files), problems)
        else:
            report = service.report(project.id, "markdown" if args.format == "markdown" else args.format)
    finally:
        service.dispose()
        shutil.rmtree(workdir, ignore_errors=True)

    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        sys.stdout.write(report)

    if args.fail_on == "never":
        return EXIT_OK
    threshold = SEVERITIES.index(args.fail_on)
    failing = [f for f in findings if SEVERITIES.index(f.severity) >= threshold]
    if failing:
        print(f"\n{len(failing)} finding(s) at or above {args.fail_on}.", file=sys.stderr)
        return EXIT_FINDINGS
    return EXIT_OK


# Dependency, build, and tool folders: generated content, not project knowledge.
SKIPPED_DIRECTORIES = {
    "node_modules", "vendor", "venv", "env", "__pycache__", "dist", "build", "target",
    "site-packages", "bower_components", "coverage", "htmlcov",
}
# Lock files and other generated files that would only add noise.
SKIPPED_FILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "composer.lock",
    "cargo.lock", "pipfile.lock", "tsconfig.tsbuildinfo",
}
MAX_FILE_BYTES = 5 * 1024 * 1024


def _collect(paths: list[Path], type_of) -> list[Path]:
    def wanted(file: Path, root: Path | None) -> bool:
        if not file.is_file() or type_of(file.name) is None:
            return False
        if file.name.lower() in SKIPPED_FILES or file.stat().st_size > MAX_FILE_BYTES:
            return False
        if root is not None:
            folders = file.relative_to(root).parts[:-1]
            if any(part.startswith(".") or part.lower() in SKIPPED_DIRECTORIES for part in folders):
                return False
        return True

    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(p for p in sorted(path.rglob("*")) if wanted(p, path))
        elif wanted(path, None):
            files.append(path)
    unique, seen = [], set()
    for file in files:
        if file.resolve() not in seen:
            seen.add(file.resolve())
            unique.append(file)
    return unique


def _ingest(service, project_id: str, files: list[Path]) -> list[str]:
    from fastapi import UploadFile
    from starlette.datastructures import Headers

    from app.services.parsing.parser import NoCheckableContent

    problems = []
    common = Path(os.path.commonpath([f.resolve().parent for f in files]))
    for file in files:
        # Use paths relative to the common folder so evidence points at real files
        # and files with the same name in different folders are not treated as versions.
        name = file.resolve().relative_to(common).as_posix()
        upload = UploadFile(
            file=BytesIO(file.read_bytes()), filename=name,
            headers=Headers({"content-type": "application/octet-stream"}),
        )
        try:
            asyncio.run(service.ingest(project_id, upload))
        except NoCheckableContent:
            continue  # e.g. a code file without constants or routes: nothing to compare
        except ValueError as error:
            problems.append(f"{name}: {error}")
    return problems


def _add_rules(service, project_id: str, rules_file: Path) -> list[str]:
    problems = []
    for number, line in enumerate(rules_file.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        severity, text = "HIGH", line
        if line.startswith("[") and "]" in line:
            label, text = line[1:].split("]", 1)
            if label.strip().upper() in SEVERITIES:
                severity, text = label.strip().upper(), text.strip()
        try:
            service.create_rule(project_id, text, severity)
        except ValueError as error:
            problems.append(f"{rules_file}:{number}: {error}")
    return problems


def _text_report(groups, findings, file_count: int, problems: list[str]) -> str:
    lines = [f"Checked {file_count} file(s): {len(groups)} issue(s), {len(findings)} finding(s)."]
    for problem in problems:
        lines.append(f"warning: {problem}")
    for group in groups:
        lines.append("")
        lines.append(f"[{group.severity}] {group.title}")
        for value in group.values:
            tag = " (rule)" if value.includes_rule else ""
            lines.append(f"  {value.label}{tag}, {value.claim_count} claim(s):")
            for claim in value.claims:
                where = claim.filename + (f", page {claim.page_number}" if claim.page_number else "")
                lines.append(f"    - {where}: {claim.text}")
        lines.append(f"  -> {group.recommendation}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())

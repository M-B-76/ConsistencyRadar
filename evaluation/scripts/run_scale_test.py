"""Measure ingestion and analysis time on generated document sets.

Usage (from the repository root):

    python evaluation/scripts/run_scale_test.py
    python evaluation/scripts/run_scale_test.py --sizes 200 1000 3000 --documents 5

Documents mix claim sentences (numbers, units, bounds) with filler prose, and
a few deliberately conflicting values. Everything runs against a temporary
SQLite database with the offline hash embeddings unless --embedding ollama.
The semantic phase is simulated with an instant fake model so the numbers show
pipeline overhead, not model latency (that is reported per request instead).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import shutil
import tempfile
import time
from io import BytesIO
from pathlib import Path

SUBJECTS = [
    "user data", "audit logs", "session tokens", "backup copies", "invoices", "access logs",
    "support tickets", "api keys", "debug logs", "chat transcripts", "build artifacts",
    "customer records", "password hashes", "upload files", "email archives",
]
TEMPLATES = [
    ("{subject} are retained for {n} days.", lambda: random.choice([7, 14, 30, 60, 90])),
    ("{subject} must be deleted after {n} months.", lambda: random.choice([1, 3, 6, 12])),
    ("The maximum size of {subject} is {n} MB.", lambda: random.choice([5, 10, 50, 100])),
    ("{subject} must be encrypted with AES-{n}.", lambda: random.choice([128, 256])),
    ("Access to {subject} requires at least {n} approvals.", lambda: random.choice([1, 2, 3])),
]
FILLER = [
    "This section describes how the team handles operational data.",
    "Responsibilities are shared between the platform and security teams.",
    "Questions about this document should be sent to the owners listed above.",
    "The process is reviewed regularly to keep it aligned with current practice.",
]


def generate_documents(
    claims_total: int, documents: int, drift_rate: float = 0.03, seed: int = 7
) -> list[str]:
    """Each (template, subject) has one agreed value; ``drift_rate`` of claims deviate."""
    random.seed(seed)
    agreed = {
        (template, subject): value()
        for template, value in TEMPLATES
        for subject in SUBJECTS
    }
    per_document = max(claims_total // documents, 1)
    texts = []
    for _ in range(documents):
        lines = []
        for _ in range(per_document):
            template, value = random.choice(TEMPLATES)
            subject = random.choice(SUBJECTS)
            number = value() if random.random() < drift_rate else agreed[(template, subject)]
            lines.append(template.format(subject=subject.capitalize(), n=number))
            if random.random() < 0.5:
                lines.append(random.choice(FILLER))
        texts.append("\n\n".join(" ".join(lines[i : i + 4]) for i in range(0, len(lines), 4)))
    return texts


class InstantLLM:
    model_name = "instant-fake"

    def complete(self, messages):
        return json.dumps(
            {"relationship": "unrelated", "severity": "INFO", "confidence": 0.5, "explanation": "n/a"}
        )


def measure(claims_total: int, documents: int, root: Path) -> dict:
    from fastapi import UploadFile
    from starlette.datastructures import Headers

    from app.services.ingestion.service import IngestionService
    from app.services.storage.local import LocalSourceStorage

    database = root / f"scale-{claims_total}.db"
    service = IngestionService(
        f"sqlite:///{database.as_posix()}",
        storage=LocalSourceStorage(root / f"storage-{claims_total}"),
        llm_factory=lambda _provider: InstantLLM(),
    )
    project = service.create_project(f"Scale {claims_total}")

    started = time.perf_counter()
    stats = []
    for index, text in enumerate(generate_documents(claims_total, documents)):
        upload = UploadFile(
            file=BytesIO(text.encode()), filename=f"doc{index}.txt",
            headers=Headers({"content-type": "text/plain"}),
        )
        stats.append(asyncio.run(service.ingest(project.id, upload)).ingestion)
    ingest_seconds = time.perf_counter() - started

    results = {"claims_requested": claims_total, "documents": documents}
    results["claims_extracted"] = sum(stat.claim_count for stat in stats)
    results["ingest_seconds"] = round(ingest_seconds, 2)
    results["embed_seconds"] = round(sum(stat.timings["embed"] for stat in stats) / 1000, 2)

    for provider in ("deterministic", "ollama"):
        run = service.create_analysis_run(project.id, provider)
        started = time.perf_counter()
        service.execute_analysis_run(run.id)
        elapsed = time.perf_counter() - started
        stored = service.get_analysis_run(project.id, run.id)
        if stored.status != "completed":
            raise RuntimeError(f"{provider} run failed: {stored.error}")
        results[provider] = {
            "seconds": round(elapsed, 2),
            "findings": stored.finding_count,
            "candidate_pairs": stored.candidate_pair_count,
            "pair_limit_reached": stored.pair_limit_reached,
            "phase_ms": stored.timings,
        }
    service.dispose()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=[100, 500, 1500])
    parser.add_argument("--documents", type=int, default=5)
    parser.add_argument("--embedding", choices=["hash", "ollama"], default="hash")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.environ["EMBEDDING_PROVIDER"] = args.embedding

    root = Path(tempfile.mkdtemp(prefix="consistency-radar-scale-"))
    try:
        report = [measure(size, args.documents, root) for size in args.sizes]
    finally:
        shutil.rmtree(root, ignore_errors=True)

    header = f"{'claims':>7} {'ingest s':>9} {'determ. s':>10} {'llm-path s':>11} {'pairs':>6} {'findings':>9}"
    print(header)
    for row in report:
        print(
            f"{row['claims_extracted']:>7} {row['ingest_seconds']:>9} "
            f"{row['deterministic']['seconds']:>10} {row['ollama']['seconds']:>11} "
            f"{row['ollama']['candidate_pairs']:>6} {row['deterministic']['findings']:>9}"
        )
    print("\nPhase timings (ms) for the largest set, LLM path:")
    for phase, ms in report[-1]["ollama"]["phase_ms"].items():
        print(f"  {phase:<18} {ms}")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nReport written to {args.output}")


if __name__ == "__main__":
    main()

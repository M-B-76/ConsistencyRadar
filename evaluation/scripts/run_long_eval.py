"""Evaluate the full pipeline on labelled multi-paragraph documents.

Usage (from the repository root, with the LLM host reachable):

    python evaluation/scripts/run_long_eval.py
    python evaluation/scripts/run_long_eval.py --cases datasheet-vs-load-test --output evaluation/benchmarks/long-ollama.json

Each case is ingested into a throwaway project and analysed exactly as the API
does (rules, LLM claim extraction, LLM comparison, evidence check). Findings
are scored per sentence pair against the labels in
``evaluation/datasets/long_documents.json``:

* a finding whose two claims contain the two fragments of a labelled conflict
  is a hit (each labelled conflict counts once for recall);
* a finding matching an "acceptable" pair (ambiguous, or involving a summary
  sentence that restates others) is neither a hit nor a false alarm;
* any other finding is a false alarm.

Unsupported-claim detection is scored on the cases that label it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import tempfile
import time
from io import BytesIO
from pathlib import Path

DATASET = Path(__file__).parents[1] / "datasets" / "long_documents.json"


def _matches(pair: list[str], text_a: str, text_b: str) -> bool:
    first, second = pair
    return (first in text_a and second in text_b) or (second in text_a and first in text_b)


def score_case(case: dict, findings: list, checks: list) -> dict:
    hits, acceptable, false_alarms = [], [], []
    found_conflicts: set[int] = set()
    for finding in findings:
        a, b = finding.claim_a.text, finding.claim_b.text
        matched = [i for i, pair in enumerate(case["conflicts"]) if _matches(pair, a, b)]
        if matched:
            hits.append(finding)
            found_conflicts.update(matched)
        elif any(_matches(pair, a, b) for pair in case["acceptable"]):
            acceptable.append(finding)
        else:
            false_alarms.append(finding)

    flagged = [c for c in checks if c.verdict in {"unsupported", "contradicted"}]
    unsupported_scored = bool(case["unsupported"] or case["supported"])
    unsupported_hits = {f for f in case["unsupported"] if any(f in c.claim.text for c in flagged)}
    unsupported_false = [
        c for c in flagged if unsupported_scored and not any(f in c.claim.text for f in case["unsupported"])
    ]
    return {
        "id": case["id"],
        "findings": len(findings),
        "hits": len(hits),
        "acceptable": len(acceptable),
        "false_alarms": len(false_alarms),
        "conflicts": len(case["conflicts"]),
        "conflicts_found": len(found_conflicts),
        "missed": [case["conflicts"][i] for i in range(len(case["conflicts"])) if i not in found_conflicts],
        "hit_pairs": [
            {"a": f.claim_a.text[:160], "b": f.claim_b.text[:160], "detector": f.detector,
             "why": f.explanation[:300]}
            for f in hits
        ],
        "false_alarm_pairs": [
            {"a": f.claim_a.text[:160], "b": f.claim_b.text[:160], "severity": f.severity,
             "confidence": f.confidence, "detector": f.detector, "why": f.explanation[:300]}
            for f in false_alarms
        ],
        "unsupported_labels": len(case["unsupported"]),
        "unsupported_found": len(unsupported_hits),
        "unsupported_false_alarms": [c.claim.text[:160] for c in unsupported_false],
        "evidence_checks": [
            {"claim": c.claim.text[:160], "verdict": c.verdict, "confidence": c.confidence} for c in checks
        ],
    }


def run_case(case: dict, provider: str, root: Path) -> dict:
    from fastapi import UploadFile
    from starlette.datastructures import Headers

    from app.services.ingestion.service import IngestionService
    from app.services.storage.local import LocalSourceStorage

    folder = root / case["id"]
    folder.mkdir(parents=True, exist_ok=True)
    service = IngestionService(
        f"sqlite:///{(folder / 'eval.db').as_posix()}", storage=LocalSourceStorage(folder / "storage")
    )
    try:
        project = service.create_project(case["id"])
        for filename, text in case["documents"].items():
            upload = UploadFile(file=BytesIO(text.encode()), filename=filename,
                                headers=Headers({"content-type": "text/plain"}))
            asyncio.run(service.ingest(project.id, upload))
        started = time.perf_counter()
        run = service.create_analysis_run(project.id, provider)
        service.execute_analysis_run(run.id)
        run = service.get_analysis_run(project.id, run.id)
        if run.status != "completed":
            raise RuntimeError(f"{case['id']}: analysis {run.status}: {run.error}")
        result = score_case(case, service.list_findings(project.id), service.evidence_checks(project.id, True))
        result.update(
            seconds=round(time.perf_counter() - started, 1),
            claims=run.claim_count,
            candidate_pairs=run.candidate_pair_count,
            compared_pairs=run.compared_pair_count,
            issues=len(service.finding_groups(project.id)),
        )
        return result
    finally:
        service.dispose()


def totals(results: list[dict]) -> dict:
    hits = sum(r["hits"] for r in results)
    false_alarms = sum(r["false_alarms"] for r in results)
    conflicts = sum(r["conflicts"] for r in results)
    found = sum(r["conflicts_found"] for r in results)
    labels = sum(r["unsupported_labels"] for r in results)
    unsupported_found = sum(r["unsupported_found"] for r in results)
    unsupported_false = sum(len(r["unsupported_false_alarms"]) for r in results)
    return {
        "precision": round(hits / (hits + false_alarms), 3) if hits + false_alarms else None,
        "recall": round(found / conflicts, 3) if conflicts else None,
        "hits": hits,
        "acceptable": sum(r["acceptable"] for r in results),
        "false_alarms": false_alarms,
        "conflicts_found": f"{found}/{conflicts}",
        "issues": sum(r["issues"] for r in results),
        "unsupported_recall": f"{unsupported_found}/{labels}",
        "unsupported_false_alarms": unsupported_false,
        "compared_pairs": sum(r["compared_pairs"] for r in results),
        "seconds": round(sum(r["seconds"] for r in results), 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", choices=["ollama", "azure", "deterministic"], default="ollama")
    parser.add_argument("--embedding", choices=["ollama", "hash"], default="ollama")
    parser.add_argument("--cases", nargs="*", help="Only these case ids.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.environ["EMBEDDING_PROVIDER"] = args.embedding

    cases = json.loads(DATASET.read_text(encoding="utf-8"))
    if args.cases:
        cases = [case for case in cases if case["id"] in args.cases]
    root = Path(tempfile.mkdtemp(prefix="radar-long-eval-"))
    try:
        results = []
        for case in cases:
            result = run_case(case, args.provider, root)
            results.append(result)
            print(
                f"{result['id']:<40} conflicts {result['conflicts_found']}/{result['conflicts']}  "
                f"findings {result['findings']} (hits {result['hits']}, acceptable {result['acceptable']}, "
                f"false {result['false_alarms']})  issues {result['issues']}  "
                f"unsupported {result['unsupported_found']}/{result['unsupported_labels']}  "
                f"pairs {result['compared_pairs']}  {result['seconds']}s",
                flush=True,
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    summary = totals(results)
    print("\nTotal:", json.dumps(summary))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({"summary": summary, "cases": results}, indent=2), encoding="utf-8")
        print(f"Report written to {args.output}")


if __name__ == "__main__":
    main()

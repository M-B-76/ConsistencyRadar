"""Run the contradiction benchmark and report detection quality.

Usage (from the repository root):

    python evaluation/scripts/run_benchmark.py
    python evaluation/scripts/run_benchmark.py --provider ollama
    python evaluation/scripts/run_benchmark.py --output evaluation/benchmarks/baseline.json

The deterministic provider runs offline. The ``ollama`` and ``azure`` providers
mirror the API's hybrid analysis: deterministic conflicts count directly, and
every other cross-document pair of extracted claims is sent to the configured
LLM, using the same environment variables as the API.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

from app.models.entities import Claim
from app.services.analysis.comparator import compare_claims
from app.services.claims.extractor import extract_claims

DATASET_PATH = Path(__file__).parents[1] / "datasets" / "contradictions.json"

# A detector receives the claims extracted from each document of a case and
# returns whether it reports at least one finding.
Detector = Callable[[list[list[Claim]]], bool]


def claims_for_case(case: dict, llm=None) -> list[list[Claim]]:
    """Extract claims from every document of a case, grouped per document.

    With ``llm``, statements the model finds (and that appear verbatim) are
    added, as the analysis does with LLM claim extraction enabled.
    """
    grouped: list[list[Claim]] = []
    for doc_index, text in enumerate(case["documents"]):
        claims = [
            Claim(
                id=f"{case['id']}-{doc_index}-{claim_index}",
                chunk_id=f"chunk-{doc_index}",
                **candidate.entity_fields(),
                start_offset=candidate.start_offset,
                end_offset=candidate.end_offset,
            )
            for claim_index, candidate in enumerate(extract_claims(text))
        ]
        if llm is not None:
            claims += _llm_statements(case["id"], doc_index, text, claims, llm)
        grouped.append(claims)
    return grouped


def _llm_statements(case_id: str, doc_index: int, text: str, existing: list[Claim], llm) -> list[Claim]:
    from app.services.claims.llm_extractor import extract_statements, statement_fields

    try:
        statements, _rejected = extract_statements(text, llm)
    except ValueError:
        return []
    added = []
    for index, statement in enumerate(statements):
        if any(statement.start_offset < c.end_offset and c.start_offset < statement.end_offset for c in existing):
            continue
        added.append(
            Claim(
                id=f"{case_id}-{doc_index}-llm{index}",
                chunk_id=f"chunk-{doc_index}",
                **statement_fields(statement),
                start_offset=statement.start_offset,
                end_offset=statement.end_offset,
            )
        )
    return added


def deterministic_detector(claims_by_document: list[list[Claim]]) -> bool:
    claims = [claim for document in claims_by_document for claim in document]
    return bool(compare_claims(claims))


def llm_pipeline(provider_name: str, extraction: bool = True):
    """(detector, claim builder) mirroring the API's hybrid analysis with an LLM provider."""
    from app.services.analysis.comparator import different_scopes, rules_can_decide
    from app.services.analysis.semantic import compare_with_llm
    from app.services.llm.provider import AzureOpenAIProvider, OllamaChatProvider

    provider = AzureOpenAIProvider() if provider_name == "azure" else OllamaChatProvider()

    def detect(claims_by_document: list[list[Claim]]) -> bool:
        # Rules first; the model only judges pairs the rules cannot evaluate.
        if deterministic_detector(claims_by_document):
            return True
        for index, first_document in enumerate(claims_by_document):
            for second_document in claims_by_document[index + 1 :]:
                for first in first_document:
                    for second in second_document:
                        if rules_can_decide(first, second) or different_scopes(first, second):
                            continue
                        decision = compare_with_llm(first, second, provider)
                        if decision.relationship != "unrelated":
                            return True
        return False

    def build(case: dict) -> list[list[Claim]]:
        return claims_for_case(case, provider if extraction else None)

    return detect, build


def run_benchmark(
    cases: list[dict],
    detector: Detector,
    claim_builder: Callable[[dict], list[list[Claim]]] = claims_for_case,
) -> dict:
    results = []
    for case in cases:
        started = time.perf_counter()
        error = None
        claims_by_document = [[] for _ in case["documents"]]
        try:
            claims_by_document = claim_builder(case)
            detected = detector(claims_by_document)
        except Exception as exc:  # an LLM failure counts as "not detected"
            detected, error = False, str(exc)
        results.append(
            {
                "id": case["id"],
                "category": case.get("category", "uncategorized"),
                "expected": case["expected_finding"],
                "detected": detected,
                "correct": detected == case["expected_finding"],
                "documents_with_claims": sum(bool(claims) for claims in claims_by_document),
                "document_count": len(claims_by_document),
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "error": error,
            }
        )

    by_category: dict[str, list[dict]] = defaultdict(list)
    for result in results:
        by_category[result["category"]].append(result)

    latencies = [result["latency_ms"] for result in results]
    return {
        "overall": _metrics(results),
        "by_category": {name: _metrics(items) for name, items in sorted(by_category.items())},
        "claim_extraction_coverage": _ratio(
            sum(result["documents_with_claims"] for result in results),
            sum(result["document_count"] for result in results),
        ),
        "latency_ms": {
            "mean": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
            "max": max(latencies, default=0.0),
        },
        "errors": sum(result["error"] is not None for result in results),
        "cases": results,
    }


def _metrics(results: list[dict]) -> dict:
    tp = sum(r["expected"] and r["detected"] for r in results)
    fp = sum(not r["expected"] and r["detected"] for r in results)
    tn = sum(not r["expected"] and not r["detected"] for r in results)
    fn = sum(r["expected"] and not r["detected"] for r in results)
    precision = _ratio(tp, tp + fp)
    recall = _ratio(tp, tp + fn)
    f1 = _ratio(2 * precision * recall, precision + recall) if precision and recall else 0.0
    return {
        "cases": len(results),
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "accuracy": _ratio(tp + tn, len(results)),
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_positive_rate": _ratio(fp, fp + tn),
    }


def _ratio(numerator: float, denominator: float) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def _print_report(report: dict, provider: str) -> None:
    overall = report["overall"]
    print(f"Provider: {provider}   Cases: {overall['cases']}")
    print(
        f"Accuracy {overall['accuracy']:.0%}  Precision {overall['precision']:.0%}  "
        f"Recall {overall['recall']:.0%}  F1 {overall['f1']:.2f}  "
        f"FPR {overall['false_positive_rate']:.0%}"
    )
    print(f"TP {overall['tp']}  FP {overall['fp']}  TN {overall['tn']}  FN {overall['fn']}")
    print(f"Claim extraction coverage: {report['claim_extraction_coverage']:.0%} of documents")
    print(
        f"Latency per case: mean {report['latency_ms']['mean']} ms, "
        f"max {report['latency_ms']['max']} ms   Errors: {report['errors']}"
    )
    print("\nBy category:")
    for name, metrics in report["by_category"].items():
        correct = metrics["tp"] + metrics["tn"]
        print(f"  {name:<32} {correct}/{metrics['cases']} correct  (FP {metrics['fp']}, FN {metrics['fn']})")
    failures = [case for case in report["cases"] if not case["correct"]]
    if failures:
        print("\nIncorrect cases:")
        for case in failures:
            kind = "false positive" if case["detected"] else "missed"
            extra = f"  error: {case['error']}" if case["error"] else ""
            print(
                f"  {case['id']:<36} {kind:<15} claims in "
                f"{case['documents_with_claims']}/{case['document_count']} docs{extra}"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", choices=["deterministic", "ollama", "azure"], default="deterministic")
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--output", type=Path, help="Write the full JSON report to this path.")
    parser.add_argument("--min-f1", type=float, help="Exit with an error if F1 falls below this.")
    parser.add_argument(
        "--max-fpr", type=float, help="Exit with an error if the false-positive rate exceeds this."
    )
    parser.add_argument(
        "--no-llm-extraction", action="store_true",
        help="With an LLM provider, compare only rule-extracted claims.",
    )
    args = parser.parse_args()

    cases = json.loads(args.dataset.read_text(encoding="utf-8"))
    if args.provider == "deterministic":
        report = run_benchmark(cases, deterministic_detector)
    else:
        detector, builder = llm_pipeline(args.provider, extraction=not args.no_llm_extraction)
        report = run_benchmark(cases, detector, builder)
    _print_report(report, args.provider)

    if args.output:
        report = {
            "provider": args.provider,
            "dataset": args.dataset.name,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            **report,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nReport written to {args.output}")

    failures = []
    overall = report["overall"]
    if args.min_f1 is not None and overall["f1"] < args.min_f1:
        failures.append(f"F1 {overall['f1']:.2f} is below the minimum {args.min_f1:.2f}")
    if args.max_fpr is not None and overall["false_positive_rate"] > args.max_fpr:
        failures.append(
            f"false-positive rate {overall['false_positive_rate']:.2f} exceeds {args.max_fpr:.2f}"
        )
    if failures:
        print("\nQuality gate failed: " + "; ".join(failures))
        sys.exit(1)


if __name__ == "__main__":
    main()

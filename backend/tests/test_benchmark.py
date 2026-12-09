import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).parents[2]


def _load_benchmark():
    path = ROOT / "evaluation" / "scripts" / "run_benchmark.py"
    spec = importlib.util.spec_from_file_location("run_benchmark", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dataset_cases_are_well_formed() -> None:
    cases = json.loads((ROOT / "evaluation" / "datasets" / "contradictions.json").read_text("utf-8"))
    ids = [case["id"] for case in cases]

    assert len(ids) == len(set(ids)), "case ids must be unique"
    for case in cases:
        assert isinstance(case["expected_finding"], bool)
        assert len(case["documents"]) >= 2
        assert case["category"]
    assert any(not case["expected_finding"] for case in cases)


def test_metrics_are_computed_from_confusion_counts() -> None:
    benchmark = _load_benchmark()
    cases = [
        {"id": "pos", "category": "a", "documents": ["x", "y"], "expected_finding": True},
        {"id": "neg", "category": "b", "documents": ["x", "y"], "expected_finding": False},
    ]

    report = benchmark.run_benchmark(cases, detector=lambda _claims: True)

    overall = report["overall"]
    assert (overall["tp"], overall["fp"], overall["tn"], overall["fn"]) == (1, 1, 0, 0)
    assert overall["precision"] == 0.5
    assert overall["recall"] == 1.0
    assert overall["false_positive_rate"] == 1.0
    assert set(report["by_category"]) == {"a", "b"}


def test_detector_errors_are_recorded_not_raised() -> None:
    benchmark = _load_benchmark()

    def failing(_claims):
        raise ValueError("LLM unavailable")

    cases = [{"id": "pos", "category": "a", "documents": ["x", "y"], "expected_finding": True}]
    report = benchmark.run_benchmark(cases, failing)

    assert report["errors"] == 1
    assert report["cases"][0]["detected"] is False


def test_long_document_dataset_and_scoring() -> None:
    import importlib.util
    from types import SimpleNamespace

    path = ROOT / "evaluation" / "scripts" / "run_long_eval.py"
    spec = importlib.util.spec_from_file_location("run_long_eval", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    cases = json.loads((ROOT / "evaluation" / "datasets" / "long_documents.json").read_text("utf-8"))
    assert len({case["id"] for case in cases}) == len(cases)
    case = {"id": "x", "conflicts": [["alpha", "beta"]], "acceptable": [["alpha", "gamma"]],
            "unsupported": ["fast"], "supported": ["secure"]}
    finding = lambda a, b: SimpleNamespace(claim_a=SimpleNamespace(text=a), claim_b=SimpleNamespace(text=b),
                                           severity="HIGH", confidence=0.9, detector="d", explanation="e")
    check = lambda text, verdict: SimpleNamespace(claim=SimpleNamespace(text=text), verdict=verdict, confidence=0.8)

    result = module.score_case(
        case,
        [finding("beta here", "alpha there"), finding("alpha", "gamma"), finding("delta", "epsilon")],
        [check("it is fast", "unsupported"), check("it is secure", "unsupported")],
    )

    assert (result["hits"], result["acceptable"], result["false_alarms"]) == (1, 1, 1)
    assert result["conflicts_found"] == 1
    assert (result["unsupported_found"], len(result["unsupported_false_alarms"])) == (1, 1)

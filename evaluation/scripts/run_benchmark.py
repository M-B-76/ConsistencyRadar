"""Run the small deterministic contradiction benchmark."""

import json
from pathlib import Path

from app.services.claims.extractor import extract_claims
from app.services.analysis.comparator import compare_claims
from app.models.entities import Claim


def main() -> None:
    dataset_path = Path(__file__).parents[1] / "datasets" / "contradictions.json"
    cases = json.loads(dataset_path.read_text(encoding="utf-8"))
    correct = 0
    for case in cases:
        claims = [
            Claim(
                id=f"{case['id']}-{index}",
                chunk_id=f"chunk-{index}",
                text=claim.text,
                category=claim.category,
                subject=claim.subject,
                predicate=claim.predicate,
                value=claim.value,
                start_offset=claim.start_offset,
                end_offset=claim.end_offset,
                confidence=claim.confidence,
            )
            for index, text in enumerate(case["documents"])
            for claim in extract_claims(text)
        ]
        detected = bool(compare_claims(claims))
        correct += detected == case["expected_finding"]
        print(f"{case['id']}: detected={detected}, expected={case['expected_finding']}")
    print(f"Accuracy: {correct}/{len(cases)}")


if __name__ == "__main__":
    main()

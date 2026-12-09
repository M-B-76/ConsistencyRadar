"""LLM-assisted claim extraction for statements the rule-based extractor misses.

The deterministic extractor only keeps sentences with a value (numbers, units,
versions). Statements such as "customer data is stored exclusively within the
EU" carry no number but can still be contradicted. The chunk is sent to the
model as numbered sentences and the model answers with sentence numbers, so
every claim is an exact source sentence: nothing the model writes becomes
evidence, and short numeric answers keep extraction fast.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

from app.services.claims.extractor import is_summary, split_sentences
from app.services.llm.provider import LLMProvider

CATEGORIES = {"requirement", "policy", "technical_fact", "configuration"}
MAX_CLAIMS_PER_CHUNK = 12

_SYSTEM_PROMPT = (
    "You select checkable claims from a numbered list of sentences. A claim is a statement "
    "of fact, requirement, policy, or configuration that another document could "
    "contradict: where data is stored, which technology or method is used, who may do "
    "what, how often, how long, limits and conditions. Skip sentences that only give "
    "reasons, opinions, or background, and sentences that only summarise other sentences "
    "of the same text. "
    'Return JSON only: {"claims": [{"sentence": <number>, "category": "requirement|policy|'
    'technical_fact|configuration", "subject": "short noun phrase", "value": "the stated '
    f'value or position in a few words"}}]}}. At most {MAX_CLAIMS_PER_CHUNK} claims.'
)


@dataclass(frozen=True)
class ExtractedStatement:
    text: str
    start_offset: int  # relative to the chunk text
    end_offset: int
    category: str
    subject: str
    value: str


def extract_statements(chunk_text: str, provider: LLMProvider) -> tuple[list[ExtractedStatement], int]:
    """Return (selected sentences as statements, number of invalid selections)."""
    sentences = [s for s in split_sentences(chunk_text) if not is_summary(s[2])]
    if not sentences:
        return [], 0
    numbered = "\n".join(f"[{index}] {text}" for index, (_s, _e, text) in enumerate(sentences, start=1))
    raw = provider.complete(
        [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": numbered},
        ]
    )
    try:
        items = json.loads(raw).get("claims", [])
    except (json.JSONDecodeError, AttributeError) as error:
        raise ValueError("LLM returned invalid claim extraction JSON.") from error
    if not isinstance(items, list):
        raise ValueError("LLM returned invalid claim extraction JSON.")

    statements: list[ExtractedStatement] = []
    rejected = 0
    chosen: set[int] = set()
    for item in items[:MAX_CLAIMS_PER_CHUNK]:
        number = item.get("sentence") if isinstance(item, dict) else None
        if isinstance(number, str) and number.strip().isdigit():
            number = int(number)
        if not isinstance(number, int) or not 1 <= number <= len(sentences) or number in chosen:
            rejected += 1  # no such sentence, or selected twice
            continue
        chosen.add(number)
        start, end, text = sentences[number - 1]
        category = str(item.get("category", "")).strip().lower()
        statements.append(
            ExtractedStatement(
                text=text,
                start_offset=start,
                end_offset=end,
                category=category if category in CATEGORIES else "technical_fact",
                subject=str(item.get("subject") or "")[:500] or "unknown",
                value=str(item.get("value") or "")[:200] or "statement",
            )
        )
    statements.sort(key=lambda statement: statement.start_offset)
    return statements, rejected


def statement_fields(statement: ExtractedStatement) -> dict:
    """Claim fields for an extracted statement (offsets, ids, and embeddings excluded).

    A statement that also carries a value the rules understand (e.g. "kept for
    90 days") gets the normalized structure, so the deterministic checks apply.
    """
    from app.services.claims.extractor import parse_sentence

    parsed = parse_sentence(statement.text)
    structure = parsed.entity_fields() if parsed else {}
    return {
        "text": statement.text,
        "category": statement.category,
        "subject": statement.subject,
        "predicate": "states",
        "value": structure.get("value") or statement.value,
        "confidence": 0.7,
        "unit": structure.get("unit"),
        "normalized_value": structure.get("normalized_value"),
        "value_kind": structure.get("value_kind") or "statement",
        "dimension": structure.get("dimension"),
        "bound": structure.get("bound"),
        "key_terms": structure.get("key_terms"),
    }

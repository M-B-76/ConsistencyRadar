"""LLM-assisted claim extraction for statements the rule-based extractor misses.

The deterministic extractor only keeps sentences with a value (numbers, units,
versions). Statements such as "customer data is stored exclusively within the
EU" carry no number but can still be contradicted. This extractor asks the
model to list checkable statements and keeps only those whose text appears
verbatim in the chunk, so every claim stays anchored to exact evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re

from app.services.llm.provider import LLMProvider

CATEGORIES = {"requirement", "policy", "technical_fact", "configuration"}
MAX_CLAIMS_PER_CHUNK = 12

_SYSTEM_PROMPT = (
    "You extract checkable claims from a document excerpt. A claim is one statement of "
    "fact, requirement, policy, or configuration that another document could contradict: "
    "where data is stored, which technology or method is used, who may do what, how often, "
    "how long, limits and conditions. Copy each claim's text EXACTLY as it appears in the "
    "excerpt (a full sentence or clause, word for word, no paraphrase). Skip opinions, "
    "explanations of reasons, and statements that only describe the document itself. "
    'Return JSON only: {"claims": [{"text": "...", "category": "requirement|policy|'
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
    """Return (statements found verbatim in the chunk, number of model claims rejected)."""
    raw = provider.complete(
        [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": chunk_text},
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
    used: list[tuple[int, int]] = []
    for item in items[:MAX_CLAIMS_PER_CHUNK]:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            rejected += 1
            continue
        span = locate(chunk_text, item["text"])
        if span is None or any(span[0] < end and start < span[1] for start, end in used):
            rejected += 1  # not verbatim evidence, or a duplicate of another statement
            continue
        used.append(span)
        category = str(item.get("category", "")).strip().lower()
        statements.append(
            ExtractedStatement(
                text=chunk_text[span[0] : span[1]],
                start_offset=span[0],
                end_offset=span[1],
                category=category if category in CATEGORIES else "technical_fact",
                subject=str(item.get("subject") or "")[:500] or "unknown",
                value=str(item.get("value") or "")[:200] or "statement",
            )
        )
    return statements, rejected


def locate(text: str, quote: str) -> tuple[int, int] | None:
    """Find ``quote`` in ``text``, tolerating whitespace and trailing punctuation differences."""
    quote = quote.strip().strip("\"'“”")
    if len(quote) < 12:
        return None
    index = text.find(quote)
    if index >= 0:
        return index, index + len(quote)
    words = re.findall(r"\S+", quote.rstrip(".;:,"))
    if not words:
        return None
    pattern = r"\s+".join(re.escape(word) for word in words)
    match = re.search(pattern, text)
    if match is None:
        return None
    end = match.end()
    if end < len(text) and text[end] in ".;":
        end += 1
    return match.start(), end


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

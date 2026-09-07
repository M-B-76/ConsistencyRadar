"""Deterministic first-pass claim extraction.

The extractor intentionally produces reviewable candidates rather than
pretending to solve semantic parsing. Every candidate retains its exact text
and offsets so a later LLM-based extractor can be evaluated against it.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ClaimCandidate:
    text: str
    category: str
    subject: str
    predicate: str
    value: str
    start_offset: int
    end_offset: int
    confidence: float


_SENTENCE_PATTERN = re.compile(r"[^.!?\n]+(?:[.!?]|$)")
_VALUE_PATTERN = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:days?|hours?|minutes?|seconds?|months?|years?|"
    r"°C|°F|characters?|users?|requests?|%)\b|\b\d+(?:\.\d+)?\b",
    re.IGNORECASE,
)


def extract_claims(text: str) -> list[ClaimCandidate]:
    claims: list[ClaimCandidate] = []
    for match in _SENTENCE_PATTERN.finditer(text):
        sentence = match.group().strip()
        if not sentence:
            continue
        leading_space = len(match.group()) - len(match.group().lstrip())
        start = match.start() + leading_space
        end = start + len(sentence)
        lowered = sentence.lower()
        category = _category(lowered)
        value_match = _VALUE_PATTERN.search(sentence)
        if category is None or value_match is None:
            continue
        value = value_match.group().strip()
        subject, predicate = _subject_and_predicate(sentence, value_match.start())
        claims.append(
            ClaimCandidate(
                text=sentence,
                category=category,
                subject=subject,
                predicate=predicate,
                value=value,
                start_offset=start,
                end_offset=end,
                confidence=0.8,
            )
        )
    return claims


def _category(sentence: str) -> str | None:
    if any(word in sentence for word in ("must", "shall", "required", "requirement")):
        return "requirement"
    if any(word in sentence for word in ("policy", "retained", "retention", "prohibited")):
        return "policy"
    if any(word in sentence for word in ("maximum", "minimum", "supports", "limit")):
        return "technical_fact"
    return None


def _subject_and_predicate(sentence: str, value_start: int) -> tuple[str, str]:
    prefix = sentence[:value_start].strip(" :-=")
    words = prefix.split()
    subject = " ".join(words[:-1]) if len(words) > 1 else prefix
    predicate = words[-1] if words else "value"
    return subject or "unknown", predicate or "value"

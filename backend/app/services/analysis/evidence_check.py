"""Unsupported-claim detection.

Capability, performance, and certification claims ("supports 50,000
concurrent users", "99.99% uptime", "SOC 2 certified") should be backed by
evidence elsewhere: a benchmark, a test report, an audit. For each such claim
the most relevant excerpts from *other* documents are retrieved by embedding
similarity and the model judges whether they support it, contradict it, or do
not address it. Excerpts are numbered, so a "supported" verdict has to point
at one of them.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re

import numpy as np

from app.models.entities import Chunk, Claim
from app.services.llm.provider import LLMProvider

VERDICTS = {"supported", "contradicted", "unsupported"}
EXCERPTS_PER_CLAIM = 4
_EXCERPT_CHARACTERS = 600

_CHECKABLE = re.compile(
    r"\b(?:supports?|handles?|capacity|throughput|uptime|availability|latency|response times?|"
    r"concurrent|per second|scal(?:e|es|able|ability)|guarantee[sd]?|certified|certification|"
    r"compliant|accredited|audited|benchmark(?:ed)?|faster|outperforms?|reduces?|improves?|"
    r"zero downtime|never (?:fails|loses))\b",
    re.IGNORECASE,
)

_SYSTEM_PROMPT = (
    "You check whether a claim from one document is backed by evidence from other documents. "
    "You get the claim and numbered excerpts. Answer with one verdict:\n"
    "- supported: an excerpt gives evidence for the claim (a measurement, test, audit, or the "
    "same fact stated as established).\n"
    "- contradicted: an excerpt gives evidence against the claim.\n"
    "- unsupported: no excerpt is about the claim, or they only repeat it as a goal or marketing "
    "statement without evidence.\n"
    'Return JSON only: {"verdict": "supported|contradicted|unsupported", "excerpt": <number or '
    'null>, "confidence": <0 to 1>, "explanation": "one sentence"}.'
)


@dataclass(frozen=True)
class EvidenceVerdict:
    verdict: str
    confidence: float
    explanation: str
    excerpts: list[dict]
    cited: int | None


def is_checkable(claim: Claim) -> bool:
    """Capability, performance, and certification claims need evidence."""
    return bool(_CHECKABLE.search(claim.text))


def nearest_excerpts(claim: Claim, chunks: list[Chunk], limit: int = EXCERPTS_PER_CLAIM) -> list[Chunk]:
    """The chunks of other documents most similar to the claim."""
    document_id = claim.chunk.document_id
    candidates = [
        chunk for chunk in chunks
        if chunk.document_id != document_id and chunk.embedding
        and claim.embedding and len(chunk.embedding) == len(claim.embedding)
    ]
    if not candidates:
        return []
    matrix = np.asarray([chunk.embedding for chunk in candidates], dtype=np.float32)
    vector = np.asarray(claim.embedding, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(vector) or 1.0)
    scores = (matrix @ vector) / np.where(norms > 0, norms, 1.0)
    order = np.argsort(-scores, kind="stable")[:limit]
    return [candidates[index] for index in order]


def check_claim(claim: Claim, excerpts: list[Chunk], provider: LLMProvider) -> EvidenceVerdict:
    described = [
        {
            "number": index,
            "chunk_id": chunk.id,
            "document_id": chunk.document_id,
            "filename": chunk.document.filename,
            "page_number": chunk.page_number,
            "section": chunk.section,
            "start_offset": chunk.start_offset,
            "end_offset": chunk.end_offset,
        }
        for index, chunk in enumerate(excerpts, start=1)
    ]
    body = "\n\n".join(
        f"[{index}] ({chunk.document.filename}) {chunk.content[:_EXCERPT_CHARACTERS]}"
        for index, chunk in enumerate(excerpts, start=1)
    )
    raw = provider.complete(
        [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"Claim: {claim.text}\n\nExcerpts:\n{body}"},
        ]
    )
    try:
        payload = json.loads(raw)
        verdict = str(payload["verdict"]).strip().lower()
        confidence = float(payload["confidence"])
        explanation = str(payload["explanation"]).strip()
        cited = payload.get("excerpt")
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError("LLM returned invalid evidence-check JSON.") from error
    if verdict not in VERDICTS or not 0 <= confidence <= 1 or not explanation:
        raise ValueError("LLM returned invalid evidence-check JSON.")
    if isinstance(cited, str) and cited.strip().isdigit():
        cited = int(cited)
    if not isinstance(cited, int) or not 1 <= cited <= len(excerpts):
        cited = None
    if verdict == "supported" and cited is None:
        # Evidence first: support must point at an excerpt.
        verdict, explanation = "unsupported", f"No excerpt was cited as evidence. {explanation}"
    return EvidenceVerdict(verdict, confidence, explanation, described, cited)

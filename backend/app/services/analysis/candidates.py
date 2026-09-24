"""Semantic candidate-pair retrieval for claim comparison."""

from dataclasses import dataclass

from app.models.entities import Claim
from app.services.embeddings.provider import cosine_similarity


@dataclass(frozen=True)
class ClaimPair:
    first: Claim
    second: Claim
    score: float


def retrieve_candidate_pairs(
    claims: list[Claim],
    threshold: float = 0.35,
    max_pairs: int = 500,
) -> list[ClaimPair]:
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1.")
    if max_pairs < 1:
        raise ValueError("max_pairs must be positive.")

    candidates: list[ClaimPair] = []
    for index, first in enumerate(claims):
        for second in claims[index + 1 :]:
            if first.chunk.document_id == second.chunk.document_id:
                continue
            if not first.embedding or not second.embedding:
                continue
            if len(first.embedding) != len(second.embedding):
                continue
            score = cosine_similarity(first.embedding, second.embedding)
            if score >= threshold:
                candidates.append(ClaimPair(first, second, score))
    return sorted(candidates, key=lambda pair: pair.score, reverse=True)[:max_pairs]

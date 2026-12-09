"""Semantic candidate-pair retrieval for claim comparison."""

from collections import Counter
from dataclasses import dataclass

import numpy as np

from app.models.entities import Claim

# Rows of the similarity matrix computed at once; bounds memory to
# _BLOCK_SIZE x len(claims) floats regardless of project size.
_BLOCK_SIZE = 512


@dataclass(frozen=True)
class ClaimPair:
    first: Claim
    second: Claim
    score: float


def retrieve_candidate_pairs(
    claims: list[Claim],
    threshold: float = 0.35,
    max_pairs: int = 500,
    neighbors: int = 0,
) -> list[ClaimPair]:
    """Return the most similar pairs of distinct claims, best first.

    Pairs within one document are included: contradictions often sit in two
    sections of the same report. Two claims are never paired when they are the
    same text: same document and overlapping offsets (e.g. a sentence found by
    both extractors, or twice in overlapping chunks).

    With ``neighbors`` > 0, each claim is paired only with its ``neighbors``
    most similar claims (a pair is kept when either side ranks the other that
    high), so the number of pairs grows with the number of claims instead of
    its square.

    Claims without an embedding, or whose embedding dimension differs from the
    project's most common one (e.g. after switching embedding model), are skipped.
    """
    if not 0 <= threshold <= 1:
        raise ValueError("threshold must be between 0 and 1.")
    if max_pairs < 1:
        raise ValueError("max_pairs must be positive.")
    if neighbors < 0:
        raise ValueError("neighbors must not be negative.")

    dimension_counts = Counter(len(claim.embedding) for claim in claims if claim.embedding)
    if not dimension_counts:
        return []
    dimension = dimension_counts.most_common(1)[0][0]
    usable = [claim for claim in claims if claim.embedding and len(claim.embedding) == dimension]
    if len(usable) < 2:
        return []

    vectors = np.asarray([claim.embedding for claim in usable], dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors = np.divide(vectors, norms, out=np.zeros_like(vectors), where=norms > 0)
    documents = np.asarray([claim.chunk.document_id for claim in usable])
    starts = np.asarray([claim.start_offset for claim in usable])
    ends = np.asarray([claim.end_offset for claim in usable])

    rows: list[np.ndarray] = []
    cols: list[np.ndarray] = []
    scores: list[np.ndarray] = []
    for start in range(0, len(usable), _BLOCK_SIZE):
        block = vectors[start : start + _BLOCK_SIZE] @ vectors.T
        row_index = np.arange(start, start + block.shape[0])[:, None]
        col_index = np.arange(len(usable))[None, :]
        valid = (
            (col_index != row_index)
            & ~(  # the same text: same document and overlapping offsets
                (documents[start : start + block.shape[0], None] == documents[None, :])
                & (starts[start : start + block.shape[0], None] < ends[None, :])
                & (starts[None, :] < ends[start : start + block.shape[0], None])
            )
            & (block >= threshold)
        )
        if neighbors:
            ranked = np.where(valid, block, -np.inf)
            k = min(neighbors, ranked.shape[1])
            top = np.argpartition(-ranked, k - 1, axis=1)[:, :k]
            mask = np.zeros_like(valid)
            np.put_along_axis(mask, top, True, axis=1)
            mask &= valid
        else:
            mask = valid & (col_index > row_index)  # each unordered pair once
        block_rows, block_cols = np.nonzero(mask)
        rows.append(block_rows + start)
        cols.append(block_cols)
        scores.append(block[block_rows, block_cols])

    all_scores = np.concatenate(scores)
    if all_scores.size == 0:
        return []
    all_rows, all_cols = np.concatenate(rows), np.concatenate(cols)
    # Neighbour lists are directional: store each unordered pair once.
    low, high = np.minimum(all_rows, all_cols), np.maximum(all_rows, all_cols)
    _, first = np.unique(low * len(usable) + high, return_index=True)
    all_rows, all_cols, all_scores = low[first], high[first], all_scores[first]
    if all_scores.size > max_pairs:
        keep = np.argpartition(-all_scores, max_pairs - 1)[:max_pairs]
        all_rows, all_cols, all_scores = all_rows[keep], all_cols[keep], all_scores[keep]
    order = np.argsort(-all_scores, kind="stable")
    return [
        ClaimPair(usable[all_rows[i]], usable[all_cols[i]], float(all_scores[i]))
        for i in order
    ]

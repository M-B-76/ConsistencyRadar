from types import SimpleNamespace

from app.services.analysis.candidates import retrieve_candidate_pairs


def claim(claim_id: str, document_id: str, embedding, start: int = 0, end: int = 10):
    return SimpleNamespace(
        id=claim_id, embedding=embedding, chunk=SimpleNamespace(document_id=document_id),
        start_offset=start, end_offset=end,
    )


def test_distinct_claims_above_threshold_are_paired_even_within_a_document() -> None:
    claims = [
        claim("a", "doc1", [1.0, 0.0], 0, 40),
        claim("b", "doc1", [1.0, 0.0], 10, 30),  # overlaps a: the same sentence, never paired
        claim("c", "doc1", [0.9, 0.1], 100, 140),  # same document, another sentence
        claim("d", "doc2", [0.0, 1.0]),  # orthogonal to a and b
    ]

    pairs = retrieve_candidate_pairs(claims, threshold=0.5)

    assert {(pair.first.id, pair.second.id) for pair in pairs} == {("a", "c"), ("b", "c")}
    assert all(pair.score >= 0.5 for pair in pairs)


def test_pairs_are_sorted_and_limited() -> None:
    claims = [claim(str(i), f"doc{i}", [1.0, i / 10]) for i in range(6)]

    pairs = retrieve_candidate_pairs(claims, threshold=0.0, max_pairs=3)

    assert len(pairs) == 3
    assert [pair.score for pair in pairs] == sorted((pair.score for pair in pairs), reverse=True)
    all_pairs = retrieve_candidate_pairs(claims, threshold=0.0, max_pairs=100)
    assert pairs[0].score == all_pairs[0].score


def test_missing_or_mismatched_embeddings_are_skipped() -> None:
    claims = [
        claim("a", "doc1", [1.0, 0.0]),
        claim("b", "doc2", [1.0, 0.0]),
        claim("c", "doc3", None),
        claim("d", "doc4", [1.0, 0.0, 0.0]),
    ]

    pairs = retrieve_candidate_pairs(claims, threshold=0.5)

    assert [(pair.first.id, pair.second.id) for pair in pairs] == [("a", "b")]


def test_blocks_cover_every_pair(monkeypatch) -> None:
    from app.services.analysis import candidates

    monkeypatch.setattr(candidates, "_BLOCK_SIZE", 2)
    claims = [claim(str(i), f"doc{i}", [1.0, 0.0]) for i in range(5)]

    pairs = retrieve_candidate_pairs(claims, threshold=0.9, max_pairs=100)

    assert len(pairs) == 10  # 5 choose 2


def test_neighbor_limit_keeps_each_claims_closest_matches() -> None:
    # Claim 0 is closest to 1, then 2, then 3; claims 1-3 are mutually distant.
    claims = [
        claim("0", "d0", [1.0, 0.0, 0.0, 0.0]),
        claim("1", "d1", [0.99, 0.14, 0.0, 0.0]),
        claim("2", "d2", [0.9, 0.0, 0.43, 0.0]),
        claim("3", "d3", [0.8, 0.0, 0.0, 0.6]),
    ]

    unlimited = retrieve_candidate_pairs(claims, threshold=0.0)
    limited = retrieve_candidate_pairs(claims, threshold=0.0, neighbors=1)

    assert len(unlimited) == 6
    pairs = {(p.first.id, p.second.id) for p in limited}
    # Every claim keeps its single best match; claim 0 is the best match of all others.
    assert pairs == {("0", "1"), ("0", "2"), ("0", "3")}
    assert len({frozenset(p) for p in pairs}) == len(pairs)  # no duplicates

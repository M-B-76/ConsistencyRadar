import pytest

from app.services.embeddings.provider import (
    LocalHashEmbeddingProvider,
    cosine_similarity,
)


def test_local_embeddings_are_normalized_and_stable() -> None:
    provider = LocalHashEmbeddingProvider()

    first = provider.embed("retention period")
    second = provider.embed("retention period")

    assert first == second
    assert len(first) == provider.dimensions
    assert cosine_similarity(first, first) == pytest.approx(1.0)


def test_cosine_similarity_rejects_different_dimensions() -> None:
    with pytest.raises(ValueError):
        cosine_similarity([1.0], [1.0, 0.0])

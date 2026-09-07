"""Embedding provider boundary and a dependency-free local implementation."""

import math
import re
from collections.abc import Sequence
from hashlib import sha256


class EmbeddingProvider:
    """Interface implemented by local and hosted embedding providers."""

    model_name = "local-hash-v1"
    dimensions = 256

    def embed(self, text: str) -> list[float]:
        raise NotImplementedError


class LocalHashEmbeddingProvider(EmbeddingProvider):
    """Create stable normalized vectors without requiring a model download.

    This provider is suitable for development and deterministic tests. It can
    later be replaced by an E5/BGE provider without changing persistence or
    retrieval code.
    """

    _token_pattern = re.compile(r"[a-z0-9]+", re.IGNORECASE)

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = self._token_pattern.findall(text.lower())
        for token in tokens:
            digest = sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            vector[index] += 1.0
        norm = math.sqrt(sum(value * value for value in vector))
        return [value / norm for value in vector] if norm else vector


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        raise ValueError("Embedding dimensions must match.")
    return sum(a * b for a, b in zip(left, right, strict=True))

"""Embedding provider boundary and a dependency-free local implementation."""

import math
import os
import re
from collections.abc import Sequence
from hashlib import sha256

import httpx

from app.core.http_errors import describe_http_error, ollama_headers, timeout_from_environment


class EmbeddingProvider:
    """Interface implemented by local and hosted embedding providers."""

    model_name = "local-hash-v1"
    dimensions = 256

    def embed(self, text: str) -> list[float]:
        raise NotImplementedError

    def embed_many(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed several texts; providers with a batch API override this."""
        return [self.embed(text) for text in texts]


class OllamaEmbeddingProvider(EmbeddingProvider):
    """Generate embeddings through an Ollama server on the local network."""

    model_name = "nomic-embed-text"
    dimensions = 768

    def __init__(
        self,
        base_url: str | None = None,
        model_name: str | None = None,
        client: httpx.Client | None = None,
        batch_size: int | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        ).rstrip("/")
        self.model_name = model_name or os.getenv(
            "OLLAMA_EMBEDDING_MODEL", "nomic-embed-text"
        )
        self.batch_size = batch_size or int(os.getenv("OLLAMA_EMBEDDING_BATCH_SIZE", "32"))
        if self.batch_size < 1:
            raise ValueError("OLLAMA_EMBEDDING_BATCH_SIZE must be positive.")
        self._client = client or httpx.Client(
            timeout=timeout_from_environment("OLLAMA_EMBEDDING_TIMEOUT", 180.0), headers=ollama_headers()
        )
        # Ollama < 0.3 has no batch endpoint; fall back to one request per text.
        self._batch_supported = True

    def embed(self, text: str) -> list[float]:
        if not text.strip():
            raise ValueError("Cannot embed empty text.")
        payload = self._post("/api/embeddings", {"model": self.model_name, "prompt": text})
        return self._vector(payload.get("embedding"))

    def embed_many(self, texts: Sequence[str]) -> list[list[float]]:
        if any(not text.strip() for text in texts):
            raise ValueError("Cannot embed empty text.")
        if not self._batch_supported:
            return [self.embed(text) for text in texts]
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = list(texts[start : start + self.batch_size])
            try:
                payload = self._post("/api/embed", {"model": self.model_name, "input": batch})
            except _EndpointMissing:
                self._batch_supported = False
                return vectors + [self.embed(text) for text in texts[start:]]
            embeddings = payload.get("embeddings")
            if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                raise RuntimeError("Ollama returned an invalid batch of embeddings.")
            vectors.extend(self._vector(embedding) for embedding in embeddings)
        return vectors

    def _post(self, path: str, body: dict) -> dict:
        try:
            response = self._client.post(f"{self.base_url}{path}", json=body)
            if response.status_code == 404 and path == "/api/embed" and _is_missing_route(response):
                raise _EndpointMissing()
            response.raise_for_status()
            payload = response.json()
        except _EndpointMissing:
            raise
        except (httpx.HTTPError, ValueError) as error:
            raise RuntimeError(
                describe_http_error(
                    error, "Ollama embeddings", self.base_url, self.model_name,
                    "OLLAMA_EMBEDDING_TIMEOUT",
                )
            ) from error
        if not isinstance(payload, dict):
            raise RuntimeError("Ollama returned an invalid embedding response.")
        return payload

    @staticmethod
    def _vector(embedding) -> list[float]:
        if not isinstance(embedding, list) or not embedding:
            raise RuntimeError("Ollama returned an invalid embedding.")
        return [float(value) for value in embedding]


class _EndpointMissing(Exception):
    """The Ollama server does not provide the batch embedding endpoint."""


def _is_missing_route(response: httpx.Response) -> bool:
    # A missing model also returns 404, but with a JSON error mentioning the model.
    try:
        message = str(response.json().get("error", ""))
    except (ValueError, AttributeError):
        return True
    return "model" not in message.lower()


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


def embedding_provider_from_environment() -> EmbeddingProvider:
    """Select the configured provider; hash embeddings remain the local default."""
    provider_name = os.getenv("EMBEDDING_PROVIDER", "hash").lower()
    if provider_name == "ollama":
        return OllamaEmbeddingProvider()
    if provider_name == "hash":
        return LocalHashEmbeddingProvider()
    raise ValueError("EMBEDDING_PROVIDER must be 'hash' or 'ollama'.")

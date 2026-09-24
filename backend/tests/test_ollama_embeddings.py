import httpx
import pytest
import json

from app.services.embeddings.provider import OllamaEmbeddingProvider


def test_ollama_embedding_provider_calls_configured_server() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://ollama-host:11434/api/embeddings")
        assert json.loads(request.content) == {
            "model": "nomic-embed-text",
            "prompt": "retention",
        }
        return httpx.Response(200, json={"embedding": [0.1, 0.2, 0.3]})

    provider = OllamaEmbeddingProvider(
        base_url="http://ollama-host:11434",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert provider.embed("retention") == [0.1, 0.2, 0.3]


def test_ollama_embedding_provider_rejects_empty_text() -> None:
    provider = OllamaEmbeddingProvider(
        client=httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
    )

    with pytest.raises(ValueError, match="empty"):
        provider.embed(" ")

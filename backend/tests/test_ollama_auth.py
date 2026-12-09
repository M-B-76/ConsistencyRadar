from app.core.http_errors import ollama_headers
from app.services.embeddings.provider import OllamaEmbeddingProvider
from app.services.llm.provider import OllamaChatProvider


def test_no_authorization_header_by_default(monkeypatch) -> None:
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)

    assert ollama_headers() == {}
    assert "authorization" not in OllamaChatProvider()._client.headers


def test_api_key_is_sent_to_the_proxy(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_API_KEY", "proxy-key")

    assert OllamaChatProvider()._client.headers["authorization"] == "Bearer proxy-key"
    assert OllamaEmbeddingProvider()._client.headers["authorization"] == "Bearer proxy-key"

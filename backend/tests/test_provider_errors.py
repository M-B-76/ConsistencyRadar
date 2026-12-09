import httpx
import pytest

from app.services.embeddings.provider import OllamaEmbeddingProvider
from app.services.llm.health import check_ollama
from app.services.llm.provider import OllamaChatProvider


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _chat(handler) -> OllamaChatProvider:
    return OllamaChatProvider(base_url="http://gpu-box:11434", model_name="qwen2.5:7b", client=_client(handler))


def test_chat_timeout_names_the_setting() -> None:
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(RuntimeError, match="timed out.*OLLAMA_CHAT_TIMEOUT"):
        _chat(handler).complete([{"role": "user", "content": "x"}])


def test_chat_connection_error_mentions_host_and_firewall() -> None:
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(RuntimeError, match="Cannot connect to Ollama chat at http://gpu-box:11434.*firewall"):
        _chat(handler).complete([{"role": "user", "content": "x"}])


def test_chat_missing_model_suggests_pull() -> None:
    def handler(request):
        return httpx.Response(404, json={"error": 'model "qwen2.5:7b" not found, try pulling it first'})

    with pytest.raises(RuntimeError, match="ollama pull qwen2.5:7b"):
        _chat(handler).complete([{"role": "user", "content": "x"}])


def test_chat_timeout_is_configurable(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_CHAT_TIMEOUT", "7")
    assert OllamaChatProvider()._client.timeout.read == 7

    monkeypatch.setenv("OLLAMA_CHAT_TIMEOUT", "soon")
    with pytest.raises(ValueError, match="OLLAMA_CHAT_TIMEOUT"):
        OllamaChatProvider()


def test_embeddings_are_sent_in_batches() -> None:
    batches = []

    def handler(request):
        import json

        body = json.loads(request.content)
        assert request.url.path == "/api/embed"
        batches.append(body["input"])
        return httpx.Response(200, json={"embeddings": [[float(len(text))] for text in body["input"]]})

    provider = OllamaEmbeddingProvider(base_url="http://gpu-box:11434", client=_client(handler), batch_size=2)

    vectors = provider.embed_many(["a", "bb", "ccc"])

    assert batches == [["a", "bb"], ["ccc"]]
    assert vectors == [[1.0], [2.0], [3.0]]


def test_embeddings_fall_back_when_batch_endpoint_is_missing() -> None:
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/api/embed":
            return httpx.Response(404, text="404 page not found")
        return httpx.Response(200, json={"embedding": [0.5]})

    provider = OllamaEmbeddingProvider(base_url="http://gpu-box:11434", client=_client(handler))

    assert provider.embed_many(["a", "b"]) == [[0.5], [0.5]]
    assert paths == ["/api/embed", "/api/embeddings", "/api/embeddings"]


def test_missing_embedding_model_is_not_mistaken_for_old_server() -> None:
    def handler(request):
        return httpx.Response(404, json={"error": 'model "nomic-embed-text" not found'})

    provider = OllamaEmbeddingProvider(base_url="http://gpu-box:11434", client=_client(handler))

    with pytest.raises(RuntimeError, match="ollama pull nomic-embed-text"):
        provider.embed_many(["a"])


def test_health_check_reports_missing_models(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://gpu-box:11434")

    def handler(request):
        return httpx.Response(200, json={"models": [{"name": "nomic-embed-text:latest"}]})

    report = check_ollama(_client(handler))

    assert report["reachable"] is True
    assert report["embedding_model_installed"] is True
    assert report["chat_model_installed"] is False
    assert "ollama pull qwen2.5:7b" in report["error"]


def test_health_check_reports_unreachable_host(monkeypatch) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://gpu-box:11434")

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    report = check_ollama(_client(handler))

    assert report["reachable"] is False
    assert "Cannot connect" in report["error"]


def test_chat_retries_once_after_a_timeout() -> None:
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow first answer", request=request)
        return httpx.Response(200, json={"message": {"content": '{"ok": true}'}})

    assert _chat(handler).complete([{"role": "user", "content": "x"}]) == '{"ok": true}'
    assert len(calls) == 2

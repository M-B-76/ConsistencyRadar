import httpx

from app.services.llm.provider import OllamaChatProvider


def test_ollama_chat_provider_returns_message_content() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://ollama-host:11434/api/chat")
        assert request.read()
        return httpx.Response(200, json={"message": {"content": '{"relationship":"unrelated"}'}})

    provider = OllamaChatProvider(
        base_url="http://ollama-host:11434",
        model_name="qwen2.5:7b",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert provider.complete([{"role": "user", "content": "Compare."}]) == (
        '{"relationship":"unrelated"}'
    )

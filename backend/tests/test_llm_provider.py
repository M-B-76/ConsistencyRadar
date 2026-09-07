import httpx
import pytest

from app.services.llm.provider import AzureOpenAIProvider


def test_azure_provider_requires_configuration() -> None:
    provider = AzureOpenAIProvider()

    with pytest.raises(RuntimeError, match="AZURE_OPENAI_ENDPOINT"):
        provider.complete([])


def test_azure_provider_parses_chat_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["api-key"] == "test-key"
        assert "/openai/deployments/test-model/chat/completions" in str(request.url)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "semantic result"}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = AzureOpenAIProvider(
        endpoint="https://example.openai.azure.com/",
        api_key="test-key",
        deployment="test-model",
        client=client,
    )

    assert provider.complete([{"role": "user", "content": "Compare these claims."}]) == (
        "semantic result"
    )

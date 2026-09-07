"""Provider-neutral LLM interface with an Azure OpenAI implementation."""

import os
from collections.abc import Mapping
from typing import Any, Protocol

import httpx


class LLMProvider(Protocol):
    """Interface for semantic reasoning over retrieved evidence."""

    model_name: str

    def complete(self, messages: list[dict[str, str]]) -> str:
        """Return the model's response for a chat prompt."""


class AzureOpenAIProvider:
    """Call an Azure OpenAI chat deployment through its REST API.

    Credentials are read at runtime and never exposed to the frontend. The
    provider is opt-in; local deterministic analysis remains the default.
    """

    def __init__(
        self,
        endpoint: str | None = None,
        api_key: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.endpoint = (endpoint or os.getenv("AZURE_OPENAI_ENDPOINT", "")).rstrip("/")
        self.api_key = api_key or os.getenv("AZURE_OPENAI_API_KEY", "")
        self.deployment = deployment or os.getenv("AZURE_OPENAI_DEPLOYMENT", "")
        self.api_version = api_version or os.getenv(
            "AZURE_OPENAI_API_VERSION", "2024-10-21"
        )
        self.model_name = self.deployment
        self._client = client or httpx.Client(timeout=60.0)

    def complete(self, messages: list[dict[str, str]]) -> str:
        if not self.endpoint or not self.api_key or not self.deployment:
            raise RuntimeError(
                "Azure OpenAI is not configured. Set AZURE_OPENAI_ENDPOINT, "
                "AZURE_OPENAI_API_KEY, and AZURE_OPENAI_DEPLOYMENT."
            )

        url = (
            f"{self.endpoint}/openai/deployments/{self.deployment}/chat/completions"
            f"?api-version={self.api_version}"
        )
        response = self._client.post(
            url,
            headers={"api-key": self.api_key, "Content-Type": "application/json"},
            json={"messages": messages, "temperature": 0},
        )
        response.raise_for_status()
        payload: Mapping[str, Any] = response.json()
        try:
            return str(payload["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as error:
            raise RuntimeError("Azure OpenAI returned an invalid chat response.") from error

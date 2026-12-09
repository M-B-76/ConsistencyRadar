"""Provider-neutral LLM interface with an Azure OpenAI implementation."""

import os
from collections.abc import Mapping
from typing import Any, Protocol

import httpx

from app.core.http_errors import describe_http_error, ollama_headers, timeout_from_environment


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
        self._client = client or httpx.Client(
            timeout=timeout_from_environment("AZURE_OPENAI_TIMEOUT", 60.0)
        )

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
        try:
            response = self._client.post(
                url,
                headers={"api-key": self.api_key, "Content-Type": "application/json"},
                json={"messages": messages, "temperature": 0},
            )
            response.raise_for_status()
            payload: Mapping[str, Any] = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise RuntimeError(
                describe_http_error(
                    error, "Azure OpenAI", self.endpoint, self.deployment, "AZURE_OPENAI_TIMEOUT"
                )
            ) from error
        try:
            return str(payload["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as error:
            raise RuntimeError("Azure OpenAI returned an invalid chat response.") from error


class OllamaChatProvider:
    """Call an Ollama chat model hosted on the configured LAN machine."""

    def __init__(
        self,
        base_url: str | None = None,
        model_name: str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        ).rstrip("/")
        self.model_name = model_name or os.getenv("OLLAMA_CHAT_MODEL", "qwen2.5:7b")
        # A small context window keeps the KV cache small, so more of the model
        # fits in GPU memory: on a 7B model split across GPU and CPU this took
        # generation from 0.3 to ~10 tokens/s. Claim comparisons need < 1k tokens.
        self.num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "2048"))
        if self.num_ctx < 512:
            raise ValueError("OLLAMA_NUM_CTX must be at least 512.")
        self.keep_alive = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
        self._client = client or httpx.Client(
            timeout=timeout_from_environment("OLLAMA_CHAT_TIMEOUT", 300.0), headers=ollama_headers()
        )

    def complete(self, messages: list[dict[str, str]]) -> str:
        body = {
            "model": self.model_name,
            "messages": messages,
            "stream": False,
            # Constrain output to valid JSON and make answers repeatable.
            "format": "json",
            "options": {"temperature": 0, "num_ctx": self.num_ctx},
            # Keep the model loaded between comparisons of a run.
            "keep_alive": self.keep_alive,
        }
        try:
            try:
                response = self._client.post(f"{self.base_url}/api/chat", json=body)
            except httpx.TimeoutException:
                # Right after a model load the first answer can be very slow on a
                # partly offloaded model; the next request is fast again.
                response = self._client.post(f"{self.base_url}/api/chat", json=body)
            response.raise_for_status()
            content = response.json()["message"]["content"]
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise RuntimeError(
                describe_http_error(
                    error, "Ollama chat", self.base_url, self.model_name, "OLLAMA_CHAT_TIMEOUT"
                )
            ) from error
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Ollama returned an empty chat response.")
        return content

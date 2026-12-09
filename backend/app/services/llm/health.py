"""Check that the configured Ollama host is reachable and has the models installed."""

import os

import httpx

from app.core.http_errors import describe_http_error, ollama_headers


def check_ollama(client: httpx.Client | None = None) -> dict:
    base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    chat_model = os.getenv("OLLAMA_CHAT_MODEL", "qwen2.5:7b")
    embedding_model = os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text")
    report = {
        "base_url": base_url,
        "reachable": False,
        "chat_model": chat_model,
        "chat_model_installed": False,
        "embedding_model": embedding_model,
        "embedding_model_installed": False,
        "embedding_provider": os.getenv("EMBEDDING_PROVIDER", "hash").lower(),
        "error": None,
    }
    client = client or httpx.Client(timeout=5.0, headers=ollama_headers())
    try:
        response = client.get(f"{base_url}/api/tags")
        response.raise_for_status()
        installed = {model.get("name", "") for model in response.json().get("models", [])}
    except (httpx.HTTPError, ValueError, AttributeError) as error:
        report["error"] = describe_http_error(error, "Ollama", base_url)
        return report

    report["reachable"] = True
    report["chat_model_installed"] = _installed(chat_model, installed)
    report["embedding_model_installed"] = _installed(embedding_model, installed)
    missing = [
        name
        for name, ok in ((chat_model, report["chat_model_installed"]),
                         (embedding_model, report["embedding_model_installed"]))
        if not ok
    ]
    if missing:
        report["error"] = "Missing models: " + ", ".join(f"run `ollama pull {name}`" for name in missing)
    return report


def _installed(model: str, installed: set[str]) -> bool:
    # Ollama lists "nomic-embed-text:latest" for a model pulled as "nomic-embed-text".
    return model in installed or f"{model}:latest" in installed

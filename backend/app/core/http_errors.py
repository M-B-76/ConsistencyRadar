"""Turn HTTP client failures into messages a user can act on."""

import os

import httpx


def timeout_from_environment(name: str, default: float) -> float:
    """Read a positive timeout in seconds from the environment."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a number of seconds.") from error
    if value <= 0:
        raise ValueError(f"{name} must be positive.")
    return value


def describe_http_error(
    error: Exception,
    service: str,
    base_url: str,
    model: str | None = None,
    timeout_variable: str | None = None,
) -> str:
    """Explain why a request to ``service`` failed, without exposing payloads."""
    model_text = f" model '{model}'" if model else ""
    if isinstance(error, httpx.TimeoutException):
        hint = f" Increase {timeout_variable} if the model is slow." if timeout_variable else ""
        return f"{service} at {base_url} timed out for{model_text}.{hint}"
    if isinstance(error, httpx.ConnectError):
        return (
            f"Cannot connect to {service} at {base_url}. Check that the service is "
            f"running, the address is correct, and the firewall allows the connection."
        )
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        detail = _response_detail(error.response)
        if code == 404 and model:
            return (
                f"{service} at {base_url} returned 404 for{model_text}. The model may not "
                f"be installed; run `ollama pull {model}` on that host.{detail}"
            )
        return f"{service} at {base_url} returned HTTP {code} for{model_text}.{detail}"
    if isinstance(error, httpx.HTTPError):
        return f"{service} request to {base_url} failed: {error.__class__.__name__}."
    return f"{service} at {base_url} returned an invalid response for{model_text}."


def _response_detail(response: httpx.Response) -> str:
    try:
        message = response.json().get("error")
    except (ValueError, AttributeError):
        return ""
    return f" Server said: {str(message)[:200]}" if message else ""


def ollama_headers() -> dict[str, str]:
    """Authorization for an Ollama host behind an authenticating reverse proxy.

    Ollama itself has no authentication. Set ``OLLAMA_API_KEY`` when a proxy
    (nginx, Caddy) in front of it requires ``Authorization: Bearer <key>``.
    """
    key = os.getenv("OLLAMA_API_KEY", "").strip()
    return {"Authorization": f"Bearer {key}"} if key else {}

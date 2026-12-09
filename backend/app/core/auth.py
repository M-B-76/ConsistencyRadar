"""Optional shared-token protection for the API.

When ``API_TOKEN`` is set, every ``/api/*`` request (and ``/health/ollama``)
must carry either ``Authorization: Bearer <token>`` or the session cookie
issued by ``POST /api/session``. The cookie holds an HMAC of the token, not
the token itself, and is HttpOnly so links (downloads, reports) keep working
without exposing the token to page scripts. Without ``API_TOKEN`` the API is
open, which is the default for a single-user local setup.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os

SESSION_COOKIE = "radar_session"
_OPEN_PATHS = {"/api/session"}
_PROTECTED_EXACT = {"/health/ollama", "/metrics"}


def configured_token() -> str | None:
    """The shared API token, when the shared-token mode is active."""
    if auth_mode() != "token":
        return None
    token = os.getenv("API_TOKEN", "").strip()
    return token or None


def auth_mode() -> str:
    """``none``, ``token`` (shared API_TOKEN), or ``users`` (accounts and project roles).

    Defaults to ``token`` when API_TOKEN is set, otherwise ``none``.
    """
    mode = os.getenv("AUTH_MODE", "").strip().lower()
    if not mode:
        return "token" if os.getenv("API_TOKEN", "").strip() else "none"
    if mode not in {"none", "token", "users"}:
        raise ValueError("AUTH_MODE must be none, token, or users.")
    return mode


def session_value(token: str) -> str:
    return hmac.new(token.encode(), b"consistency-radar-session", hashlib.sha256).hexdigest()


def token_matches(candidate: str | None, token: str) -> bool:
    return bool(candidate) and hmac.compare_digest(candidate.encode(), token.encode())


def is_protected(path: str) -> bool:
    if path in _OPEN_PATHS:
        return False
    return path.startswith("/api/") or path in _PROTECTED_EXACT


class TokenAuthMiddleware:
    """Pure ASGI middleware, so it also covers streamed and static responses."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        token = configured_token()
        if (
            token is None
            or scope["type"] != "http"
            or scope["method"] == "OPTIONS"  # CORS preflight carries no credentials
            or not is_protected(scope["path"])
            or self._authorized(scope, token)
        ):
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": "Authentication required.", "auth": "token"}).encode()
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"www-authenticate", b'Bearer realm="consistency-radar"'),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _authorized(scope, token: str) -> bool:
        headers = {name.decode("latin-1").lower(): value.decode("latin-1") for name, value in scope["headers"]}
        authorization = headers.get("authorization", "")
        if authorization.lower().startswith("bearer ") and token_matches(authorization[7:].strip(), token):
            return True
        for part in headers.get("cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == SESSION_COOKIE and token_matches(value, session_value(token)):
                return True
        return False

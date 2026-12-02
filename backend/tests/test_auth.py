import pytest
from fastapi.testclient import TestClient

from app.main import app

TEST_TOKEN = "test-token-for-unit-tests"


@pytest.fixture
def protected(monkeypatch):
    monkeypatch.setenv("API_TOKEN", TEST_TOKEN)
    return TestClient(app)


def test_api_is_open_without_a_configured_token() -> None:
    client = TestClient(app)

    assert client.get("/api/projects").status_code == 200
    assert client.get("/api/session").json() == {"auth_required": False, "authenticated": True}


def test_protected_api_rejects_missing_or_wrong_tokens(protected) -> None:
    assert protected.get("/api/projects").status_code == 401
    assert protected.get("/api/projects", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert protected.get("/health/ollama").status_code == 401
    response = protected.get("/api/projects")
    assert response.headers["www-authenticate"].startswith("Bearer")


def test_public_endpoints_stay_open(protected) -> None:
    assert protected.get("/health").status_code == 200
    assert protected.get("/").status_code == 200
    assert protected.get("/app/").status_code == 200
    assert protected.get("/api/session").json() == {"auth_required": True, "authenticated": False}


def test_bearer_token_grants_access(protected) -> None:
    response = protected.get("/api/projects", headers={"Authorization": f"Bearer {TEST_TOKEN}"})

    assert response.status_code == 200


def test_session_cookie_grants_access_and_can_be_ended(protected) -> None:
    assert protected.post("/api/session", json={"token": "wrong"}).status_code == 401

    login = protected.post("/api/session", json={"token": TEST_TOKEN})
    assert login.status_code == 200
    cookie = login.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert TEST_TOKEN not in cookie, "the cookie must not contain the token itself"

    assert protected.get("/api/projects").status_code == 200
    assert protected.get("/api/session").json()["authenticated"] is True

    protected.delete("/api/session")
    assert protected.get("/api/projects").status_code == 401


def test_cors_preflight_and_401_carry_cors_headers(protected) -> None:
    origin = {"Origin": "http://127.0.0.1:5500"}

    preflight = protected.options(
        "/api/projects", headers={**origin, "Access-Control-Request-Method": "GET"}
    )
    denied = protected.get("/api/projects", headers=origin)

    assert preflight.status_code == 200
    assert denied.status_code == 401
    assert denied.headers["access-control-allow-origin"] == "http://127.0.0.1:5500"

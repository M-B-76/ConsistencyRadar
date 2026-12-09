"""Consistency Radar API application."""

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.api.routes import ingestion_service, router
from app.services.ingestion.service import run_execution
from app.api.accounts import current_user, router as accounts_router
from app.core.auth import auth_mode
from app.core.metrics import render as render_metrics
from app.core.logging import RequestLogMiddleware, configure_logging
from app.core.auth import (
    SESSION_COOKIE,
    TokenAuthMiddleware,
    configured_token,
    session_value,
    token_matches,
)
from app.services.llm.health import check_ollama

DEFAULT_FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
DEFAULT_CORS_ORIGINS = "http://127.0.0.1:5500,http://localhost:5500"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Background analysis runs do not survive a restart; release their locks.
    if run_execution() == "inline":
        ingestion_service.recover_interrupted_runs()
    yield


configure_logging()

app = FastAPI(
    title="Consistency Radar",
    description="Evidence-based consistency and knowledge-drift detection.",
    version="0.1.0",
    lifespan=lifespan,
)
# Middleware added later runs first: CORS wraps authentication so that 401
# responses still carry CORS headers and preflight requests pass through.
app.add_middleware(TokenAuthMiddleware)
app.add_middleware(RequestLogMiddleware)
app.add_middleware(
    CORSMiddleware,
    # The dashboard served at /app is same-origin; these cover a separately
    # served frontend (e.g. `python -m http.server 5500 --directory frontend`).
    allow_origins=[
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", DEFAULT_CORS_ORIGINS).split(",")
        if origin.strip()
    ],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,  # session cookie for a separately served dashboard
)
app.include_router(accounts_router)
app.include_router(router)

# Serve the dashboard from the API so a single process is enough to run it.
_frontend = Path(os.getenv("FRONTEND_PATH", str(DEFAULT_FRONTEND)))
if (_frontend / "index.html").is_file():
    app.mount("/app", StaticFiles(directory=_frontend, html=True), name="dashboard")


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    """Point users to the dashboard, health check, and interactive documentation."""
    links = {
        "service": "Consistency Radar API",
        "health": "/health",
        "docs": "/docs",
    }
    if (_frontend / "index.html").is_file():
        links["dashboard"] = "/app/"
    return links


@app.get("/app", include_in_schema=False)
def dashboard_redirect() -> RedirectResponse:
    return RedirectResponse("/app/")


class SessionCreate(BaseModel):
    token: str


@app.get("/api/session", tags=["system"])
def session_status(request: Request) -> dict[str, bool]:
    """Whether a token is required and whether this browser session holds a valid one."""
    token = configured_token()
    if token is None:
        return {"auth_required": False, "authenticated": True}
    cookie = request.cookies.get(SESSION_COOKIE)
    return {"auth_required": True, "authenticated": token_matches(cookie, session_value(token))}


@app.post("/api/session", tags=["system"])
def create_session(payload: SessionCreate) -> JSONResponse:
    """Exchange the API token for an HttpOnly session cookie (used by the dashboard)."""
    token = configured_token()
    if token is None:
        return JSONResponse({"auth_required": False, "authenticated": True})
    if not token_matches(payload.token.strip(), token):
        return JSONResponse({"detail": "The token is not valid."}, status_code=401)
    response = JSONResponse({"auth_required": True, "authenticated": True})
    response.set_cookie(
        SESSION_COOKIE,
        session_value(token),
        httponly=True,
        samesite="strict",
        secure=os.getenv("SESSION_COOKIE_SECURE", "").lower() in {"1", "true", "yes"},
        max_age=60 * 60 * 12,
    )
    return response


@app.delete("/api/session", tags=["system"])
def end_session() -> JSONResponse:
    response = JSONResponse({"authenticated": False})
    response.delete_cookie(SESSION_COOKIE)
    return response


@app.get("/health", tags=["system"])
def health_check() -> JSONResponse:
    """Report whether the API and its database are available (503 when not)."""
    database_ok = ingestion_service.database_available()
    return JSONResponse(
        {"status": "ok" if database_ok else "degraded", "database": "ok" if database_ok else "unavailable"},
        status_code=200 if database_ok else 503,
    )


@app.get("/metrics", tags=["system"], response_class=PlainTextResponse)
def metrics(request: Request) -> PlainTextResponse:
    """Prometheus metrics: requests, projects, documents, findings, runs (no content)."""
    if auth_mode() == "users":
        user = current_user(request)
        if not user.is_admin:
            return PlainTextResponse("Administrators only.\n", status_code=403)
    return PlainTextResponse(
        render_metrics(ingestion_service.metric_counts()),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/health/ollama", tags=["system"])
def ollama_health_check(request: Request) -> JSONResponse:
    """Report whether the Ollama host is reachable and the configured models are pulled."""
    if auth_mode() == "users":
        current_user(request)  # reveals the LLM host address: signed-in users only
    report = check_ollama()
    healthy = report["reachable"] and report["error"] is None
    return JSONResponse(report, status_code=200 if healthy else 503)

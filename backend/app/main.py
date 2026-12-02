"""Consistency Radar API application."""

from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import ingestion_service, router
from app.services.llm.health import check_ollama

DEFAULT_FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
DEFAULT_CORS_ORIGINS = "http://127.0.0.1:5500,http://localhost:5500"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Background analysis runs do not survive a restart; release their locks.
    ingestion_service.recover_interrupted_runs()
    yield


app = FastAPI(
    title="Consistency Radar",
    description="Evidence-based consistency and knowledge-drift detection.",
    version="0.1.0",
    lifespan=lifespan,
)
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
)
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


@app.get("/health", tags=["system"])
def health_check() -> dict[str, str]:
    """Report whether the API is available."""
    return {"status": "ok"}


@app.get("/health/ollama", tags=["system"])
def ollama_health_check() -> JSONResponse:
    """Report whether the Ollama host is reachable and the configured models are pulled."""
    report = check_ollama()
    healthy = report["reachable"] and report["error"] is None
    return JSONResponse(report, status_code=200 if healthy else 503)

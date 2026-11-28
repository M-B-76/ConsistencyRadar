"""Consistency Radar API application."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import ingestion_service, router
from app.services.llm.health import check_ollama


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
    allow_origins=["http://127.0.0.1:5500", "http://localhost:5500"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    """Point users to the API health check and interactive documentation."""
    return {
        "service": "Consistency Radar API",
        "health": "/health",
        "docs": "/docs",
    }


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

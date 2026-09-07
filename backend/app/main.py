"""Consistency Radar API application."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router

app = FastAPI(
    title="Consistency Radar",
    description="Evidence-based consistency and knowledge-drift detection.",
    version="0.1.0",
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

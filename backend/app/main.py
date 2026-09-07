"""Consistency Radar API application."""

from fastapi import FastAPI

from app.api.routes import router

app = FastAPI(
    title="Consistency Radar",
    description="Evidence-based consistency and knowledge-drift detection.",
    version="0.1.0",
)
app.include_router(router)


@app.get("/health", tags=["system"])
def health_check() -> dict[str, str]:
    """Report whether the API is available."""
    return {"status": "ok"}

"""Database configuration for local development and production deployments."""

import os
from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Base class for persistence models."""


def database_url() -> str:
    return os.getenv("DATABASE_URL", "sqlite:///./consistency_radar.db")


def create_session_factory(url: str | None = None) -> sessionmaker[Session]:
    configured_url = url or database_url()
    connect_args = {"check_same_thread": False} if configured_url.startswith("sqlite") else {}
    engine = create_engine(configured_url, connect_args=connect_args)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def initialize_database(session_factory: sessionmaker[Session]) -> None:
    from app.models.entities import (
        AnalysisRun,
        Claim,
        Chunk,
        Document,
        Finding,
        PairComparison,
        Project,
        Rule,
        Source,
    )  # noqa: F401

    engine = session_factory.kw["bind"]
    Base.metadata.create_all(engine)
    if engine.dialect.name == "sqlite":
        _migrate_sqlite_schema(engine)


def _migrate_sqlite_schema(engine) -> None:
    """Add columns introduced after the initial local database schema."""
    inspector = inspect(engine)
    source_columns = {column["name"] for column in inspector.get_columns("sources")}
    additions = {
        "storage_key": "TEXT NOT NULL DEFAULT ''",
        "mime_type": "TEXT NOT NULL DEFAULT 'application/octet-stream'",
        "file_size": "INTEGER NOT NULL DEFAULT 0",
        "version": "INTEGER NOT NULL DEFAULT 1",
        "supersedes_id": "TEXT",
        "superseded_at": "DATETIME",
    }
    with engine.begin() as connection:
        for name, definition in additions.items():
            if name not in source_columns:
                connection.execute(text(f"ALTER TABLE sources ADD COLUMN {name} {definition}"))
        claim_columns = {column["name"] for column in inspect(engine).get_columns("claims")}
        for name, definition in {
            "embedding": "JSON",
            "embedding_model": "TEXT",
            "page_number": "INTEGER",
            "section": "TEXT",
            "unit": "TEXT",
            "normalized_value": "TEXT",
            "value_kind": "TEXT",
            "dimension": "TEXT",
            "bound": "TEXT",
            "key_terms": "JSON",
        }.items():
            if name not in claim_columns:
                connection.execute(text(f"ALTER TABLE claims ADD COLUMN {name} {definition}"))
        run_columns = {column["name"] for column in inspect(engine).get_columns("analysis_runs")}
        for name, definition in {
            "updated_at": "DATETIME",
            "phase": "TEXT",
            "progress_current": "INTEGER NOT NULL DEFAULT 0",
            "progress_total": "INTEGER NOT NULL DEFAULT 0",
            "claim_count": "INTEGER NOT NULL DEFAULT 0",
            "candidate_pair_count": "INTEGER NOT NULL DEFAULT 0",
            "compared_pair_count": "INTEGER NOT NULL DEFAULT 0",
            "cached_pair_count": "INTEGER NOT NULL DEFAULT 0",
            "failed_pair_count": "INTEGER NOT NULL DEFAULT 0",
            "pair_limit_reached": "BOOLEAN NOT NULL DEFAULT 0",
            "timings": "JSON",
        }.items():
            if name not in run_columns:
                connection.execute(text(f"ALTER TABLE analysis_runs ADD COLUMN {name} {definition}"))
        finding_columns = {column["name"] for column in inspect(engine).get_columns("findings")}
        if "recommendation" not in finding_columns:
            connection.execute(text("ALTER TABLE findings ADD COLUMN recommendation TEXT"))
        if "resolution_note" not in finding_columns:
            connection.execute(text("ALTER TABLE findings ADD COLUMN resolution_note TEXT"))
        if "detector" not in finding_columns:
            connection.execute(text("ALTER TABLE findings ADD COLUMN detector TEXT"))
        chunk_columns = {column["name"] for column in inspect(engine).get_columns("chunks")}
        if "page_number" not in chunk_columns:
            connection.execute(text("ALTER TABLE chunks ADD COLUMN page_number INTEGER"))
        if "section" not in chunk_columns:
            connection.execute(text("ALTER TABLE chunks ADD COLUMN section TEXT"))


def get_session(session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    with session_factory() as session:
        yield session

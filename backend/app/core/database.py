"""Database configuration for local development and production deployments."""

import os
from collections.abc import Generator

from pathlib import Path

from alembic import command
from alembic.config import Config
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


MIGRATIONS_PATH = Path(__file__).resolve().parents[1] / "migrations"
BASELINE_REVISION = "0001"
# Tables created by the baseline revision; databases older than migrations may lack some.
BASELINE_TABLES = (
    "projects", "analysis_runs", "sources", "documents", "chunks", "claims",
    "findings", "pair_comparisons", "rules",
)


def initialize_database(session_factory: sessionmaker[Session]) -> None:
    """Bring the database schema up to date with Alembic migrations.

    Databases created before migrations existed have tables but no
    ``alembic_version``: they are first patched with the legacy SQLite column
    additions and any missing tables, then stamped at the baseline revision,
    so later revisions apply normally.
    """
    import app.models.entities  # noqa: F401  (registers the tables on Base.metadata)

    engine = session_factory.kw["bind"]
    tables = set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        config = _alembic_config(connection)
        if "projects" in tables and "alembic_version" not in tables:
            if engine.dialect.name == "sqlite":
                _migrate_sqlite_schema(connection)
            # Only tables of the baseline revision: later revisions create their own.
            Base.metadata.create_all(
                connection,
                tables=[Base.metadata.tables[name] for name in BASELINE_TABLES],
            )
            command.stamp(config, BASELINE_REVISION)
        command.upgrade(config, "head")


def _alembic_config(connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_PATH))
    config.attributes["connection"] = connection
    return config


def _migrate_sqlite_schema(connection) -> None:
    """Add columns introduced before migrations existed (legacy local databases)."""
    inspector = inspect(connection)
    source_columns = {column["name"] for column in inspector.get_columns("sources")}
    additions = {
        "storage_key": "TEXT NOT NULL DEFAULT ''",
        "mime_type": "TEXT NOT NULL DEFAULT 'application/octet-stream'",
        "file_size": "INTEGER NOT NULL DEFAULT 0",
        "version": "INTEGER NOT NULL DEFAULT 1",
        "supersedes_id": "TEXT",
        "superseded_at": "DATETIME",
    }
    for name, definition in additions.items():
        if name not in source_columns:
            connection.execute(text(f"ALTER TABLE sources ADD COLUMN {name} {definition}"))
    claim_columns = {column["name"] for column in inspect(connection).get_columns("claims")}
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
    run_columns = {column["name"] for column in inspect(connection).get_columns("analysis_runs")}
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
    finding_columns = {column["name"] for column in inspect(connection).get_columns("findings")}
    if "recommendation" not in finding_columns:
        connection.execute(text("ALTER TABLE findings ADD COLUMN recommendation TEXT"))
    if "resolution_note" not in finding_columns:
        connection.execute(text("ALTER TABLE findings ADD COLUMN resolution_note TEXT"))
    if "detector" not in finding_columns:
        connection.execute(text("ALTER TABLE findings ADD COLUMN detector TEXT"))
    chunk_columns = {column["name"] for column in inspect(connection).get_columns("chunks")}
    if "page_number" not in chunk_columns:
        connection.execute(text("ALTER TABLE chunks ADD COLUMN page_number INTEGER"))
    if "section" not in chunk_columns:
        connection.execute(text("ALTER TABLE chunks ADD COLUMN section TEXT"))


def get_session(session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    with session_factory() as session:
        yield session

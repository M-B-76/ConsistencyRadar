import asyncio
import sqlite3
from io import BytesIO

from fastapi import UploadFile
from sqlalchemy import create_engine, inspect
from starlette.datastructures import Headers

from alembic.script import ScriptDirectory
from alembic.config import Config

from app.core.database import MIGRATIONS_PATH
from app.services.ingestion.service import IngestionService
from app.services.storage.local import LocalSourceStorage

def _head() -> str:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_PATH))
    return ScriptDirectory.from_config(config).get_current_head()


HEAD = _head()

# The schema as it was before migrations and before later column additions.
LEGACY_SCHEMA = """
CREATE TABLE projects (id VARCHAR(36) PRIMARY KEY, name VARCHAR(200) NOT NULL, created_at DATETIME NOT NULL);
CREATE TABLE sources (id VARCHAR(36) PRIMARY KEY, project_id VARCHAR(36) NOT NULL REFERENCES projects(id),
  filename VARCHAR(255) NOT NULL, source_type VARCHAR(30) NOT NULL, content_hash VARCHAR(64) NOT NULL,
  created_at DATETIME NOT NULL);
CREATE TABLE documents (id VARCHAR(36) PRIMARY KEY, source_id VARCHAR(36) NOT NULL REFERENCES sources(id),
  filename VARCHAR(255) NOT NULL, source_type VARCHAR(30) NOT NULL, content TEXT NOT NULL,
  content_hash VARCHAR(64) NOT NULL, created_at DATETIME NOT NULL, page_count INTEGER);
CREATE TABLE chunks (id VARCHAR(36) PRIMARY KEY, document_id VARCHAR(36) NOT NULL REFERENCES documents(id),
  sequence INTEGER NOT NULL, content TEXT NOT NULL, start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL,
  embedding JSON, embedding_model VARCHAR(100));
CREATE TABLE claims (id VARCHAR(36) PRIMARY KEY, chunk_id VARCHAR(36) NOT NULL REFERENCES chunks(id),
  text TEXT NOT NULL, category VARCHAR(50) NOT NULL, subject VARCHAR(500) NOT NULL, predicate VARCHAR(200) NOT NULL,
  value VARCHAR(200) NOT NULL, start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL, confidence FLOAT NOT NULL);
CREATE TABLE findings (id VARCHAR(36) PRIMARY KEY, project_id VARCHAR(36) NOT NULL REFERENCES projects(id),
  claim_a_id VARCHAR(36) NOT NULL, claim_b_id VARCHAR(36) NOT NULL, finding_type VARCHAR(50) NOT NULL,
  severity VARCHAR(20) NOT NULL, confidence FLOAT NOT NULL, explanation TEXT NOT NULL,
  status VARCHAR(30) NOT NULL, created_at DATETIME NOT NULL);
CREATE TABLE analysis_runs (id VARCHAR(36) PRIMARY KEY, project_id VARCHAR(36) NOT NULL REFERENCES projects(id),
  provider VARCHAR(30) NOT NULL, status VARCHAR(20) NOT NULL, finding_count INTEGER NOT NULL, error TEXT,
  created_at DATETIME NOT NULL, started_at DATETIME, completed_at DATETIME);
INSERT INTO projects VALUES ('legacy-project', 'Legacy', '2026-09-01 10:00:00');
"""


def _service(tmp_path, name):
    return IngestionService(
        f"sqlite:///{(tmp_path / name).as_posix()}", storage=LocalSourceStorage(tmp_path / "storage")
    )


def _revision(path) -> str:
    with sqlite3.connect(path) as connection:
        return connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]


def test_new_database_is_created_by_migrations(tmp_path) -> None:
    service = _service(tmp_path, "new.db")
    service.dispose()

    assert _revision(tmp_path / "new.db") == HEAD
    tables = set(inspect(create_engine(f"sqlite:///{(tmp_path / 'new.db').as_posix()}")).get_table_names())
    assert {"projects", "claims", "findings", "rules", "pair_comparisons", "alembic_version"} <= tables


def test_legacy_database_is_upgraded_and_keeps_its_data(tmp_path) -> None:
    with sqlite3.connect(tmp_path / "legacy.db") as connection:
        connection.executescript(LEGACY_SCHEMA)

    service = _service(tmp_path, "legacy.db")
    try:
        assert [project.name for project in service.list_projects()] == ["Legacy"]
        upload = UploadFile(file=BytesIO(b"User data is retained for 30 days."), filename="a.md",
                            headers=Headers({"content-type": "text/markdown"}))
        asyncio.run(service.ingest("legacy-project", upload))
        upload = UploadFile(file=BytesIO(b"User data is retained for 90 days."), filename="b.md",
                            headers=Headers({"content-type": "text/markdown"}))
        asyncio.run(service.ingest("legacy-project", upload))
        service.create_rule("legacy-project", "User data must be retained for at most 60 days.")
        service.analyze("legacy-project")
        assert len(service.list_findings("legacy-project")) == 2
    finally:
        service.dispose()

    assert _revision(tmp_path / "legacy.db") == HEAD
    columns = {c["name"] for c in inspect(create_engine(f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}")).get_columns("claims")}
    assert {"section", "normalized_value", "key_terms"} <= columns


def test_initialization_is_idempotent(tmp_path) -> None:
    _service(tmp_path, "twice.db").dispose()
    _service(tmp_path, "twice.db").dispose()

    assert _revision(tmp_path / "twice.db") == HEAD

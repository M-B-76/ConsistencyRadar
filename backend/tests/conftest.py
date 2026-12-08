"""Test configuration.

The API module creates its service at import time, so the environment must be
set here, before any test imports ``app.main``. Tests then use a throwaway
SQLite database and storage folder instead of the developer's local data, and
the offline hash embeddings regardless of the shell's configuration.
"""

import os
import shutil
import tempfile
from pathlib import Path

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="consistency-radar-tests-"))

# TEST_DATABASE_URL runs the API-level tests against another database (CI uses
# PostgreSQL); tests that create their own service keep using SQLite files.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite:///{(_TEST_ROOT / 'test.db').as_posix()}"
)
os.environ["SOURCE_STORAGE_PATH"] = str(_TEST_ROOT / "storage")
os.environ["EMBEDDING_PROVIDER"] = "hash"


def pytest_sessionfinish(session, exitstatus) -> None:
    from app.api.routes import ingestion_service

    ingestion_service.dispose()
    shutil.rmtree(_TEST_ROOT, ignore_errors=True)

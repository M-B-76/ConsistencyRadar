"""Local filesystem storage for original uploaded files."""

import os
from pathlib import Path
import shutil


class LocalSourceStorage:
    """Store files below a configured root using generated source IDs."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or os.getenv("SOURCE_STORAGE_PATH", "storage")).resolve()

    def save(self, project_id: str, source_id: str, content: bytes) -> str:
        relative_path = Path("projects") / project_id / "sources" / f"{source_id}.bin"
        destination = self.root / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        return relative_path.as_posix()

    def read(self, storage_key: str) -> bytes:
        return self._path(storage_key).read_bytes()

    def delete(self, storage_key: str) -> None:
        """Remove a stored file; a file that is already gone is not an error."""
        self._path(storage_key).unlink(missing_ok=True)

    def delete_project(self, project_id: str) -> None:
        """Remove a project's storage folder once its files are deleted."""
        folder = self._path(f"projects/{project_id}")
        if folder.is_dir():
            shutil.rmtree(folder)

    def _path(self, storage_key: str) -> Path:
        candidate = (self.root / storage_key).resolve()
        if self.root not in candidate.parents:
            raise ValueError("Storage key points outside the configured storage root.")
        return candidate

"""Local filesystem storage for original uploaded files."""

import os
from pathlib import Path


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
        root = self.root
        candidate = (root / storage_key).resolve()
        if root not in candidate.parents:
            raise ValueError("Storage key points outside the configured storage root.")
        return candidate.read_bytes()

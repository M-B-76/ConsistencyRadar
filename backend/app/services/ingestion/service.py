"""Project and source ingestion service."""

from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4

from fastapi import UploadFile

from app.models.schemas import DocumentResponse, ProjectResponse, SourceResponse
from app.services.parsing.parser import parse_source


class IngestionService:
    """In-memory store for the first API slice.

    Persistence will be introduced with the relational data model milestone.
    Keeping the service boundary separate makes that migration localized.
    """

    def __init__(self) -> None:
        self._projects: dict[str, ProjectResponse] = {}
        self._documents: dict[tuple[str, str], DocumentResponse] = {}

    def create_project(self, name: str) -> ProjectResponse:
        project = ProjectResponse(
            id=str(uuid4()),
            name=name,
            created_at=datetime.now(timezone.utc),
        )
        self._projects[project.id] = project
        return project

    async def ingest(self, project_id: str, upload: UploadFile) -> SourceResponse:
        if project_id not in self._projects:
            raise KeyError(project_id)

        filename = upload.filename or ""
        raw_content = await upload.read()
        parsed = parse_source(filename, raw_content)
        document_id = str(uuid4())
        source_id = str(uuid4())
        document = DocumentResponse(
            id=document_id,
            filename=filename,
            source_type=self._source_type(filename),
            content=parsed.content,
            content_hash=sha256(raw_content).hexdigest(),
            created_at=datetime.now(timezone.utc),
            page_count=parsed.page_count,
        )
        self._documents[(project_id, document_id)] = document
        return SourceResponse(
            id=source_id,
            project_id=project_id,
            filename=filename,
            source_type=document.source_type,
            content_hash=document.content_hash,
            created_at=document.created_at,
            documents=[document],
        )

    def get_document(self, project_id: str, document_id: str) -> DocumentResponse:
        return self._documents[(project_id, document_id)]

    @staticmethod
    def _source_type(filename: str) -> str:
        from pathlib import PurePath

        suffix = PurePath(filename).suffix.lower()
        return {".txt": "txt", ".md": "markdown", ".markdown": "markdown", ".pdf": "pdf"}[suffix]

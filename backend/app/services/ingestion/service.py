"""Project and source ingestion service."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import PurePath
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from app.core.database import create_session_factory, initialize_database
from app.models.entities import Chunk, Document, Project, Source
from app.models.schemas import ChunkResponse, DocumentResponse, ProjectResponse, SourceResponse
from app.services.parsing.chunker import chunk_text
from app.services.parsing.parser import SUPPORTED_TYPES, parse_source


class IngestionService:
    """Persist projects and parsed documents in a relational database."""

    def __init__(self, database_url: str | None = None) -> None:
        self._session_factory = create_session_factory(database_url)
        initialize_database(self._session_factory)

    def create_project(self, name: str) -> ProjectResponse:
        project = Project(id=str(uuid4()), name=name, created_at=datetime.now(timezone.utc))
        with self._session_factory() as session:
            session.add(project)
            session.commit()
            return self._project_response(project)

    async def ingest(self, project_id: str, upload: UploadFile) -> SourceResponse:
        filename = upload.filename or ""
        raw_content = await upload.read()
        parsed = parse_source(filename, raw_content)
        source_type = self._source_type(filename)
        content_hash = sha256(raw_content).hexdigest()

        with self._session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)

            source = Source(
                id=str(uuid4()),
                project_id=project_id,
                filename=filename,
                source_type=source_type,
                content_hash=content_hash,
                created_at=datetime.now(timezone.utc),
            )
            source.documents.append(
                Document(
                    id=str(uuid4()),
                    filename=filename,
                    source_type=source_type,
                    content=parsed.content,
                    content_hash=content_hash,
                    created_at=source.created_at,
                    page_count=parsed.page_count,
                )
            )
            document = source.documents[0]
            document.chunks = [
                Chunk(
                    id=str(uuid4()),
                    sequence=chunk.sequence,
                    content=chunk.content,
                    start_offset=chunk.start_offset,
                    end_offset=chunk.end_offset,
                )
                for chunk in chunk_text(parsed.content)
            ]
            session.add(source)
            session.commit()
            return self._source_response(source)

    def get_document(self, project_id: str, document_id: str) -> DocumentResponse:
        with self._session_factory() as session:
            document = session.scalar(
                select(Document)
                .join(Document.source)
                .where(Document.id == document_id, Source.project_id == project_id)
            )
            if document is None:
                raise KeyError(document_id)
            return self._document_response(document)

    def list_documents(self, project_id: str) -> list[DocumentResponse]:
        with self._session_factory() as session:
            documents = session.scalars(
                select(Document)
                .join(Document.source)
                .where(Source.project_id == project_id)
                .order_by(Document.created_at)
            ).all()
            if not session.get(Project, project_id):
                raise KeyError(project_id)
            return [self._document_response(document) for document in documents]

    def list_chunks(self, project_id: str, document_id: str) -> list[ChunkResponse]:
        with self._session_factory() as session:
            document = session.scalar(
                select(Document)
                .join(Document.source)
                .where(Document.id == document_id, Source.project_id == project_id)
            )
            if document is None:
                raise KeyError(document_id)
            chunks = session.scalars(
                select(Chunk)
                .where(Chunk.document_id == document_id)
                .order_by(Chunk.sequence)
            ).all()
            return [ChunkResponse.model_validate(chunk, from_attributes=True) for chunk in chunks]

    @staticmethod
    def _project_response(project: Project) -> ProjectResponse:
        return ProjectResponse(id=project.id, name=project.name, created_at=project.created_at)

    @staticmethod
    def _document_response(document: Document) -> DocumentResponse:
        return DocumentResponse.model_validate(document, from_attributes=True)

    @classmethod
    def _source_response(cls, source: Source) -> SourceResponse:
        return SourceResponse(
            id=source.id,
            project_id=source.project_id,
            filename=source.filename,
            source_type=source.source_type,
            content_hash=source.content_hash,
            created_at=source.created_at,
            documents=[cls._document_response(document) for document in source.documents],
        )

    @staticmethod
    def _source_type(filename: str) -> str:
        suffix = PurePath(filename).suffix.lower()
        return SUPPORTED_TYPES[suffix]

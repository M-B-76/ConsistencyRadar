"""Project and source ingestion service."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import PurePath
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from app.core.database import create_session_factory, initialize_database
from app.models.entities import Claim, Chunk, Document, Finding, Project, Source
from app.models.schemas import (
    ChunkResponse,
    ClaimResponse,
    DocumentResponse,
    FindingResponse,
    FindingSummaryResponse,
    ProjectResponse,
    SourceResponse,
)
from app.services.claims.extractor import extract_claims
from app.services.analysis.comparator import compare_claims
from app.services.parsing.chunker import chunk_text
from app.services.parsing.parser import SUPPORTED_TYPES, parse_source
from app.services.embeddings.provider import (
    EmbeddingProvider,
    LocalHashEmbeddingProvider,
    cosine_similarity,
)


class IngestionService:
    """Persist projects and parsed documents in a relational database."""

    def __init__(
        self,
        database_url: str | None = None,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> None:
        self._session_factory = create_session_factory(database_url)
        self._embedding_provider = embedding_provider or LocalHashEmbeddingProvider()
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
            document.chunks = []
            for chunk in chunk_text(parsed.content):
                chunk_entity = Chunk(
                    id=str(uuid4()),
                    sequence=chunk.sequence,
                    content=chunk.content,
                    start_offset=chunk.start_offset,
                    end_offset=chunk.end_offset,
                    embedding=self._embedding_provider.embed(chunk.content),
                    embedding_model=self._embedding_provider.model_name,
                )
                chunk_entity.claims = [
                    Claim(
                        id=str(uuid4()),
                        text=candidate.text,
                        category=candidate.category,
                        subject=candidate.subject,
                        predicate=candidate.predicate,
                        value=candidate.value,
                        start_offset=chunk.start_offset + candidate.start_offset,
                        end_offset=chunk.start_offset + candidate.end_offset,
                        confidence=candidate.confidence,
                    )
                    for candidate in extract_claims(chunk.content)
                ]
                document.chunks.append(chunk_entity)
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

    def list_claims(self, project_id: str, document_id: str) -> list[ClaimResponse]:
        with self._session_factory() as session:
            document = session.scalar(
                select(Document)
                .join(Document.source)
                .where(Document.id == document_id, Source.project_id == project_id)
            )
            if document is None:
                raise KeyError(document_id)
            claims = session.scalars(
                select(Claim)
                .join(Claim.chunk)
                .where(Chunk.document_id == document_id)
                .order_by(Claim.start_offset)
            ).all()
            return [ClaimResponse.model_validate(claim, from_attributes=True) for claim in claims]

    def analyze(self, project_id: str) -> list[FindingResponse]:
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            claims = session.scalars(
                select(Claim)
                .join(Claim.chunk)
                .join(Chunk.document)
                .join(Document.source)
                .where(Source.project_id == project_id)
                .order_by(Claim.start_offset)
            ).all()
            conflicts = compare_claims(claims)
            existing = {
                (finding.claim_a_id, finding.claim_b_id)
                for finding in session.scalars(
                    select(Finding).where(Finding.project_id == project_id)
                ).all()
            }
            for conflict in conflicts:
                pair = (conflict.claim_a.id, conflict.claim_b.id)
                if pair in existing or pair[::-1] in existing:
                    continue
                session.add(
                    Finding(
                        id=str(uuid4()),
                        project_id=project_id,
                        claim_a_id=conflict.claim_a.id,
                        claim_b_id=conflict.claim_b.id,
                        finding_type="contradiction",
                        severity=conflict.severity,
                        confidence=conflict.confidence,
                        explanation=conflict.explanation,
                        status="needs_review",
                        created_at=datetime.now(timezone.utc),
                    )
                )
            session.commit()
            findings = session.scalars(
                select(Finding)
                .where(Finding.project_id == project_id)
                .order_by(Finding.created_at)
            ).all()
            return [self._finding_response(finding) for finding in findings]

    def list_findings(self, project_id: str) -> list[FindingResponse]:
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            findings = session.scalars(
                select(Finding)
                .where(Finding.project_id == project_id)
                .order_by(Finding.created_at)
            ).all()
            return [self._finding_response(finding) for finding in findings]

    def update_finding_status(
        self, project_id: str, finding_id: str, status: str
    ) -> FindingResponse:
        with self._session_factory() as session:
            finding = session.scalar(
                select(Finding).where(
                    Finding.id == finding_id,
                    Finding.project_id == project_id,
                )
            )
            if finding is None:
                raise KeyError(finding_id)
            finding.status = status
            session.commit()
            session.refresh(finding)
            return self._finding_response(finding)

    def finding_summary(self, project_id: str) -> FindingSummaryResponse:
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            findings = session.scalars(
                select(Finding).where(Finding.project_id == project_id)
            ).all()
            by_severity: dict[str, int] = {}
            by_status: dict[str, int] = {}
            for finding in findings:
                by_severity[finding.severity] = by_severity.get(finding.severity, 0) + 1
                by_status[finding.status] = by_status.get(finding.status, 0) + 1
            return FindingSummaryResponse(
                total=len(findings),
                by_severity=by_severity,
                by_status=by_status,
            )

    def search(self, project_id: str, query: str, limit: int = 10) -> list[dict]:
        if not query.strip():
            raise ValueError("query must not be empty.")
        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100.")

        query_embedding = self._embedding_provider.embed(query)
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            chunks = session.scalars(
                select(Chunk)
                .join(Chunk.document)
                .join(Document.source)
                .where(Source.project_id == project_id)
            ).all()
            results = [
                {
                    "id": chunk.id,
                    "document_id": chunk.document_id,
                    "sequence": chunk.sequence,
                    "content": chunk.content,
                    "start_offset": chunk.start_offset,
                    "end_offset": chunk.end_offset,
                    "score": cosine_similarity(query_embedding, chunk.embedding or []),
                    "filename": chunk.document.filename,
                }
                for chunk in chunks
            ]
            return sorted(results, key=lambda result: result["score"], reverse=True)[:limit]

    @staticmethod
    def _project_response(project: Project) -> ProjectResponse:
        return ProjectResponse(id=project.id, name=project.name, created_at=project.created_at)

    @staticmethod
    def _document_response(document: Document) -> DocumentResponse:
        return DocumentResponse.model_validate(document, from_attributes=True)

    @staticmethod
    def _finding_response(finding: Finding) -> FindingResponse:
        return FindingResponse.model_validate(finding, from_attributes=True)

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

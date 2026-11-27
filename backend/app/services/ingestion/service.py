"""Project and source ingestion service."""

from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import PurePath
from types import SimpleNamespace
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from app.core.database import create_session_factory, initialize_database
from app.models.entities import AnalysisRun, Claim, Chunk, Document, Finding, Project, Source
from app.models.schemas import (
    ChunkResponse,
    ClaimResponse,
    DocumentResponse,
    FindingResponse,
    FindingSummaryResponse,
    AnalysisRunResponse,
    ProjectResponse,
    SourceResponse,
)
from app.services.claims.extractor import extract_claims
from app.services.analysis.comparator import compare_claims
from app.services.analysis.candidates import retrieve_candidate_pairs
from app.services.analysis.semantic import compare_with_llm
from app.services.llm.provider import AzureOpenAIProvider, OllamaChatProvider
from app.services.storage.local import LocalSourceStorage
from app.services.parsing.chunker import chunk_text
from app.services.parsing.parser import SUPPORTED_TYPES, parse_source
from app.services.embeddings.provider import (
    EmbeddingProvider,
    cosine_similarity,
    embedding_provider_from_environment,
)


class IngestionService:
    """Persist projects and parsed documents in a relational database."""

    def __init__(
        self,
        database_url: str | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        storage: LocalSourceStorage | None = None,
    ) -> None:
        self._session_factory = create_session_factory(database_url)
        self._embedding_provider = embedding_provider or embedding_provider_from_environment()
        self._storage = storage or LocalSourceStorage()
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
                storage_key="",
                mime_type=upload.content_type or "application/octet-stream",
                file_size=len(raw_content),
                created_at=datetime.now(timezone.utc),
            )
            source.storage_key = self._storage.save(project_id, source.id, raw_content)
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
                    page_number=parsed.page_at(chunk.start_offset),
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
                        page_number=parsed.page_at(chunk.start_offset + candidate.start_offset),
                        embedding=self._embedding_provider.embed(candidate.text),
                        embedding_model=self._embedding_provider.model_name,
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

    def download_source(self, project_id: str, source_id: str):
        with self._session_factory() as session:
            source = session.scalar(
                select(Source).where(
                    Source.id == source_id,
                    Source.project_id == project_id,
                )
            )
            if source is None:
                raise KeyError(source_id)
            from fastapi.responses import Response

            return Response(
                content=self._storage.read(source.storage_key),
                media_type=source.mime_type,
                headers={
                    "Content-Disposition": f'attachment; filename="{source.filename}"',
                },
            )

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

    def analyze(self, project_id: str, provider: str = "deterministic") -> list[FindingResponse]:
        if provider not in {"deterministic", "azure", "ollama"}:
            raise ValueError("provider must be 'deterministic', 'azure', or 'ollama'.")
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
            if provider in {"azure", "ollama"}:
                llm_provider = (
                    AzureOpenAIProvider() if provider == "azure" else OllamaChatProvider()
                )
                semantic_conflicts = []
                candidate_pairs = retrieve_candidate_pairs(
                    claims,
                    threshold=float(os.getenv("CLAIM_SIMILARITY_THRESHOLD", "0.35")),
                )
                pairs = {(pair.first.id, pair.second.id) for pair in candidate_pairs}
                pairs.update((conflict.claim_a.id, conflict.claim_b.id) for conflict in conflicts)
                claims_by_id = {claim.id: claim for claim in claims}
                for first_id, second_id in pairs:
                    first = claims_by_id[first_id]
                    second = claims_by_id[second_id]
                    decision = compare_with_llm(
                        first, second, llm_provider
                    )
                    if decision.relationship != "unrelated":
                        semantic_conflicts.append(
                            SimpleNamespace(
                                claim_a=first,
                                claim_b=second,
                                severity=decision.severity,
                                confidence=decision.confidence,
                                explanation=decision.explanation,
                            )
                        )
                conflicts = semantic_conflicts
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

    def create_analysis_run(self, project_id: str, provider: str) -> AnalysisRunResponse:
        if provider not in {"deterministic", "azure", "ollama"}:
            raise ValueError("provider must be 'deterministic', 'azure', or 'ollama'.")
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            run = AnalysisRun(
                id=str(uuid4()),
                project_id=project_id,
                provider=provider,
                status="queued",
                finding_count=0,
                created_at=datetime.now(timezone.utc),
            )
            session.add(run)
            session.commit()
            return self._analysis_run_response(run)

    def execute_analysis_run(self, run_id: str) -> None:
        with self._session_factory() as session:
            run = session.get(AnalysisRun, run_id)
            if run is None:
                return
            run.status = "running"
            run.started_at = datetime.now(timezone.utc)
            session.commit()
            project_id, provider = run.project_id, run.provider

        try:
            findings = self.analyze(project_id, provider)
        except Exception as error:
            with self._session_factory() as session:
                run = session.get(AnalysisRun, run_id)
                if run is not None:
                    run.status = "failed"
                    run.error = str(error)
                    run.completed_at = datetime.now(timezone.utc)
                    session.commit()
            return

        with self._session_factory() as session:
            run = session.get(AnalysisRun, run_id)
            if run is not None:
                run.status = "completed"
                run.finding_count = len(findings)
                run.completed_at = datetime.now(timezone.utc)
                session.commit()

    def get_analysis_run(self, project_id: str, run_id: str) -> AnalysisRunResponse:
        with self._session_factory() as session:
            run = session.scalar(
                select(AnalysisRun).where(
                    AnalysisRun.id == run_id,
                    AnalysisRun.project_id == project_id,
                )
            )
            if run is None:
                raise KeyError(run_id)
            return self._analysis_run_response(run)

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
                    "page_number": chunk.page_number,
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
    def _analysis_run_response(run: AnalysisRun) -> AnalysisRunResponse:
        return AnalysisRunResponse.model_validate(run, from_attributes=True)

    @staticmethod
    def _document_response(document: Document) -> DocumentResponse:
        return DocumentResponse.model_validate(document, from_attributes=True)

    @staticmethod
    def _finding_response(finding: Finding) -> FindingResponse:
        return FindingResponse(
            id=finding.id,
            finding_type=finding.finding_type,
            severity=finding.severity,
            confidence=finding.confidence,
            explanation=finding.explanation,
            status=finding.status,
            created_at=finding.created_at,
            claim_a=IngestionService._finding_claim_response(finding.claim_a),
            claim_b=IngestionService._finding_claim_response(finding.claim_b),
        )

    @staticmethod
    def _finding_claim_response(claim: Claim):
        document = claim.chunk.document
        source = document.source
        return {
            "id": claim.id,
            "text": claim.text,
            "category": claim.category,
            "subject": claim.subject,
            "predicate": claim.predicate,
            "value": claim.value,
            "start_offset": claim.start_offset,
            "end_offset": claim.end_offset,
            "confidence": claim.confidence,
            "page_number": claim.page_number,
            "source_id": source.id,
            "document_id": document.id,
            "filename": source.filename,
            "source_type": source.source_type,
            "download_url": f"/api/projects/{source.project_id}/sources/{source.id}/download",
        }

    @classmethod
    def _source_response(cls, source: Source) -> SourceResponse:
        return SourceResponse(
            id=source.id,
            project_id=source.project_id,
            filename=source.filename,
            source_type=source.source_type,
            content_hash=source.content_hash,
            mime_type=source.mime_type,
            file_size=source.file_size,
            download_url=f"/api/projects/{source.project_id}/sources/{source.id}/download",
            created_at=source.created_at,
            documents=[cls._document_response(document) for document in source.documents],
        )

    @staticmethod
    def _source_type(filename: str) -> str:
        suffix = PurePath(filename).suffix.lower()
        return SUPPORTED_TYPES[suffix]

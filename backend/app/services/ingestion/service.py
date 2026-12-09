"""Project and source ingestion service."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
import time
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import func, select, text, update
from app.core.database import create_session_factory, initialize_database
from app.core.logging import get_logger
from app.services import notifications
from app.models.entities import (
    AnalysisRun, Claim, Chunk, Document, EvidenceCheck, Finding, Project, ProjectMember, Rule, Source,
)
from app.models.schemas import (
    ChunkResponse,
    ClaimResponse,
    DocumentResponse,
    FindingResponse,
    FindingGroupResponse,
    FindingSummaryResponse,
    AnalysisRunResponse,
    AnalysisRunHistoryEntry,
    EvidenceCheckResponse,
    IngestionStats,
    ProjectResponse,
    RuleResponse,
    SourceChangesResponse,
    SourceResponse,
)
from app.services.claims.extractor import extract_claims
from app.services.findings.grouping import group_findings
from app.services.findings.quality import detector_of, quality_report
from app.services.findings.recommendations import recommend_for_pair
from app.services.rules.store import RULES_SOURCE_TYPE, create_rule, delete_rule
from app.services.reports.builder import build_report, report_data
from app.services.versioning import diff_claims
from app.services.deletion import delete_project, delete_source
from app.services.analysis.runner import PROVIDERS, AnalysisCancelled, AnalysisSettings, run_analysis
from app.services.llm.provider import AzureOpenAIProvider, LLMProvider, OllamaChatProvider
from app.services.storage.local import LocalSourceStorage
from app.services.parsing.chunker import chunk_text
from app.services.parsing.parser import CONFIG_TYPES, parse_source, source_type_for
from app.services.embeddings.provider import (
    EmbeddingProvider,
    cosine_similarity,
    embedding_provider_from_environment,
)

ACTIVE_RUN_STATUSES = ("queued", "running")
MAX_RUN_ATTEMPTS = 2


def run_execution() -> str:
    """``inline`` (FastAPI background task, default) or ``worker`` (separate worker processes)."""
    mode = os.getenv("RUN_EXECUTION", "inline").strip().lower()
    if mode not in {"inline", "worker"}:
        raise ValueError("RUN_EXECUTION must be inline or worker.")
    return mode
logger = get_logger("service")


# Providers that send claim text off the local network.
EXTERNAL_PROVIDERS = {"azure"}


class ExternalLLMNotAllowed(Exception):
    """The project does not allow sending its content to an external LLM provider."""


class ActiveRunError(Exception):
    """An analysis run is already queued or running for the project."""

    def __init__(self, run: AnalysisRunResponse) -> None:
        super().__init__(f"Analysis run {run.id} is already {run.status} for this project.")
        self.run = run


def default_llm_factory(provider: str) -> LLMProvider:
    return AzureOpenAIProvider() if provider == "azure" else OllamaChatProvider()


class IngestionService:
    """Persist projects and parsed documents in a relational database."""

    def __init__(
        self,
        database_url: str | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        storage: LocalSourceStorage | None = None,
        llm_factory=None,
        notifier=None,
    ) -> None:
        self._session_factory = create_session_factory(database_url)
        self._llm_factory = llm_factory or default_llm_factory
        # Sends a webhook message; replaceable in tests.
        self._notify = notifier or notifications.send
        self._embedding_provider = embedding_provider or embedding_provider_from_environment()
        self._storage = storage or LocalSourceStorage()
        initialize_database(self._session_factory)

    def database_available(self) -> bool:
        try:
            with self._session_factory() as session:
                session.execute(text("SELECT 1"))
            return True
        except Exception:  # any driver error means the database cannot be used
            logger.warning("database health check failed", exc_info=True)
            return False

    def dispose(self) -> None:
        """Close pooled database connections (lets tests delete their database)."""
        self._session_factory.kw["bind"].dispose()

    def create_project(self, name: str, owner_id: str | None = None) -> ProjectResponse:
        project = Project(id=str(uuid4()), name=name, created_at=datetime.now(timezone.utc))
        with self._session_factory() as session:
            session.add(project)
            if owner_id is not None:
                session.add(ProjectMember(
                    project_id=project.id, user_id=owner_id, role="owner", created_at=project.created_at,
                ))
            session.commit()
            return self._project_response(project)

    def delete_project(self, project_id: str) -> dict:
        """Permanently delete a project and everything in it."""
        with self._session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)
            self._refuse_while_running(session, project_id)
            counts = delete_project(session, self._storage, project)
            session.commit()
            return counts

    def delete_source(self, project_id: str, source_id: str, all_versions: bool = False) -> dict:
        """Permanently delete a source version (or all versions of the file)."""
        with self._session_factory() as session:
            source = session.scalar(
                select(Source).where(
                    Source.id == source_id,
                    Source.project_id == project_id,
                    Source.source_type != RULES_SOURCE_TYPE,
                )
            )
            if source is None:
                raise KeyError(source_id)
            self._refuse_while_running(session, project_id)
            counts = delete_source(session, self._storage, source, all_versions)
            session.commit()
            return counts

    def _refuse_while_running(self, session, project_id: str) -> None:
        active = session.scalar(
            select(AnalysisRun).where(
                AnalysisRun.project_id == project_id,
                AnalysisRun.status.in_(ACTIVE_RUN_STATUSES),
            )
        )
        if active is not None and not self._is_stale(active):
            raise ActiveRunError(self._analysis_run_response(active))

    def update_project(
        self, project_id: str, name: str | None = None, allow_external_llm: bool | None = None
    ) -> ProjectResponse:
        with self._session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)
            if name is not None:
                project.name = name
            if allow_external_llm is not None:
                project.allow_external_llm = allow_external_llm
                logger.info(
                    "external LLM setting changed",
                    extra={"project_id": project_id, "allow_external_llm": allow_external_llm},
                )
            session.commit()
            return self._project_response(project)

    @staticmethod
    def _check_provider_allowed(project: Project, provider: str) -> None:
        if provider in EXTERNAL_PROVIDERS and not project.allow_external_llm:
            raise ExternalLLMNotAllowed(
                f"Project '{project.name}' does not allow sending content to external LLM "
                f"providers ({provider}). Enable allow_external_llm for this project first, or "
                "use the local Ollama provider."
            )

    def metric_counts(self) -> dict[str, dict[tuple, int]]:
        """Counts for /metrics, grouped by label values."""
        with self._session_factory() as session:
            def grouped(*columns):
                return {tuple(row[:-1]): row[-1] for row in session.execute(
                    select(*columns, func.count()).group_by(*columns)
                ).all()}

            return {
                "radar_projects": {(): session.scalar(select(func.count()).select_from(Project))},
                "radar_documents": {(): session.scalar(
                    select(func.count()).select_from(Document).join(Document.source).where(
                        Source.superseded_at.is_(None), Source.source_type != RULES_SOURCE_TYPE
                    )
                )},
                "radar_findings": grouped(Finding.status, Finding.severity),
                "radar_analysis_runs": grouped(AnalysisRun.status, AnalysisRun.provider),
                "radar_unsupported_claims": grouped(EvidenceCheck.verdict),
            }

    def sessions(self):
        """A new database session (for the accounts layer)."""
        return self._session_factory()

    def list_projects(self, member_id: str | None = None) -> list[ProjectResponse]:
        """All projects, or only those ``member_id`` belongs to."""
        with self._session_factory() as session:
            statement = select(Project).order_by(Project.created_at.desc(), Project.id)
            if member_id is not None:
                statement = statement.join(ProjectMember, ProjectMember.project_id == Project.id).where(
                    ProjectMember.user_id == member_id
                )
            return [self._project_response(project) for project in session.scalars(statement).all()]

    def get_project(self, project_id: str) -> ProjectResponse:
        with self._session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)
            return self._project_response(project)

    async def ingest(self, project_id: str, upload: UploadFile) -> SourceResponse:
        timings: dict[str, float] = {}
        started = time.perf_counter()
        filename = upload.filename or ""
        raw_content = await upload.read()
        parsed = parse_source(filename, raw_content)
        source_type = parsed.detected_type or source_type_for(filename)
        content_hash = sha256(raw_content).hexdigest()
        timings["parse"] = _elapsed_ms(started)

        started = time.perf_counter()
        chunks = chunk_text(parsed.content)
        # Extract from the whole document, not per chunk: chunks overlap, so
        # per-chunk extraction stored overlapping sentences twice and could keep
        # sentences cut off at a chunk boundary.
        candidates_by_chunk = _assign_to_chunks(
            extract_claims(parsed.content, config=source_type in CONFIG_TYPES), chunks
        )
        timings["chunk_and_extract"] = _elapsed_ms(started)

        started = time.perf_counter()
        texts = [chunk.content for chunk in chunks] + [
            candidate.text for candidates in candidates_by_chunk for candidate in candidates
        ]
        vectors = iter(self._embedding_provider.embed_many(texts) if texts else [])
        chunk_vectors = [next(vectors) for _ in chunks]
        timings["embed"] = _elapsed_ms(started)
        model_name = self._embedding_provider.model_name

        started = time.perf_counter()
        with self._session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)

            previous = session.scalar(
                select(Source).where(
                    Source.project_id == project_id,
                    Source.filename == filename,
                    Source.source_type != RULES_SOURCE_TYPE,
                    Source.superseded_at.is_(None),
                )
            )
            if previous is not None and previous.content_hash == content_hash:
                raise ValueError(
                    f"'{filename}' is identical to its current version (version {previous.version})."
                )
            now = datetime.now(timezone.utc)
            source = Source(
                id=str(uuid4()),
                project_id=project_id,
                filename=filename,
                source_type=source_type,
                content_hash=content_hash,
                storage_key="",
                mime_type=upload.content_type or "application/octet-stream",
                file_size=len(raw_content),
                created_at=now,
                version=previous.version + 1 if previous else 1,
                supersedes_id=previous.id if previous else None,
            )
            if previous is not None:
                previous.superseded_at = now
            source.storage_key = self._storage.save(project_id, source.id, raw_content)
            document = Document(
                id=str(uuid4()),
                filename=filename,
                source_type=source_type,
                content=parsed.content,
                content_hash=content_hash,
                created_at=source.created_at,
                page_count=parsed.page_count,
                document_date=parsed.document_date,
            )
            source.documents.append(document)
            document.chunks = []
            claim_count = 0
            for chunk, chunk_vector, candidates in zip(chunks, chunk_vectors, candidates_by_chunk):
                chunk_entity = Chunk(
                    id=str(uuid4()),
                    sequence=chunk.sequence,
                    content=chunk.content,
                    start_offset=chunk.start_offset,
                    end_offset=chunk.end_offset,
                    page_number=parsed.page_at(chunk.start_offset),
                    section=parsed.section_at(chunk.start_offset),
                    embedding=chunk_vector,
                    embedding_model=model_name,
                )
                chunk_entity.claims = [
                    Claim(
                        id=str(uuid4()),
                        **candidate.entity_fields(),
                        start_offset=candidate.start_offset,
                        end_offset=candidate.end_offset,
                        page_number=parsed.page_at(candidate.start_offset),
                        section=parsed.section_at(candidate.start_offset),
                        embedding=next(vectors),
                        embedding_model=model_name,
                    )
                    for candidate in candidates
                ]
                claim_count += len(candidates)
                document.chunks.append(chunk_entity)
            session.add(source)
            session.commit()
            timings["store"] = _elapsed_ms(started)
            logger.info(
                "source ingested",
                extra={
                    "project_id": project_id, "source_id": source.id, "source_type": source_type,
                    "version": source.version, "bytes": len(raw_content), "chunks": len(chunks),
                    "claims": claim_count, "timings_ms": timings,
                },
            )
            response = self._source_response(source)
            response.ingestion = IngestionStats(
                chunk_count=len(chunks), claim_count=claim_count, timings=timings,
                warnings=parsed.warnings,
            )
            return response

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

    def list_documents(
        self,
        project_id: str,
        limit: int | None = None,
        offset: int = 0,
        include_superseded: bool = False,
    ) -> list[DocumentResponse]:
        with self._session_factory() as session:
            conditions = [Source.project_id == project_id, Source.source_type != RULES_SOURCE_TYPE]
            if not include_superseded:
                conditions.append(Source.superseded_at.is_(None))
            documents = session.scalars(
                _paginate(
                    select(Document)
                    .join(Document.source)
                    .where(*conditions)
                    .order_by(Document.created_at, Document.id),
                    limit,
                    offset,
                )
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

    def list_claims(
        self, project_id: str, document_id: str, limit: int | None = None, offset: int = 0
    ) -> list[ClaimResponse]:
        with self._session_factory() as session:
            document = session.scalar(
                select(Document)
                .join(Document.source)
                .where(Document.id == document_id, Source.project_id == project_id)
            )
            if document is None:
                raise KeyError(document_id)
            claims = session.scalars(
                _paginate(
                    select(Claim)
                    .join(Claim.chunk)
                    .where(Chunk.document_id == document_id)
                    .order_by(Claim.start_offset, Claim.id),
                    limit,
                    offset,
                )
            ).all()
            return [ClaimResponse.model_validate(claim, from_attributes=True) for claim in claims]

    def analyze(self, project_id: str, provider: str = "deterministic") -> list[FindingResponse]:
        """Run an analysis synchronously and return all project findings."""
        self._validate_provider(provider)
        settings = AnalysisSettings.from_environment()
        with self._session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)
            self._check_provider_allowed(project, provider)
            run_analysis(
                session, project_id, provider, self._llm_factory, settings=settings,
                embed=self._embedding_provider.embed_many,
                embedding_model=self._embedding_provider.model_name,
            )
        return self.list_findings(project_id)

    def create_analysis_run(self, project_id: str, provider: str) -> AnalysisRunResponse:
        self._validate_provider(provider)
        AnalysisSettings.from_environment()  # reject invalid configuration before queueing
        with self._session_factory() as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)
            self._check_provider_allowed(project, provider)
            active = session.scalar(
                select(AnalysisRun)
                .where(
                    AnalysisRun.project_id == project_id,
                    AnalysisRun.status.in_(ACTIVE_RUN_STATUSES),
                )
                .order_by(AnalysisRun.created_at.desc())
            )
            if active is not None:
                if self._is_stale(active):
                    self._fail(active, "The analysis stopped reporting progress and was abandoned.")
                    session.commit()
                else:
                    raise ActiveRunError(self._analysis_run_response(active))
            now = datetime.now(timezone.utc)
            run = AnalysisRun(
                id=str(uuid4()),
                project_id=project_id,
                provider=provider,
                status="queued",
                finding_count=0,
                created_at=now,
                updated_at=now,
                phase="queued",
            )
            session.add(run)
            session.commit()
            return self._analysis_run_response(run)

    def execute_analysis_run(self, run_id: str, worker_id: str = "api") -> None:
        """Run a queued analysis, unless another worker has already claimed it."""
        if self._claim(run_id, worker_id):
            self.execute_claimed_run(run_id, worker_id)

    def execute_claimed_run(self, run_id: str, worker_id: str) -> None:
        """Execute a run this worker has claimed (status running)."""
        with self._session_factory() as session:
            run = session.get(AnalysisRun, run_id)
            log = {"run_id": run.id, "project_id": run.project_id, "provider": run.provider,
                   "worker": worker_id, "attempt": run.attempts}
            logger.info("analysis started", extra=log)
            try:
                run_analysis(
                    session, run.project_id, run.provider, self._llm_factory, run=run,
                    embed=self._embedding_provider.embed_many,
                    embedding_model=self._embedding_provider.model_name,
                )
            except AnalysisCancelled as error:
                session.rollback()
                run = session.get(AnalysisRun, run_id)
                run.status, run.phase, run.error = "cancelled", "cancelled", str(error)
                run.completed_at = run.updated_at = datetime.now(timezone.utc)
                session.commit()
                logger.info("analysis cancelled", extra=log)
                return
            except Exception as error:
                session.rollback()
                run = session.get(AnalysisRun, run_id)
                self._fail(run, str(error) or error.__class__.__name__)
                session.commit()
                logger.warning(
                    "analysis failed",
                    extra={**log, "phase": run.phase, "error_type": error.__class__.__name__,
                           "error": str(error)[:300]},
                )
                return
            run.status = "completed"
            run.phase = "completed"
            run.finding_count = len(
                session.scalars(select(Finding.id).where(Finding.project_id == run.project_id)).all()
            )
            run.completed_at = run.updated_at = datetime.now(timezone.utc)
            session.commit()
            logger.info(
                "analysis completed",
                extra={
                    **log, "claims": run.claim_count, "pairs": run.candidate_pair_count,
                    "compared": run.compared_pair_count, "cached": run.cached_pair_count,
                    "failed_pairs": run.failed_pair_count, "findings": run.finding_count,
                    "timings_ms": run.timings,
                },
            )
            self._notify_new_findings(session, run)

    def _notify_new_findings(self, session, run: AnalysisRun) -> None:
        try:
            settings = notifications.notification_settings()
        except ValueError as error:
            logger.warning("notifications misconfigured", extra={"error": str(error)})
            return
        if settings is None:
            return
        new = session.scalars(
            select(Finding).where(Finding.run_id == run.id, Finding.status == "needs_review")
        ).all()
        message = notifications.build_message(session.get(Project, run.project_id), run.id, new, settings)
        if message is not None:
            self._notify(message, settings["url"])

    def _claim(self, run_id: str, worker_id: str) -> bool:
        """Atomically move a queued run to running; False if someone else got it."""
        now = datetime.now(timezone.utc)
        with self._session_factory() as session:
            claimed = session.execute(
                update(AnalysisRun)
                .where(AnalysisRun.id == run_id, AnalysisRun.status == "queued")
                .values(status="running", started_at=now, updated_at=now, worker_id=worker_id,
                        attempts=AnalysisRun.attempts + 1, error=None)
            ).rowcount
            session.commit()
            return claimed == 1

    def claim_next_run(self, worker_id: str) -> str | None:
        """The oldest queued run, claimed for ``worker_id`` (worker mode)."""
        with self._session_factory() as session:
            candidates = session.scalars(
                select(AnalysisRun.id).where(AnalysisRun.status == "queued")
                .order_by(AnalysisRun.created_at, AnalysisRun.id).limit(5)
            ).all()
        for run_id in candidates:
            if self._claim(run_id, worker_id):
                return run_id
        return None

    def requeue_stale_runs(self, max_attempts: int = MAX_RUN_ATTEMPTS) -> int:
        """Requeue running runs whose worker stopped reporting progress (worker mode)."""
        with self._session_factory() as session:
            running = session.scalars(select(AnalysisRun).where(AnalysisRun.status == "running")).all()
            changed = 0
            for run in running:
                if not self._is_stale(run):
                    continue
                if run.cancel_requested:
                    run.status, run.phase, run.error = "cancelled", "cancelled", "Cancelled while its worker was lost."
                elif (run.attempts or 0) < max_attempts:
                    run.status, run.phase = "queued", "queued"
                    run.error = f"Worker {run.worker_id} stopped responding; the run was queued again."
                else:
                    self._fail(run, f"The run failed {run.attempts} times without completing.")
                run.updated_at = datetime.now(timezone.utc)
                changed += 1
            session.commit()
            return changed

    def cancel_analysis_run(self, project_id: str, run_id: str) -> AnalysisRunResponse:
        with self._session_factory() as session:
            run = session.scalar(
                select(AnalysisRun).where(AnalysisRun.id == run_id, AnalysisRun.project_id == project_id)
            )
            if run is None:
                raise KeyError(run_id)
            if run.status == "queued":
                run.status, run.phase, run.error = "cancelled", "cancelled", "Cancelled before it started."
                run.completed_at = run.updated_at = datetime.now(timezone.utc)
            elif run.status == "running":
                run.cancel_requested = True  # the runner stops at its next progress update
            else:
                raise ValueError(f"The run already {run.status}.")
            session.commit()
            return self._analysis_run_response(run)

    def recover_interrupted_runs(self) -> int:
        """Mark runs left queued/running by a previous process as failed.

        Background tasks do not survive a restart, so at startup every active run
        is orphaned. Assumes a single API process per database.
        """
        with self._session_factory() as session:
            runs = session.scalars(
                select(AnalysisRun).where(AnalysisRun.status.in_(ACTIVE_RUN_STATUSES))
            ).all()
            for run in runs:
                self._fail(run, "The API restarted while this analysis was running.")
            session.commit()
            return len(runs)

    def list_analysis_runs(self, project_id: str, limit: int = 20) -> list[AnalysisRunHistoryEntry]:
        """Recent runs, newest first, with the findings each created and resolved."""
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            runs = session.scalars(
                select(AnalysisRun)
                .where(AnalysisRun.project_id == project_id)
                .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id)
                .limit(limit)
            ).all()
            ids = [run.id for run in runs]
            created = dict(session.execute(
                select(Finding.run_id, func.count()).where(Finding.run_id.in_(ids)).group_by(Finding.run_id)
            ).all())
            resolved = dict(session.execute(
                select(Finding.resolved_run_id, func.count())
                .where(Finding.resolved_run_id.in_(ids))
                .group_by(Finding.resolved_run_id)
            ).all())
            return [
                AnalysisRunHistoryEntry(
                    **self._analysis_run_response(run).model_dump(),
                    new_findings=created.get(run.id, 0),
                    resolved_findings=resolved.get(run.id, 0),
                )
                for run in runs
            ]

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

    def list_findings(
        self, project_id: str, limit: int | None = None, offset: int = 0
    ) -> list[FindingResponse]:
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            findings = session.scalars(
                _paginate(
                    select(Finding)
                    .where(Finding.project_id == project_id)
                    .order_by(Finding.created_at, Finding.id),
                    limit,
                    offset,
                )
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

    def create_rule(self, project_id: str, text: str, severity: str = "HIGH") -> RuleResponse:
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            rule = create_rule(
                session, self._storage, self._embedding_provider, project_id, text, severity
            )
            session.commit()
            return self._rule_response(rule)

    def list_rules(self, project_id: str) -> list[RuleResponse]:
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            rules = session.scalars(
                select(Rule).where(Rule.project_id == project_id).order_by(Rule.created_at, Rule.id)
            ).all()
            return [self._rule_response(rule) for rule in rules]

    def update_rule(
        self, project_id: str, rule_id: str, enabled: bool | None, severity: str | None
    ) -> RuleResponse:
        with self._session_factory() as session:
            rule = self._get_rule(session, project_id, rule_id)
            if enabled is not None:
                rule.enabled = enabled
            if severity is not None:
                rule.severity = severity
            session.commit()
            return self._rule_response(rule)

    def delete_rule(self, project_id: str, rule_id: str) -> int:
        with self._session_factory() as session:
            removed = delete_rule(session, self._get_rule(session, project_id, rule_id))
            session.commit()
            return removed

    @staticmethod
    def _get_rule(session, project_id: str, rule_id: str) -> Rule:
        rule = session.scalar(select(Rule).where(Rule.id == rule_id, Rule.project_id == project_id))
        if rule is None:
            raise KeyError(rule_id)
        return rule

    @staticmethod
    def _rule_response(rule: Rule) -> RuleResponse:
        claim = rule.claim
        return RuleResponse(
            id=rule.id,
            text=rule.text,
            severity=rule.severity,
            enabled=rule.enabled,
            created_at=rule.created_at,
            value=claim.value,
            bound=claim.bound,
            dimension=claim.dimension,
            normalized_value=claim.normalized_value,
            unit=claim.unit,
            key_terms=claim.key_terms,
        )

    def source_changes(self, project_id: str, source_id: str) -> SourceChangesResponse:
        """Claims changed, added, and removed compared with the previous version."""
        with self._session_factory() as session:
            source = session.scalar(
                select(Source).where(Source.id == source_id, Source.project_id == project_id)
            )
            if source is None:
                raise KeyError(source_id)
            previous = session.get(Source, source.supersedes_id) if source.supersedes_id else None
            diff = diff_claims(
                self._source_claims(session, previous) if previous else [],
                self._source_claims(session, source),
            )
            return SourceChangesResponse(
                source_id=source.id,
                filename=source.filename,
                version=source.version,
                previous_source_id=previous.id if previous else None,
                previous_version=previous.version if previous else None,
                **diff,
            )

    @staticmethod
    def _source_claims(session, source: Source) -> list[Claim]:
        return session.scalars(
            select(Claim)
            .join(Claim.chunk)
            .join(Chunk.document)
            .where(Document.source_id == source.id)
            .order_by(Claim.start_offset)
        ).all()

    def report(self, project_id: str, report_format: str, statuses: set[str] | None = None) -> str:
        """Build an audit report; ``statuses`` limits which findings are included."""
        project = self.get_project(project_id)
        data = report_data(
            project,
            self.list_documents(project_id),
            self.list_rules(project_id),
            self.finding_groups(project_id),
            self.list_findings(project_id),
            statuses,
            self.evidence_checks(project_id),
        )
        return build_report(data, report_format)

    def quality(self, project_id: str | None = None) -> dict:
        """Precision from reviewer decisions, for one project or across all projects."""
        with self._session_factory() as session:
            statement = select(Finding)
            if project_id is not None:
                if session.get(Project, project_id) is None:
                    raise KeyError(project_id)
                statement = statement.where(Finding.project_id == project_id)
            return quality_report(session.scalars(statement).all())

    def evidence_checks(
        self, project_id: str, include_supported: bool = False
    ) -> list[EvidenceCheckResponse]:
        """Capability claims checked against other sources; unsupported ones by default."""
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            statement = select(EvidenceCheck).where(EvidenceCheck.project_id == project_id)
            if not include_supported:
                statement = statement.where(EvidenceCheck.verdict != "supported")
            checks = session.scalars(
                statement.order_by(EvidenceCheck.verdict, EvidenceCheck.confidence.desc(), EvidenceCheck.id)
            ).all()
            return [self._evidence_response(check) for check in checks]

    def update_evidence_check_status(
        self, project_id: str, check_id: str, status: str
    ) -> EvidenceCheckResponse:
        with self._session_factory() as session:
            check = session.scalar(
                select(EvidenceCheck).where(
                    EvidenceCheck.id == check_id, EvidenceCheck.project_id == project_id
                )
            )
            if check is None:
                raise KeyError(check_id)
            check.status = status
            session.commit()
            return self._evidence_response(check)

    @staticmethod
    def _evidence_response(check: EvidenceCheck) -> EvidenceCheckResponse:
        return EvidenceCheckResponse(
            id=check.id,
            verdict=check.verdict,
            confidence=check.confidence,
            explanation=check.explanation,
            status=check.status,
            model=check.model,
            run_id=check.run_id,
            created_at=check.created_at,
            claim=IngestionService._finding_claim_response(check.claim),
            searched=check.evidence or [],
            cited_excerpt=check.cited_excerpt,
        )

    def finding_groups(self, project_id: str) -> list[FindingGroupResponse]:
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            findings = session.scalars(select(Finding).where(Finding.project_id == project_id)).all()
            return [FindingGroupResponse(**group) for group in group_findings(findings)]

    def update_group_status(
        self, project_id: str, group_id: str, status: str
    ) -> FindingGroupResponse:
        """Set the status of every finding in an issue group."""
        with self._session_factory() as session:
            if session.get(Project, project_id) is None:
                raise KeyError(project_id)
            findings = session.scalars(select(Finding).where(Finding.project_id == project_id)).all()
            group = next((g for g in group_findings(findings) if g["id"] == group_id), None)
            if group is None:
                raise KeyError(group_id)
            members = set(group["finding_ids"])
            for finding in findings:
                if finding.id in members:
                    finding.status = status
            session.commit()
            updated = next(g for g in group_findings(findings) if g["id"] == group_id)
            return FindingGroupResponse(**updated)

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
                .where(
                    Source.project_id == project_id,
                    Source.superseded_at.is_(None),
                    Source.source_type != RULES_SOURCE_TYPE,
                )
            ).all()
            # Chunks embedded with another model (e.g. before switching provider) cannot be compared.
            chunks = [chunk for chunk in chunks if chunk.embedding and len(chunk.embedding) == len(query_embedding)]
            results = [
                {
                    "id": chunk.id,
                    "document_id": chunk.document_id,
                    "sequence": chunk.sequence,
                    "content": chunk.content,
                    "start_offset": chunk.start_offset,
                    "end_offset": chunk.end_offset,
                    "page_number": chunk.page_number,
                    "section": chunk.section,
                    "score": cosine_similarity(query_embedding, chunk.embedding or []),
                    "filename": chunk.document.filename,
                }
                for chunk in chunks
            ]
            return sorted(results, key=lambda result: result["score"], reverse=True)[:limit]

    @staticmethod
    def _validate_provider(provider: str) -> None:
        if provider not in PROVIDERS:
            raise ValueError("provider must be 'deterministic', 'azure', or 'ollama'.")

    @staticmethod
    def _is_stale(run: AnalysisRun) -> bool:
        """A run that has not reported progress for longer than the analysis timeout.

        In worker mode a queued run is waiting for a free worker, not stale.
        """
        if run.status == "queued" and run_execution() == "worker":
            return False
        timeout = AnalysisSettings.from_environment().timeout_seconds
        last_seen = run.updated_at or run.created_at
        if last_seen.tzinfo is None:  # SQLite returns naive datetimes
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - last_seen > timedelta(seconds=timeout + 60)

    @staticmethod
    def _fail(run: AnalysisRun, message: str) -> None:
        run.status = "failed"
        run.error = message
        run.completed_at = run.updated_at = datetime.now(timezone.utc)

    @staticmethod
    def _project_response(project: Project) -> ProjectResponse:
        return ProjectResponse(
            id=project.id,
            name=project.name,
            created_at=project.created_at,
            allow_external_llm=bool(project.allow_external_llm),
        )

    @staticmethod
    def _analysis_run_response(run: AnalysisRun) -> AnalysisRunResponse:
        return AnalysisRunResponse.model_validate(run, from_attributes=True)

    @staticmethod
    def _document_response(document: Document) -> DocumentResponse:
        source = document.source
        return DocumentResponse(
            id=document.id,
            filename=document.filename,
            source_type=document.source_type,
            content=document.content,
            content_hash=document.content_hash,
            created_at=document.created_at,
            page_count=document.page_count,
            document_date=document.document_date,
            source_id=source.id,
            version=source.version or 1,
            superseded=source.superseded_at is not None,
        )

    @staticmethod
    def _finding_response(finding: Finding) -> FindingResponse:
        return FindingResponse(
            id=finding.id,
            finding_type=finding.finding_type,
            severity=finding.severity,
            confidence=finding.confidence,
            explanation=finding.explanation,
            recommendation=finding.recommendation
            or recommend_for_pair(finding.finding_type, finding.claim_a, finding.claim_b),
            resolution_note=finding.resolution_note,
            detector=detector_of(finding),
            run_id=finding.run_id,
            resolved_run_id=finding.resolved_run_id,
            outdated=any(
                claim.chunk.document.source.superseded_at is not None
                for claim in (finding.claim_a, finding.claim_b)
            ),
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
            "section": claim.section,
            "unit": claim.unit,
            "normalized_value": claim.normalized_value,
            "value_kind": claim.value_kind,
            "dimension": claim.dimension,
            "bound": claim.bound,
            "key_terms": claim.key_terms,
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
            version=source.version or 1,
            supersedes_id=source.supersedes_id,
            documents=[cls._document_response(document) for document in source.documents],
        )


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _paginate(statement, limit: int | None, offset: int):
    if limit is not None and not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000.")
    if offset < 0:
        raise ValueError("offset must not be negative.")
    statement = statement.offset(offset)
    return statement.limit(limit) if limit is not None else statement


def _assign_to_chunks(candidates, chunks) -> list[list]:
    """Attach each document-level claim to the first chunk that contains it.

    A sentence spanning a chunk boundary goes to the chunk where it starts.
    """
    assigned: list[list] = [[] for _ in chunks]
    for candidate in candidates:
        containing = next(
            (
                index
                for index, chunk in enumerate(chunks)
                if chunk.start_offset <= candidate.start_offset
                and candidate.end_offset <= chunk.end_offset
            ),
            None,
        )
        if containing is None:
            containing = next(
                (
                    index
                    for index, chunk in reversed(list(enumerate(chunks)))
                    if chunk.start_offset <= candidate.start_offset
                ),
                0,
            )
        if chunks:
            assigned[containing].append(candidate)
    return assigned

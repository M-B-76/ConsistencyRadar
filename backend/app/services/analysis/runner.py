"""Execute an analysis over a project's claims, reporting progress as it goes.

Phases:

1. ``loading_claims``      read the project's claims
2. ``deterministic``       rule-based comparison of normalized claims
   ``compliance``          check claims against the project's enabled rules
3. ``retrieval``           (LLM providers) find semantically similar claim pairs
4. ``semantic``            (LLM providers) ask the model about each pair
5. ``saving_findings``     persist new findings

Deterministic conflicts become findings directly; the LLM is only asked about
similar pairs the rules did not already flag (no need to ask a model whether
30 days differs from 90 days). LLM decisions are stored in ``PairComparison``
so a re-run, or a run resumed after a timeout, skips pairs that were already
compared with the same model.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import os
import time
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.http_errors import timeout_from_environment
from app.models.entities import (
    AnalysisRun, Chunk, Claim, Document, EvidenceCheck, Finding, PairComparison, Rule, Source,
)
from app.services.analysis.evidence_check import check_claim, is_checkable, nearest_excerpts
from app.services.analysis.candidates import retrieve_candidate_pairs
from app.services.analysis.comparator import compare_claims, different_scopes, rules_can_decide
from app.services.analysis.semantic import compare_with_llm
from app.services.claims.llm_extractor import extract_statements, statement_fields
from app.services.findings.recommendations import recommend_for_pair
from app.services.rules.checker import find_violations
from app.services.rules.store import RULES_SOURCE_TYPE
from app.services.llm.provider import LLMProvider

PROVIDERS = ("deterministic", "azure", "ollama")


class AnalysisCancelled(RuntimeError):
    """Someone asked to cancel the run; work done so far is kept."""


class AnalysisTimeout(RuntimeError):
    """The run exceeded ANALYSIS_TIMEOUT_SECONDS; completed work was saved."""


@dataclass
class AnalysisSettings:
    similarity_threshold: float = 0.35
    max_pairs: int = 500
    neighbors: int = 0
    timeout_seconds: float = 1800.0
    llm_claim_extraction: bool = True
    evidence_check: bool = True

    @classmethod
    def from_environment(cls) -> "AnalysisSettings":
        settings = cls(
            similarity_threshold=float(os.getenv("CLAIM_SIMILARITY_THRESHOLD", "0.35")),
            max_pairs=int(os.getenv("ANALYSIS_MAX_PAIRS", "500")),
            neighbors=int(os.getenv("CLAIM_NEIGHBORS", "0")),
            timeout_seconds=timeout_from_environment("ANALYSIS_TIMEOUT_SECONDS", 1800.0),
            llm_claim_extraction=os.getenv("LLM_CLAIM_EXTRACTION", "true").lower()
            not in {"0", "false", "no", "off"},
            evidence_check=os.getenv("UNSUPPORTED_CLAIM_CHECK", "true").lower()
            not in {"0", "false", "no", "off"},
        )
        if settings.max_pairs < 1:
            raise ValueError("ANALYSIS_MAX_PAIRS must be positive.")
        return settings


@dataclass
class _Progress:
    """Writes progress onto the run row (if any) and commits it with the work.

    Commits are throttled to one per ``commit_interval`` seconds: a SQLite commit
    costs ~10 ms, which would dominate runs over cached or fast comparisons.
    Phase changes always commit, so at most one interval of work is lost.
    """

    session: Session
    run: AnalysisRun | None
    commit_interval: float = 1.0
    timings: dict[str, float] = field(default_factory=dict)
    _phase_started: float = 0.0
    _phase: str | None = None
    _last_commit: float = 0.0

    def phase(self, name: str, total: int | None = None) -> None:
        """Start a phase; ``total`` starts a new progress counter for countable phases."""
        self._close_phase()
        self._phase, self._phase_started = name, time.perf_counter()
        if total is None:
            self.update(force=True, phase=name)
        else:
            self.update(force=True, phase=name, progress_current=0, progress_total=total)

    def update(self, force: bool = False, **fields) -> None:
        if self.run is None:
            return
        for name, value in fields.items():
            setattr(self.run, name, value)
        now = time.monotonic()
        if force or now - self._last_commit >= self.commit_interval:
            self.run.updated_at = datetime.now(timezone.utc)
            self.run.timings = dict(self.timings)
            self.session.commit()
            self._last_commit = now
            cancelled = self.session.scalar(
                select(AnalysisRun.cancel_requested).where(AnalysisRun.id == self.run.id)
            )
            if cancelled:
                raise AnalysisCancelled("The analysis was cancelled; completed comparisons were kept.")

    def finish(self) -> None:
        self._close_phase()
        self.update(force=True)

    def _close_phase(self) -> None:
        if self._phase is not None:
            elapsed = (time.perf_counter() - self._phase_started) * 1000
            self.timings[self._phase] = round(elapsed, 1)
            self._phase = None


def run_analysis(
    session: Session,
    project_id: str,
    provider: str,
    llm_factory: Callable[[str], LLMProvider],
    run: AnalysisRun | None = None,
    settings: AnalysisSettings | None = None,
    embed: Callable[[list[str]], list[list[float]]] | None = None,
    embedding_model: str | None = None,
) -> None:
    """Analyze a project and store new findings. Raises on failure."""
    settings = settings or AnalysisSettings.from_environment()
    deadline = time.monotonic() + settings.timeout_seconds
    progress = _Progress(session, run)
    llm = llm_factory(provider) if provider != "deterministic" else None

    if llm is not None and settings.llm_claim_extraction and embed is not None:
        _extract_statements(session, project_id, llm, embed, embedding_model, progress, deadline)

    progress.phase("loading_claims")
    claims = session.scalars(
        select(Claim)
        .join(Claim.chunk)
        .join(Chunk.document)
        .join(Document.source)
        .where(
            Source.project_id == project_id,
            Source.source_type != RULES_SOURCE_TYPE,
            Source.superseded_at.is_(None),
        )
        .order_by(Claim.start_offset)
    ).all()
    progress.update(claim_count=len(claims))

    progress.phase("deterministic")
    conflicts = compare_claims(claims)

    rules = session.scalars(
        select(Rule).where(Rule.project_id == project_id, Rule.enabled.is_(True))
    ).all()
    if rules:
        progress.phase("compliance", total=len(rules))
        for index, rule in enumerate(rules, start=1):
            conflicts.extend(find_violations(rule.claim, rule.severity, claims))
            progress.update(progress_current=index)

    timed_out = False
    if llm is not None:
        model = getattr(llm, "model_name", "") or provider

        progress.phase("retrieval")
        candidates = retrieve_candidate_pairs(
            claims,
            threshold=settings.similarity_threshold,
            max_pairs=settings.max_pairs + 1,
            neighbors=settings.neighbors,
        )
        limit_reached = len(candidates) > settings.max_pairs
        already_flagged = {frozenset((c.claim_a.id, c.claim_b.id)) for c in conflicts}
        pairs = {
            _ordered(pair.first, pair.second)
            for pair in candidates[: settings.max_pairs]
            if frozenset((pair.first.id, pair.second.id)) not in already_flagged
            # Pairs the rules can evaluate were decided above, conflict or not.
            and not rules_can_decide(pair.first, pair.second)
            # Different environments may legitimately differ.
            and not different_scopes(pair.first, pair.second)
        }
        ordered_pairs = sorted(pairs, key=lambda pair: (pair[0].id, pair[1].id))
        progress.update(candidate_pair_count=len(ordered_pairs), pair_limit_reached=limit_reached)

        cached = {
            (row.claim_a_id, row.claim_b_id): row
            for row in session.scalars(
                select(PairComparison).where(
                    PairComparison.project_id == project_id,
                    PairComparison.provider == provider,
                    PairComparison.model == model,
                )
            )
        }

        progress.phase("semantic", total=len(ordered_pairs))
        conflicts = list(conflicts)
        compared = cached_count = failed = 0
        request_times: list[float] = []
        for index, (first, second) in enumerate(ordered_pairs, start=1):
            decision = cached.get((first.id, second.id))
            if decision is not None:
                cached_count += 1
            else:
                if time.monotonic() > deadline:
                    timed_out = True
                    break
                started = time.perf_counter()
                try:
                    result = compare_with_llm(first, second, llm)
                except ValueError:
                    # One malformed model answer should not discard the whole run.
                    failed += 1
                    progress.update(progress_current=index, failed_pair_count=failed)
                    continue
                request_times.append((time.perf_counter() - started) * 1000)
                compared += 1
                decision = PairComparison(
                    id=str(uuid4()),
                    project_id=project_id,
                    claim_a_id=first.id,
                    claim_b_id=second.id,
                    provider=provider,
                    model=model,
                    relationship_type=result.relationship,
                    severity=result.severity,
                    confidence=result.confidence,
                    explanation=result.explanation,
                    created_at=datetime.now(timezone.utc),
                )
                session.add(decision)
            if decision.relationship_type != "unrelated":
                conflicts.append(
                    SimpleNamespace(
                        claim_a=first,
                        claim_b=second,
                        severity=decision.severity,
                        confidence=decision.confidence,
                        explanation=decision.explanation,
                        relationship=decision.relationship_type,
                        detector=f"llm:{provider}:{model}",
                    )
                )
            if request_times:
                progress.timings["llm_request_mean"] = round(sum(request_times) / len(request_times), 1)
                progress.timings["llm_request_max"] = round(max(request_times), 1)
            progress.update(
                progress_current=index,
                compared_pair_count=compared,
                cached_pair_count=cached_count,
                failed_pair_count=failed,
            )

        if failed and not compared and not cached_count:
            progress.finish()
            raise RuntimeError(
                f"The model '{model}' returned invalid JSON for all {failed} compared pairs. "
                "Check that the configured model follows JSON instructions."
            )

    if llm is not None and settings.evidence_check and not timed_out:
        _check_evidence(session, project_id, claims, llm, run, progress, deadline)

    progress.phase("saving_findings")
    run_id = run.id if run is not None else None
    _retire_outdated_findings(session, project_id, run_id)
    _save_findings(session, project_id, conflicts, run_id)
    progress.finish()

    if timed_out:
        raise AnalysisTimeout(
            f"Analysis exceeded ANALYSIS_TIMEOUT_SECONDS ({settings.timeout_seconds:g}s) after "
            f"{run.progress_current if run else '?'} of {run.progress_total if run else '?'} pairs. "
            "Findings and comparisons so far were saved; start the analysis again to continue."
        )


def _check_evidence(session, project_id, claims, llm, run, progress, deadline) -> None:
    """Record whether capability/performance claims are backed by other sources."""
    model = getattr(llm, "model_name", "") or "llm"
    checked = set(session.scalars(
        select(EvidenceCheck.claim_id).where(EvidenceCheck.project_id == project_id, EvidenceCheck.model == model)
    ))
    targets = [claim for claim in claims if claim.id not in checked and is_checkable(claim)]
    if not targets:
        return
    chunks = session.scalars(
        select(Chunk)
        .join(Chunk.document)
        .join(Document.source)
        .where(
            Source.project_id == project_id,
            Source.source_type != RULES_SOURCE_TYPE,
            Source.superseded_at.is_(None),
        )
    ).all()
    progress.phase("evidence_check", total=len(targets))
    for index, claim in enumerate(targets, start=1):
        if time.monotonic() > deadline:
            break  # the remaining claims are checked by the next run
        excerpts = nearest_excerpts(claim, chunks)
        if not excerpts:
            progress.update(progress_current=index)
            continue  # nothing else in the project to compare with
        try:
            result = check_claim(claim, excerpts, llm)
        except ValueError:
            progress.update(progress_current=index)
            continue
        session.add(
            EvidenceCheck(
                id=str(uuid4()),
                project_id=project_id,
                claim_id=claim.id,
                run_id=run.id if run is not None else None,
                model=model,
                verdict=result.verdict,
                confidence=result.confidence,
                explanation=result.explanation,
                evidence=result.excerpts,
                cited_excerpt=result.cited,
                status="resolved" if result.verdict == "supported" else "needs_review",
                created_at=datetime.now(timezone.utc),
            )
        )
        progress.update(progress_current=index)
    session.commit()


def _extract_statements(session, project_id, llm, embed, embedding_model, progress, deadline) -> None:
    """Add LLM-extracted statements for chunks this model has not processed yet."""
    model = getattr(llm, "model_name", "") or "llm"
    chunks = session.scalars(
        select(Chunk)
        .join(Chunk.document)
        .join(Document.source)
        .where(
            Source.project_id == project_id,
            Source.source_type != RULES_SOURCE_TYPE,
            Source.superseded_at.is_(None),
            (Chunk.llm_extraction_model.is_(None)) | (Chunk.llm_extraction_model != model),
        )
        .order_by(Chunk.document_id, Chunk.sequence)
    ).all()
    if not chunks:
        return
    progress.phase("semantic_extraction", total=len(chunks))
    rejected = 0
    processed: list[Chunk] = []
    pending: list[tuple[Chunk, object]] = []  # (chunk, statement) to add
    # Absolute spans already claimed per document: chunks overlap, so a sentence
    # may already be a claim, or be proposed again by the neighbouring chunk.
    taken: dict[str, list[tuple[int, int]]] = {}
    for index, chunk in enumerate(chunks, start=1):
        if time.monotonic() > deadline:
            raise AnalysisTimeout(
                f"Analysis exceeded ANALYSIS_TIMEOUT_SECONDS while extracting claims "
                f"({index - 1} of {len(chunks)} chunks done). Start the analysis again to continue."
            )
        try:
            statements, dropped = extract_statements(chunk.content, llm)
        except ValueError:
            rejected += 1  # malformed answer: leave the chunk for a later run
            progress.update(progress_current=index)
            continue
        rejected += dropped
        spans = taken.setdefault(chunk.document_id, [
            (claim.start_offset, claim.end_offset)
            for sibling in chunk.document.chunks
            for claim in sibling.claims
        ])
        for statement in statements:
            start = chunk.start_offset + statement.start_offset
            end = chunk.start_offset + statement.end_offset
            if not any(start < other_end and other_start < end for other_start, other_end in spans):
                spans.append((start, end))
                pending.append((chunk, statement))
        processed.append(chunk)
        progress.update(progress_current=index)

    # One embedding request for all new statements: alternating chat and
    # embedding models on a small GPU forces slow model swaps.
    vectors = embed([statement.text for _chunk, statement in pending]) if pending else []
    for (chunk, statement), vector in zip(pending, vectors):
        chunk.claims.append(
            Claim(
                id=str(uuid4()),
                **statement_fields(statement),
                start_offset=chunk.start_offset + statement.start_offset,
                end_offset=chunk.start_offset + statement.end_offset,
                page_number=chunk.page_number,
                section=chunk.section,
                embedding=vector,
                embedding_model=embedding_model,
            )
        )
    for chunk in processed:
        chunk.llm_extraction_model = model
    progress.timings["llm_claims_added"] = len(pending)
    progress.timings["llm_claims_rejected"] = rejected
    session.commit()


def _ordered(first: Claim, second: Claim) -> tuple[Claim, Claim]:
    return (first, second) if first.id <= second.id else (second, first)


def _retire_outdated_findings(session: Session, project_id: str, run_id: str | None = None) -> None:
    """Resolve open findings whose evidence comes from a replaced source version."""
    open_findings = session.scalars(
        select(Finding).where(Finding.project_id == project_id, Finding.status == "needs_review")
    )
    for finding in open_findings:
        for claim in (finding.claim_a, finding.claim_b):
            source = claim.chunk.document.source
            if source.superseded_at is not None:
                finding.status = "resolved"
                finding.resolved_run_id = run_id
                finding.resolution_note = (
                    f"Resolved automatically: '{source.filename}' version {source.version} "
                    "was replaced by a newer version."
                )
                break


def _save_findings(session: Session, project_id: str, conflicts, run_id: str | None = None) -> None:
    existing = {
        frozenset((finding.claim_a_id, finding.claim_b_id))
        for finding in session.scalars(select(Finding).where(Finding.project_id == project_id))
    }
    for conflict in conflicts:
        key = frozenset((conflict.claim_a.id, conflict.claim_b.id))
        if key in existing:
            continue
        existing.add(key)
        finding_type = getattr(conflict, "finding_type", "contradiction")
        session.add(
            Finding(
                id=str(uuid4()),
                project_id=project_id,
                claim_a_id=conflict.claim_a.id,
                claim_b_id=conflict.claim_b.id,
                finding_type=finding_type,
                severity=conflict.severity,
                confidence=conflict.confidence,
                explanation=conflict.explanation,
                detector=getattr(conflict, "detector", "deterministic"),
                run_id=run_id,
                recommendation=recommend_for_pair(
                    finding_type,
                    conflict.claim_a,
                    conflict.claim_b,
                    getattr(conflict, "relationship", None),
                ),
                status="needs_review",
                created_at=datetime.now(timezone.utc),
            )
        )
    session.commit()

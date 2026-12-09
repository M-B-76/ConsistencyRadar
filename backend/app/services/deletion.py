"""Permanently delete sources and projects, with everything derived from them.

Deleting a source removes its documents, chunks, claims, the findings and
cached model decisions that involve those claims, any rule stored in it, and
the original file. Deleting a project removes all of its sources, rules,
findings, and analysis runs.
"""

from __future__ import annotations

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.models.entities import (
    AnalysisRun, Chunk, Claim, Document, EvidenceCheck, Finding, PairComparison, Project, ProjectMember,
    Rule, Source,
)
from app.services.storage.local import LocalSourceStorage


def delete_sources(session: Session, storage: LocalSourceStorage, source_ids: list[str]) -> dict:
    """Delete sources and their derived data; returns counts of what was removed."""
    if not source_ids:
        return {"sources": 0, "claims": 0, "findings": 0}
    document_ids = select(Document.id).where(Document.source_id.in_(source_ids))
    chunk_ids = select(Chunk.id).where(Chunk.document_id.in_(document_ids))
    claim_ids = list(session.scalars(select(Claim.id).where(Claim.chunk_id.in_(chunk_ids))))
    storage_keys = list(session.scalars(select(Source.storage_key).where(Source.id.in_(source_ids))))

    findings = session.execute(
        delete(Finding).where(or_(Finding.claim_a_id.in_(claim_ids), Finding.claim_b_id.in_(claim_ids)))
    ).rowcount
    session.execute(
        delete(PairComparison).where(
            or_(PairComparison.claim_a_id.in_(claim_ids), PairComparison.claim_b_id.in_(claim_ids))
        )
    )
    session.execute(delete(EvidenceCheck).where(EvidenceCheck.claim_id.in_(claim_ids)))
    session.execute(delete(Rule).where(Rule.claim_id.in_(claim_ids)))
    session.execute(delete(Claim).where(Claim.id.in_(claim_ids)))
    session.execute(delete(Chunk).where(Chunk.document_id.in_(document_ids)))
    session.execute(delete(Document).where(Document.source_id.in_(source_ids)))
    removed = session.execute(delete(Source).where(Source.id.in_(source_ids))).rowcount
    session.flush()
    # Files last: if the transaction fails before this point, nothing is lost.
    for key in storage_keys:
        if key:
            storage.delete(key)
    return {"sources": removed, "claims": len(claim_ids), "findings": findings}


def delete_source(
    session: Session, storage: LocalSourceStorage, source: Source, all_versions: bool
) -> dict:
    """Delete one source version, or every version of the same file.

    Deleting the current version of a file makes the version it replaced
    current again, so the document is not silently dropped from analysis.
    """
    if all_versions:
        ids = list(session.scalars(
            select(Source.id).where(
                Source.project_id == source.project_id,
                Source.filename == source.filename,
                Source.source_type == source.source_type,
            )
        ))
    else:
        ids = [source.id]
        if source.superseded_at is None and source.supersedes_id:
            previous = session.get(Source, source.supersedes_id)
            if previous is not None:
                previous.superseded_at = None
        for newer in session.scalars(select(Source).where(Source.supersedes_id == source.id)):
            newer.supersedes_id = source.supersedes_id  # keep the version chain connected
    return delete_sources(session, storage, ids)


def delete_project(session: Session, storage: LocalSourceStorage, project: Project) -> dict:
    source_ids = list(session.scalars(select(Source.id).where(Source.project_id == project.id)))
    counts = delete_sources(session, storage, source_ids)
    # Anything left that references the project (e.g. findings without claims).
    session.execute(delete(Finding).where(Finding.project_id == project.id))
    session.execute(delete(PairComparison).where(PairComparison.project_id == project.id))
    session.execute(delete(Rule).where(Rule.project_id == project.id))
    session.execute(delete(EvidenceCheck).where(EvidenceCheck.project_id == project.id))
    session.execute(delete(AnalysisRun).where(AnalysisRun.project_id == project.id))
    session.execute(delete(ProjectMember).where(ProjectMember.project_id == project.id))
    session.execute(delete(Project).where(Project.id == project.id))
    storage.delete_project(project.id)
    return counts

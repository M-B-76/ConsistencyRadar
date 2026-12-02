"""Persist compliance rules.

Each project keeps its rules in one synthetic source of type ``rules`` whose
document text is the list of rules. Every rule becomes a chunk with exactly
one claim, so a compliance finding links a rule claim to a violating claim
with the same evidence model (text, offsets, download URL) as any finding.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Chunk, Claim, Document, Finding, Rule, Source
from app.services.claims.extractor import parse_sentence
from app.services.embeddings.provider import EmbeddingProvider
from app.services.storage.local import LocalSourceStorage

RULES_SOURCE_TYPE = "rules"
RULES_FILENAME = "compliance-rules.txt"


class InvalidRule(ValueError):
    """The rule text has no value that can be checked deterministically."""


def create_rule(
    session: Session,
    storage: LocalSourceStorage,
    embeddings: EmbeddingProvider,
    project_id: str,
    text: str,
    severity: str,
) -> Rule:
    text = " ".join(text.split())
    candidate = parse_sentence(text)
    if candidate is None or not candidate.key_terms:
        raise InvalidRule(
            "Could not find a checkable value in this rule. Write it as one statement with "
            "a value, e.g. 'Passwords must be at least 12 characters' or "
            "'Audit logs must be retained for at most 1 year'."
        )

    source = _rules_source(session, storage, project_id)
    document = source.documents[0]
    separator = "\n" if document.content else ""
    start = len(document.content) + len(separator)
    document.content = document.content + separator + text
    chunk = Chunk(
        id=str(uuid4()),
        sequence=len(document.chunks),
        content=text,
        start_offset=start,
        end_offset=start + len(text),
        embedding=embeddings.embed(text),
        embedding_model=embeddings.model_name,
    )
    claim = Claim(
        id=str(uuid4()),
        **{**candidate.entity_fields(), "category": "requirement", "confidence": 1.0},
        start_offset=start,
        end_offset=start + len(text),
        embedding=chunk.embedding,
        embedding_model=chunk.embedding_model,
    )
    chunk.claims = [claim]
    document.chunks.append(chunk)
    _store_content(storage, source, document)

    rule = Rule(
        id=str(uuid4()),
        project_id=project_id,
        claim=claim,
        text=text,
        severity=severity,
        enabled=True,
        created_at=datetime.now(timezone.utc),
    )
    session.add(rule)
    session.flush()
    return rule


def delete_rule(session: Session, rule: Rule) -> int:
    """Delete a rule and the findings it produced; returns the number of findings removed."""
    findings = session.scalars(
        select(Finding).where(
            Finding.project_id == rule.project_id,
            Finding.finding_type == "compliance_violation",
            Finding.claim_a_id == rule.claim_id,
        )
    ).all()
    for finding in findings:
        session.delete(finding)
    session.delete(rule)
    return len(findings)


def _rules_source(session: Session, storage: LocalSourceStorage, project_id: str) -> Source:
    source = session.scalar(
        select(Source).where(Source.project_id == project_id, Source.source_type == RULES_SOURCE_TYPE)
    )
    if source is not None:
        return source
    now = datetime.now(timezone.utc)
    source = Source(
        id=str(uuid4()),
        project_id=project_id,
        filename=RULES_FILENAME,
        source_type=RULES_SOURCE_TYPE,
        content_hash=sha256(b"").hexdigest(),
        storage_key="",
        mime_type="text/plain",
        file_size=0,
        created_at=now,
    )
    source.documents.append(
        Document(
            id=str(uuid4()),
            filename=RULES_FILENAME,
            source_type=RULES_SOURCE_TYPE,
            content="",
            content_hash=source.content_hash,
            created_at=now,
        )
    )
    source.documents[0].chunks = []
    session.add(source)
    return source


def _store_content(storage: LocalSourceStorage, source: Source, document: Document) -> None:
    raw = document.content.encode("utf-8")
    source.storage_key = storage.save(source.project_id, source.id, raw)
    source.file_size = len(raw)
    source.content_hash = document.content_hash = sha256(raw).hexdigest()

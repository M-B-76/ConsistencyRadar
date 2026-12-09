"""API and domain schemas for the ingestion slice."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    created_at: datetime
    allow_external_llm: bool = False


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    allow_external_llm: bool | None = None


class DocumentResponse(BaseModel):
    id: str
    filename: str
    source_type: str
    content: str
    content_hash: str
    created_at: datetime
    page_count: int | None = None
    document_date: str | None = None
    source_id: str | None = None
    version: int = 1
    superseded: bool = False


class ChunkResponse(BaseModel):
    id: str
    document_id: str
    sequence: int
    content: str
    start_offset: int
    end_offset: int
    page_number: int | None = None
    section: str | None = None


class SearchResultResponse(ChunkResponse):
    score: float
    filename: str


class ClaimResponse(BaseModel):
    id: str
    chunk_id: str
    text: str
    category: str
    subject: str
    predicate: str
    value: str
    start_offset: int
    end_offset: int
    confidence: float
    page_number: int | None = None
    section: str | None = None
    unit: str | None = None
    normalized_value: str | None = None
    value_kind: str | None = None
    dimension: str | None = None
    bound: str | None = None
    key_terms: list[str] | None = None


class FindingClaimResponse(BaseModel):
    id: str
    text: str
    category: str
    subject: str
    predicate: str
    value: str
    start_offset: int
    end_offset: int
    confidence: float
    page_number: int | None = None
    section: str | None = None
    unit: str | None = None
    normalized_value: str | None = None
    value_kind: str | None = None
    dimension: str | None = None
    bound: str | None = None
    key_terms: list[str] | None = None
    source_id: str
    document_id: str
    filename: str
    source_type: str
    download_url: str


class FindingResponse(BaseModel):
    id: str
    finding_type: str
    severity: str
    confidence: float
    explanation: str
    recommendation: str | None = None
    resolution_note: str | None = None
    detector: str | None = None
    run_id: str | None = None
    resolved_run_id: str | None = None
    outdated: bool = False
    """True when either claim comes from a source version that was replaced."""
    status: str
    created_at: datetime
    claim_a: FindingClaimResponse
    claim_b: FindingClaimResponse


class FindingStatusUpdate(BaseModel):
    status: str = Field(pattern="^(confirmed|needs_review|dismissed|resolved)$")


class IssueClaim(BaseModel):
    id: str
    text: str
    filename: str
    page_number: int | None = None
    section: str | None = None


class IssueValueGroup(BaseModel):
    label: str
    claim_count: int
    filenames: list[str]
    claims: list[IssueClaim]
    includes_rule: bool = False


class FindingGroupResponse(BaseModel):
    """Findings that share claims, summarized as one reviewable issue."""

    id: str
    title: str
    severity: str
    status: str
    status_counts: dict[str, int]
    finding_count: int
    claim_count: int
    finding_types: list[str]
    max_confidence: float
    values: list[IssueValueGroup]
    recommendation: str
    finding_ids: list[str]
    resolution_note: str | None = None


_SEVERITY_PATTERN = "^(CRITICAL|HIGH|MEDIUM|LOW|INFO)$"


class RuleCreate(BaseModel):
    text: str = Field(min_length=3, max_length=500)
    severity: str = Field(default="HIGH", pattern=_SEVERITY_PATTERN)


class RuleUpdate(BaseModel):
    enabled: bool | None = None
    severity: str | None = Field(default=None, pattern=_SEVERITY_PATTERN)


class RuleResponse(BaseModel):
    id: str
    text: str
    severity: str
    enabled: bool
    created_at: datetime
    value: str
    bound: str | None = None
    dimension: str | None = None
    normalized_value: str | None = None
    unit: str | None = None
    key_terms: list[str] | None = None


class ClaimChange(BaseModel):
    claim_id: str
    text: str
    value: str
    page_number: int | None = None
    section: str | None = None


class ChangedClaim(BaseModel):
    before: ClaimChange
    after: ClaimChange


class SourceChangesResponse(BaseModel):
    source_id: str
    filename: str
    version: int
    previous_source_id: str | None = None
    previous_version: int | None = None
    changed: list[ChangedClaim]
    added: list[ClaimChange]
    removed: list[ClaimChange]
    unchanged_count: int


class EvidenceCheckResponse(BaseModel):
    id: str
    verdict: str
    confidence: float
    explanation: str
    status: str
    model: str
    run_id: str | None = None
    created_at: datetime
    claim: FindingClaimResponse
    searched: list[dict]
    cited_excerpt: int | None = None


class FindingSummaryResponse(BaseModel):
    total: int
    by_severity: dict[str, int]
    by_status: dict[str, int]


class AnalysisRunResponse(BaseModel):
    id: str
    project_id: str
    provider: str
    status: str
    finding_count: int
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime | None = None
    phase: str | None = None
    progress_current: int = 0
    progress_total: int = 0
    claim_count: int = 0
    candidate_pair_count: int = 0
    compared_pair_count: int = 0
    cached_pair_count: int = 0
    failed_pair_count: int = 0
    pair_limit_reached: bool = False
    timings: dict[str, float] | None = None
    attempts: int = 0
    cancel_requested: bool = False


class AnalysisRunHistoryEntry(AnalysisRunResponse):
    new_findings: int = 0
    resolved_findings: int = 0


class IngestionStats(BaseModel):
    chunk_count: int
    claim_count: int
    timings: dict[str, float]
    warnings: list[str] = []


class SourceResponse(BaseModel):
    id: str
    project_id: str
    filename: str
    source_type: str
    content_hash: str
    mime_type: str
    file_size: int
    download_url: str
    created_at: datetime
    version: int = 1
    supersedes_id: str | None = None
    documents: list[DocumentResponse]
    ingestion: IngestionStats | None = None

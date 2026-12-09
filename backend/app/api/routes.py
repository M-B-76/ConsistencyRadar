"""HTTP endpoints for projects and source ingestion."""

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, UploadFile, status

from app.api.accounts import authorize, signed_in_user
from fastapi.responses import Response

from app.models.schemas import (
    DocumentResponse,
    ChunkResponse,
    ClaimResponse,
    FindingResponse,
    EvidenceCheckResponse,
    FindingGroupResponse,
    FindingStatusUpdate,
    FindingSummaryResponse,
    AnalysisRunResponse,
    AnalysisRunHistoryEntry,
    ProjectCreate,
    ProjectResponse,
    ProjectUpdate,
    RuleCreate,
    RuleResponse,
    RuleUpdate,
    SearchResultResponse,
    SourceChangesResponse,
    SourceResponse,
)
from app.services.ingestion.service import (
    ActiveRunError, ExternalLLMNotAllowed, IngestionService, run_execution,
)
from app.services.reports.builder import FORMATS

# Authentication and project roles (AUTH_MODE=users) are checked for every route.
router = APIRouter(prefix="/api", dependencies=[Depends(authorize)])
ingestion_service = IngestionService()


@router.post(
    "/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["projects"],
)
def create_project(payload: ProjectCreate, request: Request) -> ProjectResponse:
    user = signed_in_user(request)
    return ingestion_service.create_project(payload.name, owner_id=user.id if user else None)


@router.get("/projects", response_model=list[ProjectResponse], tags=["projects"])
def list_projects(request: Request) -> list[ProjectResponse]:
    """Projects, newest first: with user accounts, those the user belongs to."""
    user = signed_in_user(request)
    return ingestion_service.list_projects(member_id=user.id if user and not user.is_admin else None)


@router.patch("/projects/{project_id}", response_model=ProjectResponse, tags=["projects"])
def update_project(project_id: str, payload: ProjectUpdate) -> ProjectResponse:
    """Rename a project or change whether external LLM providers may be used for it."""
    try:
        return ingestion_service.update_project(project_id, payload.name, payload.allow_external_llm)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.delete("/projects/{project_id}", tags=["projects"])
def delete_project(project_id: str) -> dict:
    """Permanently delete a project, its sources, findings, rules, and stored files."""
    try:
        return {"deleted": ingestion_service.delete_project(project_id)}
    except ActiveRunError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.delete("/projects/{project_id}/sources/{source_id}", tags=["sources"])
def delete_source(project_id: str, source_id: str, all_versions: bool = False) -> dict:
    """Permanently delete a source version, or every version with all_versions=true."""
    try:
        return {"deleted": ingestion_service.delete_source(project_id, source_id, all_versions)}
    except ActiveRunError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or source was not found.",
        )


@router.get("/projects/{project_id}", response_model=ProjectResponse, tags=["projects"])
def get_project(project_id: str) -> ProjectResponse:
    try:
        return ingestion_service.get_project(project_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.post(
    "/projects/{project_id}/sources",
    response_model=SourceResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["sources"],
)
async def upload_source(
    project_id: str,
    file: UploadFile = File(...),
) -> SourceResponse:
    try:
        return await ingestion_service.ingest(project_id, file)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.get(
    "/projects/{project_id}/sources/{source_id}/download",
    tags=["sources"],
)
def download_source(project_id: str, source_id: str) -> Response:
    try:
        return ingestion_service.download_source(project_id, source_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or source was not found.",
        )


@router.get(
    "/projects/{project_id}/sources/{source_id}/changes",
    response_model=SourceChangesResponse,
    tags=["sources"],
)
def source_changes(project_id: str, source_id: str) -> SourceChangesResponse:
    """What changed in this source version compared with the version it replaced."""
    try:
        return ingestion_service.source_changes(project_id, source_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or source was not found.",
        )


@router.get(
    "/projects/{project_id}/documents/{document_id}",
    response_model=DocumentResponse,
    tags=["documents"],
)
def get_document(project_id: str, document_id: str) -> DocumentResponse:
    try:
        return ingestion_service.get_document(project_id, document_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or document was not found.",
        )


@router.get(
    "/projects/{project_id}/documents",
    response_model=list[DocumentResponse],
    tags=["documents"],
)
def list_documents(
    project_id: str,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    include_superseded: bool = False,
) -> list[DocumentResponse]:
    """Current document versions; set include_superseded to list replaced versions too."""
    try:
        return ingestion_service.list_documents(project_id, limit, offset, include_superseded)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.get(
    "/projects/{project_id}/documents/{document_id}/chunks",
    response_model=list[ChunkResponse],
    tags=["documents"],
)
def list_chunks(project_id: str, document_id: str) -> list[ChunkResponse]:
    try:
        return ingestion_service.list_chunks(project_id, document_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or document was not found.",
        )


@router.get(
    "/projects/{project_id}/documents/{document_id}/claims",
    response_model=list[ClaimResponse],
    tags=["claims"],
)
def list_claims(
    project_id: str,
    document_id: str,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[ClaimResponse]:
    try:
        return ingestion_service.list_claims(project_id, document_id, limit, offset)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or document was not found.",
        )


@router.post(
    "/projects/{project_id}/analyze",
    response_model=list[FindingResponse],
    tags=["analysis"],
)
def analyze_project(project_id: str, provider: str = "deterministic") -> list[FindingResponse]:
    try:
        return ingestion_service.analyze(project_id, provider)
    except ExternalLLMNotAllowed as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    except RuntimeError as error:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.post(
    "/projects/{project_id}/analysis-runs",
    response_model=AnalysisRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["analysis"],
)
def start_analysis_run(
    project_id: str,
    background_tasks: BackgroundTasks,
    provider: str = "deterministic",
) -> AnalysisRunResponse:
    try:
        run = ingestion_service.create_analysis_run(project_id, provider)
        if run_execution() == "inline":
            background_tasks.add_task(ingestion_service.execute_analysis_run, run.id)
        return run
    except ExternalLLMNotAllowed as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error))
    except ActiveRunError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": str(error), "run_id": error.run.id, "status": error.run.status},
        )
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.get(
    "/projects/{project_id}/analysis-runs",
    response_model=list[AnalysisRunHistoryEntry],
    tags=["analysis"],
)
def list_analysis_runs(
    project_id: str, limit: int = Query(default=20, ge=1, le=200)
) -> list[AnalysisRunHistoryEntry]:
    """Run history, newest first, with how many findings each run created and resolved."""
    try:
        return ingestion_service.list_analysis_runs(project_id, limit)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.post(
    "/projects/{project_id}/analysis-runs/{run_id}/cancel",
    response_model=AnalysisRunResponse,
    tags=["analysis"],
)
def cancel_analysis_run(project_id: str, run_id: str) -> AnalysisRunResponse:
    """Cancel a queued run, or ask a running one to stop at its next progress update."""
    try:
        return ingestion_service.cancel_analysis_run(project_id, run_id)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or analysis run was not found.",
        )


@router.get(
    "/projects/{project_id}/analysis-runs/{run_id}",
    response_model=AnalysisRunResponse,
    tags=["analysis"],
)
def get_analysis_run(project_id: str, run_id: str) -> AnalysisRunResponse:
    try:
        return ingestion_service.get_analysis_run(project_id, run_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or analysis run was not found.",
        )


@router.get(
    "/projects/{project_id}/findings",
    response_model=list[FindingResponse],
    tags=["analysis"],
)
def list_findings(
    project_id: str,
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[FindingResponse]:
    try:
        return ingestion_service.list_findings(project_id, limit, offset)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.patch(
    "/projects/{project_id}/findings/{finding_id}",
    response_model=FindingResponse,
    tags=["analysis"],
)
def update_finding_status(
    project_id: str,
    finding_id: str,
    payload: FindingStatusUpdate,
) -> FindingResponse:
    try:
        return ingestion_service.update_finding_status(
            project_id, finding_id, payload.status
        )
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or finding was not found.",
        )


@router.post(
    "/projects/{project_id}/rules",
    response_model=RuleResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["rules"],
)
def create_rule(project_id: str, payload: RuleCreate) -> RuleResponse:
    """Add a compliance rule, e.g. "Passwords must be at least 12 characters"."""
    try:
        return ingestion_service.create_rule(project_id, payload.text, payload.severity)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.get(
    "/projects/{project_id}/rules",
    response_model=list[RuleResponse],
    tags=["rules"],
)
def list_rules(project_id: str) -> list[RuleResponse]:
    try:
        return ingestion_service.list_rules(project_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.patch(
    "/projects/{project_id}/rules/{rule_id}",
    response_model=RuleResponse,
    tags=["rules"],
)
def update_rule(project_id: str, rule_id: str, payload: RuleUpdate) -> RuleResponse:
    try:
        return ingestion_service.update_rule(project_id, rule_id, payload.enabled, payload.severity)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or rule was not found.",
        )


@router.delete(
    "/projects/{project_id}/rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["rules"],
)
def delete_rule(project_id: str, rule_id: str) -> Response:
    """Delete a rule together with the compliance findings it produced."""
    try:
        ingestion_service.delete_rule(project_id, rule_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or rule was not found.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


_STATUSES = {"needs_review", "confirmed", "dismissed", "resolved"}


@router.get("/projects/{project_id}/report", tags=["reports"])
def project_report(
    project_id: str,
    format: str = Query(default="markdown", pattern="^(markdown|html|csv|json)$"),
    status_filter: str | None = Query(
        default=None,
        alias="status",
        description="Comma-separated statuses to include, e.g. needs_review,confirmed.",
    ),
    download: bool = False,
) -> Response:
    """Audit report of all issues and findings with their evidence."""
    statuses = None
    if status_filter:
        statuses = {value.strip() for value in status_filter.split(",") if value.strip()}
        unknown = statuses - _STATUSES
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown status: {', '.join(sorted(unknown))}.",
            )
    try:
        body = ingestion_service.report(project_id, format, statuses)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )
    media_type, extension = FORMATS[format]
    headers = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="consistency-report.{extension}"'
    return Response(content=body, media_type=media_type, headers=headers)


@router.get(
    "/projects/{project_id}/unsupported-claims",
    response_model=list[EvidenceCheckResponse],
    tags=["analysis"],
)
def unsupported_claims(project_id: str, include_supported: bool = False) -> list[EvidenceCheckResponse]:
    """Capability, performance, and certification claims without supporting evidence."""
    try:
        return ingestion_service.evidence_checks(project_id, include_supported)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.patch(
    "/projects/{project_id}/unsupported-claims/{check_id}",
    response_model=EvidenceCheckResponse,
    tags=["analysis"],
)
def update_unsupported_claim(
    project_id: str, check_id: str, payload: FindingStatusUpdate
) -> EvidenceCheckResponse:
    try:
        return ingestion_service.update_evidence_check_status(project_id, check_id, payload.status)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or evidence check was not found.",
        )


@router.get("/projects/{project_id}/quality", tags=["analysis"])
def project_quality(project_id: str) -> dict:
    """Detection precision measured from confirmed and dismissed findings."""
    try:
        return ingestion_service.quality(project_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.get("/quality", tags=["analysis"])
def overall_quality() -> dict:
    """Detection precision across all projects."""
    return ingestion_service.quality()


@router.get(
    "/projects/{project_id}/finding-groups",
    response_model=list[FindingGroupResponse],
    tags=["analysis"],
)
def list_finding_groups(project_id: str) -> list[FindingGroupResponse]:
    """Findings that share claims, grouped into issues with a per-value summary."""
    try:
        return ingestion_service.finding_groups(project_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.patch(
    "/projects/{project_id}/finding-groups/{group_id}",
    response_model=FindingGroupResponse,
    tags=["analysis"],
)
def update_finding_group_status(
    project_id: str,
    group_id: str,
    payload: FindingStatusUpdate,
) -> FindingGroupResponse:
    try:
        return ingestion_service.update_group_status(project_id, group_id, payload.status)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project or issue group was not found.",
        )


@router.get(
    "/projects/{project_id}/findings/summary",
    response_model=FindingSummaryResponse,
    tags=["analysis"],
)
def finding_summary(project_id: str) -> FindingSummaryResponse:
    try:
        return ingestion_service.finding_summary(project_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )


@router.get(
    "/projects/{project_id}/search",
    response_model=list[SearchResultResponse],
    tags=["search"],
)
def search_chunks(
    project_id: str,
    query: str,
    limit: int = 10,
) -> list[SearchResultResponse]:
    try:
        return ingestion_service.search(project_id, query, limit)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' was not found.",
        )

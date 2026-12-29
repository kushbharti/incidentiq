"""Authorized human-in-the-loop approval and audit endpoints."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from incidentiq.api.dependencies import get_investigation_service, require_approval_auth
from incidentiq.schemas.approvals import (
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    AuditLogEntry,
)
from incidentiq.schemas.investigations import InvestigationResult
from incidentiq.services.investigation_service import InvestigationService

router = APIRouter(tags=["approvals"])


@router.get(
    "/approvals/pending",
    response_model=list[InvestigationResult],
    dependencies=[Depends(require_approval_auth)],
)
async def list_pending_approvals(
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[InvestigationResult]:
    """List investigations currently paused at the human approval gate."""
    return service.list_investigations(status="awaiting_approval", limit=limit)


@router.post(
    "/investigations/{investigation_id}/decision",
    response_model=ApprovalDecisionResponse,
    dependencies=[Depends(require_approval_auth)],
)
async def submit_approval_decision(
    investigation_id: UUID,
    decision: ApprovalDecisionRequest,
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApprovalDecisionResponse:
    """Approve, edit, or reject a paused investigation (idempotent on publish)."""
    return await service.apply_decision(
        investigation_id,
        decision,
        header_idempotency_key=idempotency_key,
    )


@router.get(
    "/investigations/{investigation_id}/audit",
    response_model=list[AuditLogEntry],
)
async def get_investigation_audit(
    investigation_id: UUID,
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
) -> list[AuditLogEntry]:
    """Retrieve the immutable audit trail for an investigation."""
    entries = service.get_audit_trail(investigation_id)
    return [AuditLogEntry.model_validate(entry) for entry in entries]


@router.get("/audit", response_model=list[AuditLogEntry])
async def list_recent_audit(
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[AuditLogEntry]:
    """Retrieve recent immutable audit events across all investigations."""
    entries = service.list_recent_audit(limit=limit)
    return [AuditLogEntry.model_validate(entry) for entry in entries]

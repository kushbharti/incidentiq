"""Endpoints for running and inspecting LangGraph incident investigations."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from incidentiq.api.dependencies import get_investigation_service, require_approval_auth
from incidentiq.schemas.investigations import InvestigationResult
from incidentiq.services.investigation_service import InvestigationService

router = APIRouter(prefix="/investigations", tags=["investigations"])


@router.get("", response_model=list[InvestigationResult])
async def list_investigations(
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[InvestigationResult]:
    """List persisted investigations (optionally filtered by lifecycle status)."""
    return service.list_investigations(status=status_filter, limit=limit)


@router.post(
    "/{incident_id}",
    response_model=InvestigationResult,
    status_code=status.HTTP_201_CREATED,
)
async def start_investigation(
    incident_id: UUID,
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
) -> InvestigationResult:
    """Run an autonomous, read-only LangGraph investigation for a submitted incident."""
    return await service.run_for_incident(incident_id)


@router.get("/{investigation_id}", response_model=InvestigationResult)
async def get_investigation(
    investigation_id: UUID,
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
) -> InvestigationResult:
    """Retrieve a stored investigation result and evidence ledger."""
    return service.get_investigation(investigation_id)


@router.delete(
    "/{investigation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_approval_auth)],
)
async def delete_investigation(
    investigation_id: UUID,
    service: Annotated[InvestigationService, Depends(get_investigation_service)],
) -> Response:
    """Delete a stored investigation, its approvals, and its related audit log entries."""
    service.delete_investigation(investigation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

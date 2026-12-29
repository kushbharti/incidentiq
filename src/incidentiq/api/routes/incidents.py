"""Incident ingestion and lookup endpoints."""

from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response, status

from incidentiq.api.dependencies import (
    get_app_settings,
    get_event_repo,
    get_incident_service,
    get_investigation_service,
    get_rule_repo,
)
from incidentiq.api.routes.events import run_tracked_auto_investigation
from incidentiq.core.config import Settings
from incidentiq.core.exceptions import PayloadTooLargeError
from incidentiq.core.security import verify_webhook_signature
from incidentiq.db.repositories import AutomationRuleRepository, EventRepository
from incidentiq.schemas.incidents import (
    IncidentCreateRequest,
    IncidentListResponse,
    IncidentParseRequest,
    IncidentRecord,
    IncidentSubmitResponse,
    ParsedIncident,
)
from incidentiq.services.incident_service import IncidentService
from incidentiq.services.investigation_service import InvestigationService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/incidents", tags=["incidents"])


async def _enforce_payload_and_signature(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_signature_256: Annotated[str | None, Header(alias="X-Signature-256")] = None,
    x_timestamp: Annotated[str | None, Header(alias="X-Timestamp")] = None,
) -> None:
    """Enforce body size cap and HMAC-SHA256 webhook verification when required/provided."""
    raw_body = await request.body()
    if len(raw_body) > settings.max_incident_payload_bytes:
        raise PayloadTooLargeError(
            f"Payload exceeds maximum allowed size of {settings.max_incident_payload_bytes} bytes."
        )

    should_verify = settings.require_webhook_signature or (
        x_signature_256 is not None and settings.webhook_secret is not None
    )
    if should_verify:
        secret = settings.webhook_secret.get_secret_value() if settings.webhook_secret else ""
        verify_webhook_signature(
            secret=secret,
            raw_body=raw_body,
            signature_header=x_signature_256,
            timestamp_header=x_timestamp,
            max_age_seconds=settings.webhook_max_age_seconds,
        )


@router.post(
    "",
    response_model=IncidentSubmitResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_enforce_payload_and_signature)],
)
async def submit_incident(
    payload: IncidentCreateRequest,
    response: Response,
    background_tasks: BackgroundTasks,
    settings: Annotated[Settings, Depends(get_app_settings)],
    service: Annotated[IncidentService, Depends(get_incident_service)],
    investigation_service: Annotated[InvestigationService, Depends(get_investigation_service)],
    event_repo: Annotated[EventRepository, Depends(get_event_repo)],
    rule_repo: Annotated[AutomationRuleRepository, Depends(get_rule_repo)],
    auto_investigate: Annotated[
        bool | None,
        Query(description="Override AUTO_INVESTIGATE_ON_WEBHOOK for this submission"),
    ] = None,
) -> IncidentSubmitResponse:
    """Submit a new incident alert or deduplicate against an existing submission."""
    record, is_duplicate = service.submit_incident(payload)
    target_key = record.repo or record.service
    matched_rule = rule_repo.find_matching_rule(
        event_source=record.source,
        repo_or_service=target_key,
    )
    should_auto_run = (
        auto_investigate
        if auto_investigate is not None
        else ((matched_rule is not None) or settings.auto_investigate_on_webhook)
    )
    if is_duplicate:
        response.status_code = status.HTTP_200_OK
        event_repo.create(
            source=record.source,
            event_type="incident_alert",
            repo_or_service=target_key,
            processing_status="duplicate",
            incident_id=record.incident_id,
            summary={"service": record.service, "repo": record.repo, "run_id": record.run_id},
        )
        logger.info(
            "Duplicate incident ignored",
            extra={"incident_id": str(record.incident_id), "source": record.source},
        )
    else:
        event = event_repo.create(
            source=record.source,
            event_type="manual_submission" if auto_investigate is False else "incident_alert",
            repo_or_service=target_key,
            processing_status="queued" if should_auto_run else "received",
            incident_id=record.incident_id,
            rule_id=matched_rule.id if (should_auto_run and matched_rule) else None,
            summary={"service": record.service, "repo": record.repo, "run_id": record.run_id},
        )
        logger.info(
            "Incident accepted",
            extra={
                "incident_id": str(record.incident_id),
                "source": record.source,
                "service": record.service,
                "auto_investigate": should_auto_run,
            },
        )
        if should_auto_run:
            background_tasks.add_task(
                run_tracked_auto_investigation,
                investigation_service=investigation_service,
                event_repo=event_repo,
                rule_repo=rule_repo,
                incident_id=record.incident_id,
                event_id=event.event_id,
                rule_id=matched_rule.id if matched_rule else None,
            )

    return IncidentSubmitResponse(
        incident_id=record.incident_id,
        status="queued" if (not is_duplicate and should_auto_run) else record.status,
        duplicate=is_duplicate,
        source=record.source,
        service=record.service,
        error_category=record.parsed.error_category,
        parse_status=record.parsed.parse_status,
        received_at=record.received_at,
    )


@router.post("/parse", response_model=ParsedIncident)
async def parse_incident_preview(
    payload: IncidentParseRequest,
    service: Annotated[IncidentService, Depends(get_incident_service)],
) -> ParsedIncident:
    """Preview deterministic structured extraction from a raw failure log without storing it."""
    return service.parse_preview(payload)


@router.get("", response_model=IncidentListResponse)
async def list_incidents(
    service: Annotated[IncidentService, Depends(get_incident_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> IncidentListResponse:
    """Return recently received incidents."""
    items = service.list_incidents(limit=limit)
    return IncidentListResponse(items=items, count=len(items))


@router.get("/{incident_id}", response_model=IncidentRecord)
async def get_incident(
    incident_id: UUID,
    service: Annotated[IncidentService, Depends(get_incident_service)],
) -> IncidentRecord:
    """Fetch a single incident record by its UUID."""
    return service.get_incident(incident_id)

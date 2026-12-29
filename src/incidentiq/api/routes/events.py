"""Incoming events inspection routes and native GitHub Actions webhook receiver."""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response, status

from incidentiq.api.dependencies import (
    get_app_settings,
    get_event_repo,
    get_incident_service,
    get_investigation_service,
    get_rule_repo,
)
from incidentiq.core.config import Settings
from incidentiq.core.exceptions import (
    IncidentIQError,
    NotFoundError,
    PayloadTooLargeError,
)
from incidentiq.core.security import (
    redact_secrets,
    validate_commit_sha,
    validate_repo_identifier,
    verify_github_webhook_signature,
    verify_webhook_signature,
)
from incidentiq.db.repositories import AutomationRuleRepository, EventRepository
from incidentiq.schemas.automation import IncomingEventRecord
from incidentiq.schemas.incidents import IncidentCreateRequest
from incidentiq.services.incident_service import IncidentService
from incidentiq.services.investigation_service import InvestigationService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["events"])


async def run_tracked_auto_investigation(
    *,
    investigation_service: InvestigationService,
    event_repo: EventRepository,
    rule_repo: AutomationRuleRepository,
    incident_id: UUID,
    event_id: UUID,
    rule_id: UUID | None,
) -> None:
    """Run an automated investigation and update event + automation rule status."""
    try:
        result = await investigation_service.run_for_incident(incident_id)
        event_repo.update_status(
            event_id,
            processing_status="processed",
            investigation_id=result.investigation_id,
        )
        if rule_id is not None:
            rule_repo.record_execution(
                rule_id,
                status=result.outcome,
                investigation_id=result.investigation_id,
            )
    except Exception as exc:
        reason = redact_secrets(f"{type(exc).__name__}: {exc}")[:300]
        logger.warning(
            "Auto-investigation failed for incident %s (%s)",
            incident_id,
            type(exc).__name__,
        )
        event_repo.update_status(
            event_id,
            processing_status="failed",
            failure_reason=reason,
        )
        if rule_id is not None:
            rule_repo.record_execution(rule_id, status="failed")


@router.get("/events", response_model=list[IncomingEventRecord])
async def list_incoming_events(
    event_repo: Annotated[EventRepository, Depends(get_event_repo)],
    processing_status: Annotated[str | None, Query(alias="status")] = None,
    source: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[IncomingEventRecord]:
    """List observed incoming webhook and alert events."""
    return event_repo.list_recent(status=processing_status, source=source, limit=limit)


@router.get("/events/{event_id}", response_model=IncomingEventRecord)
async def get_incoming_event(
    event_id: UUID,
    event_repo: Annotated[EventRepository, Depends(get_event_repo)],
) -> IncomingEventRecord:
    """Retrieve a single incoming event record by ID."""
    record = event_repo.get(event_id)
    if record is None:
        raise NotFoundError(f"Event '{event_id}' was not found.")
    return record


@router.post("/webhooks/github", status_code=status.HTTP_202_ACCEPTED)
async def receive_github_webhook(
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    settings: Annotated[Settings, Depends(get_app_settings)],
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
    investigation_service: Annotated[InvestigationService, Depends(get_investigation_service)],
    event_repo: Annotated[EventRepository, Depends(get_event_repo)],
    rule_repo: Annotated[AutomationRuleRepository, Depends(get_rule_repo)],
    x_github_event: Annotated[str | None, Header(alias="X-GitHub-Event")] = None,
    x_hub_signature_256: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
    x_signature_256: Annotated[str | None, Header(alias="X-Signature-256")] = None,
    x_timestamp: Annotated[str | None, Header(alias="X-Timestamp")] = None,
    x_github_delivery: Annotated[str | None, Header(alias="X-GitHub-Delivery")] = None,
) -> dict[str, Any]:
    """Receive native GitHub Actions webhooks (`workflow_run`), validate HMAC, and auto-triage."""
    raw_body = await request.body()
    if len(raw_body) > settings.max_incident_payload_bytes:
        raise PayloadTooLargeError(
            f"Payload exceeds maximum allowed size of {settings.max_incident_payload_bytes} bytes."
        )

    secret = settings.webhook_secret.get_secret_value() if settings.webhook_secret else ""
    if settings.require_webhook_signature or (
        secret and (x_hub_signature_256 is not None or x_signature_256 is not None)
    ):
        if x_timestamp is not None and x_signature_256 is not None:
            verify_webhook_signature(
                secret=secret,
                raw_body=raw_body,
                signature_header=x_signature_256,
                timestamp_header=x_timestamp,
                max_age_seconds=settings.webhook_max_age_seconds,
            )
        else:
            verify_github_webhook_signature(
                secret=secret,
                raw_body=raw_body,
                hub_signature_256=x_hub_signature_256,
            )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except ValueError as exc:
        raise IncidentIQError(
            "Invalid JSON payload in GitHub webhook.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="invalid_json",
        ) from exc

    if not isinstance(payload, dict):
        raise IncidentIQError(
            "GitHub webhook payload must be a JSON object.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="invalid_json",
        )

    event_name = (x_github_event or "workflow_run").strip().lower()
    raw_repo_obj = payload.get("repository")
    repo_obj: dict[str, Any] = raw_repo_obj if isinstance(raw_repo_obj, dict) else {}
    raw_repo = str(repo_obj.get("full_name") or "").strip()
    repo_url = str(repo_obj.get("html_url") or "").strip() or None
    is_demo = "demo" in raw_repo.lower() or "sandbox" in raw_repo.lower()
    environment_tag = "demo" if is_demo else "production"

    if event_name == "ping":
        response.status_code = status.HTTP_200_OK
        event = event_repo.create(
            source="github_actions",
            event_type="ping",
            repo_or_service=raw_repo or "github",
            processing_status="ignored",
            summary={"delivery": x_github_delivery, "zen": str(payload.get("zen") or "")[:120]},
        )
        return {"event_id": str(event.event_id), "status": "ignored", "event_type": "ping"}

    if event_name != "workflow_run":
        response.status_code = status.HTTP_200_OK
        event = event_repo.create(
            source="github_actions",
            event_type=event_name,
            repo_or_service=raw_repo or "github",
            processing_status="ignored",
            failure_reason=f"Unsupported GitHub event type '{event_name}'.",
            summary={"delivery": x_github_delivery},
        )
        return {"event_id": str(event.event_id), "status": "ignored", "event_type": event_name}

    raw_wf = payload.get("workflow_run")
    wf: dict[str, Any] = raw_wf if isinstance(raw_wf, dict) else {}
    action = str(payload.get("action") or "").strip().lower()
    conclusion = str(wf.get("conclusion") or "").strip().lower()

    if action != "completed" or conclusion != "failure":
        response.status_code = status.HTTP_200_OK
        event = event_repo.create(
            source="github_actions",
            event_type=f"workflow_run.{action or 'unknown'}",
            repo_or_service=raw_repo or "github",
            processing_status="ignored",
            summary={
                "delivery": x_github_delivery,
                "environment": environment_tag,
                "repository_url": repo_url,
                "conclusion": conclusion or None,
                "workflow_name": wf.get("name"),
                "run_id": str(wf.get("id")) if wf.get("id") is not None else None,
                "run_url": wf.get("html_url"),
                "commit_sha": wf.get("head_sha"),
                "branch": wf.get("head_branch"),
            },
        )
        return {"event_id": str(event.event_id), "status": "ignored", "conclusion": conclusion}

    try:
        checked_repo = validate_repo_identifier(raw_repo)
        raw_sha = str(wf.get("head_sha") or "").strip()
        checked_sha = validate_commit_sha(raw_sha) if raw_sha else None
    except ValueError as exc:
        event_repo.create(
            source="github_actions",
            event_type="workflow_run.failure",
            repo_or_service=raw_repo or "unknown",
            processing_status="failed",
            failure_reason=str(exc),
            summary={"delivery": x_github_delivery},
        )
        raise IncidentIQError(
            str(exc),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="validation_error",
        ) from exc

    run_id = str(wf.get("id")) if wf.get("id") is not None else None
    wf_name = str(wf.get("name") or "GitHub Actions workflow")
    branch = str(wf.get("head_branch") or "")
    html_url = str(wf.get("html_url") or "")

    incident_req = IncidentCreateRequest(
        source="github_actions",
        service=checked_repo,
        summary=f"Workflow failed: {wf_name}",
        error_message=f"GitHub Actions workflow '{wf_name}' failed on branch '{branch or 'main'}'.",
        raw_log=f"workflow={wf_name}\nconclusion=failure\nrun_id={run_id}\nurl={html_url}",
        repo=checked_repo,
        commit_sha=checked_sha,
        run_id=run_id,
    )
    record, is_duplicate = incident_service.submit_incident(incident_req)

    if is_duplicate:
        response.status_code = status.HTTP_200_OK
        event = event_repo.create(
            source="github_actions",
            event_type="workflow_run.failure",
            repo_or_service=checked_repo,
            processing_status="duplicate",
            incident_id=record.incident_id,
            summary={
                "delivery": x_github_delivery,
                "environment": environment_tag,
                "repository_url": repo_url,
                "conclusion": "failure",
                "run_id": run_id,
                "run_url": html_url or None,
                "workflow_name": wf_name,
                "branch": branch,
                "commit_sha": checked_sha,
            },
        )
        return {
            "event_id": str(event.event_id),
            "incident_id": str(record.incident_id),
            "status": "duplicate",
            "duplicate": True,
        }

    matched_rule = rule_repo.find_matching_rule(
        event_source="github_actions",
        repo_or_service=checked_repo,
    )
    should_auto = (matched_rule is not None) or settings.auto_investigate_on_webhook
    event = event_repo.create(
        source="github_actions",
        event_type="workflow_run.failure",
        repo_or_service=checked_repo,
        processing_status="queued" if should_auto else "received",
        incident_id=record.incident_id,
        rule_id=matched_rule.id if matched_rule else None,
        summary={
            "delivery": x_github_delivery,
            "environment": environment_tag,
            "repository_url": repo_url,
            "conclusion": "failure",
            "run_id": run_id,
            "run_url": html_url or None,
            "workflow_name": wf_name,
            "branch": branch,
            "commit_sha": checked_sha,
        },
    )
    if should_auto:
        background_tasks.add_task(
            run_tracked_auto_investigation,
            investigation_service=investigation_service,
            event_repo=event_repo,
            rule_repo=rule_repo,
            incident_id=record.incident_id,
            event_id=event.event_id,
            rule_id=matched_rule.id if matched_rule else None,
        )

    return {
        "event_id": str(event.event_id),
        "incident_id": str(record.incident_id),
        "status": "queued" if should_auto else "received",
        "duplicate": False,
        "rule_matched": matched_rule.name if matched_rule else None,
    }

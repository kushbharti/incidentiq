"""Health and readiness endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from incidentiq.api.dependencies import get_app_settings, get_incident_service
from incidentiq.core.config import Settings
from incidentiq.schemas.incidents import HealthResponse, ReadinessResponse
from incidentiq.services.incident_service import IncidentService

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(settings: Annotated[Settings, Depends(get_app_settings)]) -> HealthResponse:
    """Liveness check endpoint."""
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
    )


@router.get("/ready", response_model=ReadinessResponse)
async def ready(
    service: Annotated[IncidentService, Depends(get_incident_service)],
) -> ReadinessResponse:
    """Readiness check verifying configuration and backing store availability."""
    store_status = "ok" if service.is_store_healthy() else "unavailable"
    return ReadinessResponse(
        status="ready",
        checks={"config": "ok", "incident_store": store_status},
    )

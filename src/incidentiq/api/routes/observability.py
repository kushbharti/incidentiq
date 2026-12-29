"""Thin read-only observability inspection endpoints backed by FastMCP."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from incidentiq.api.dependencies import get_mcp_client
from incidentiq.integrations.mcp.client import MCPToolCallResult, ObservabilityMCPClient
from incidentiq.integrations.mcp.tools import ObservabilityTools

router = APIRouter(prefix="/observability", tags=["observability"])


@router.get("/logs", response_model=MCPToolCallResult)
async def query_logs(
    client: Annotated[ObservabilityMCPClient, Depends(get_mcp_client)],
    service: Annotated[str, Query(description="Allowlisted service name (e.g., checkout)")],
    start_time: Annotated[str | None, Query()] = None,
    end_time: Annotated[str | None, Query()] = None,
    level: Annotated[str | None, Query()] = None,
    pattern: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> MCPToolCallResult:
    """Query filtered, redacted application logs via the Observability FastMCP server."""
    return await ObservabilityTools(client).query_app_logs(
        service=service,
        start_time=start_time,
        end_time=end_time,
        level=level,
        pattern=pattern,
        limit=limit,
    )


@router.get("/health", response_model=MCPToolCallResult)
async def service_health(
    client: Annotated[ObservabilityMCPClient, Depends(get_mcp_client)],
    service: Annotated[str, Query(description="Allowlisted service name (e.g., payments-db)")],
) -> MCPToolCallResult:
    """Fetch read-only service health metrics via the Observability FastMCP server."""
    return await ObservabilityTools(client).get_service_health(service=service)


@router.get("/config", response_model=MCPToolCallResult)
async def check_config(
    client: Annotated[ObservabilityMCPClient, Depends(get_mcp_client)],
    service: Annotated[str, Query(description="Allowlisted service name (e.g., checkout)")],
    keys: Annotated[
        str, Query(description="Comma-separated configuration keys to compare")
    ] = "PAYMENT_API_URL,TIMEOUT_SECONDS,LOG_LEVEL",
) -> MCPToolCallResult:
    """Compare current vs previous values for allowlisted config keys via FastMCP."""
    parsed_keys = [part.strip() for part in keys.split(",") if part.strip()]
    return await ObservabilityTools(client).check_env_config(service=service, keys=parsed_keys)

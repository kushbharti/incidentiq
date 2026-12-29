"""Standalone FastMCP server exposing read-only observability investigation tools.

Run locally with HTTP transport (default):
    uv run python -m mcp_servers.observability.server

Or with stdio transport:
    $env:MCP_TRANSPORT = "stdio"
    uv run python -m mcp_servers.observability.server
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field

from mcp_servers.observability.tools import (
    DEFAULT_DATA_DIR,
    EnvConfigResult,
    LogQueryResult,
    ServiceHealthResult,
    check_env_config_impl,
    get_service_health_impl,
    query_app_logs_impl,
)


def create_observability_server(data_dir: Path | None = None) -> FastMCP:
    """Create a FastMCP instance configured strictly with read-only observability tools."""
    resolved_dir = data_dir if data_dir is not None else DEFAULT_DATA_DIR
    mcp = FastMCP(name="IncidentIQ Observability")

    @mcp.tool(
        name="query_app_logs",
        description=(
            "Query filtered, secret-redacted application logs for an allowlisted service. "
            "Supports optional ISO-8601 time window, log level, plain substring pattern, "
            "and bounded limit (max 50)."
        ),
    )
    def query_app_logs(
        service: Annotated[str, Field(description="Allowlisted service name (e.g., checkout).")],
        start_time: Annotated[
            str | None, Field(description="Optional inclusive ISO-8601 start timestamp.")
        ] = None,
        end_time: Annotated[
            str | None, Field(description="Optional inclusive ISO-8601 end timestamp.")
        ] = None,
        level: Annotated[
            str | None, Field(description="Optional log level (DEBUG, INFO, WARNING, ERROR).")
        ] = None,
        pattern: Annotated[
            str | None, Field(description="Optional case-insensitive plain substring filter.")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=50, description="Max log entries (1-50).")] = 20,
    ) -> LogQueryResult:
        return query_app_logs_impl(
            service=service,
            start_time=start_time,
            end_time=end_time,
            level=level,
            pattern=pattern,
            limit=limit,
            data_dir=resolved_dir,
        )

    @mcp.tool(
        name="get_service_health",
        description=(
            "Return read-only health metrics (status, error rate, p95 latency, uptime) "
            "for an allowlisted service."
        ),
    )
    def get_service_health(
        service: Annotated[str, Field(description="Allowlisted service name (e.g., payments-db).")],
    ) -> ServiceHealthResult:
        return get_service_health_impl(service=service, data_dir=resolved_dir)

    @mcp.tool(
        name="check_env_config",
        description=(
            "Compare current vs previous values for strictly allowlisted non-secret "
            "environment configuration keys. Sensitive keys are always masked."
        ),
    )
    def check_env_config(
        service: Annotated[str, Field(description="Allowlisted service name (e.g., checkout).")],
        keys: Annotated[
            list[str],
            Field(min_length=1, max_length=20, description="Configuration key names to inspect."),
        ],
    ) -> EnvConfigResult:
        return check_env_config_impl(service=service, keys=keys, data_dir=resolved_dir)

    return mcp


mcp_server = create_observability_server(
    data_dir=Path(os.getenv("OBSERVABILITY_DATA_DIR", str(DEFAULT_DATA_DIR)))
)


def main() -> None:
    transport = os.getenv("MCP_TRANSPORT", "http").strip().lower()
    if transport == "stdio":
        mcp_server.run(transport="stdio")
        return
    host = os.getenv("MCP_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_PORT", "8001"))
    mcp_server.run(transport="http", host=host, port=port)


if __name__ == "__main__":
    main()

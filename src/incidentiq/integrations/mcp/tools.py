"""Typed convenience wrappers over ObservabilityMCPClient."""

from __future__ import annotations

from typing import Any

from incidentiq.integrations.mcp.client import MCPToolCallResult, ObservabilityMCPClient


class ObservabilityTools:
    """High-level read-only observability tool calls validated before dispatch."""

    def __init__(self, client: ObservabilityMCPClient) -> None:
        self._client = client

    async def query_app_logs(
        self,
        *,
        service: str,
        start_time: str | None = None,
        end_time: str | None = None,
        level: str | None = None,
        pattern: str | None = None,
        limit: int = 20,
    ) -> MCPToolCallResult:
        args: dict[str, Any] = {"service": service, "limit": max(1, min(limit, 50))}
        if start_time:
            args["start_time"] = start_time
        if end_time:
            args["end_time"] = end_time
        if level:
            args["level"] = level
        if pattern:
            args["pattern"] = pattern
        return await self._client.call_tool("query_app_logs", args)

    async def get_service_health(self, *, service: str) -> MCPToolCallResult:
        return await self._client.call_tool("get_service_health", {"service": service})

    async def check_env_config(self, *, service: str, keys: list[str]) -> MCPToolCallResult:
        return await self._client.call_tool("check_env_config", {"service": service, "keys": keys})

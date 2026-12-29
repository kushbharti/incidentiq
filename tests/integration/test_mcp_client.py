"""Integration and failure-mode tests for the hardened FastMCP client and agent wiring."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.conftest import make_test_db

from incidentiq.agents.tools import ReadOnlyToolExecutor
from incidentiq.core.config import Settings
from incidentiq.core.exceptions import AuthorizationError, ExternalServiceError
from incidentiq.core.security import REDACTED_VALUE
from incidentiq.integrations.mcp.client import ObservabilityMCPClient
from incidentiq.integrations.mcp.tools import ObservabilityTools
from incidentiq.main import create_app


class _FakeFastMCPClient(ObservabilityMCPClient):
    """Subclass overriding only `_invoke_fastmcp` to simulate MCP server responses/failures."""

    def __init__(
        self,
        *,
        result: Any = None,
        error: Exception | None = None,
        delay_seconds: float = 0.0,
        enabled: bool = True,
        timeout_seconds: float = 1.0,
        max_response_chars: int = 24_000,
    ) -> None:
        super().__init__(
            target="http://fake-mcp.local/mcp",
            enabled=enabled,
            timeout_seconds=timeout_seconds,
            max_response_chars=max_response_chars,
        )
        self._result = result
        self._error = error
        self._delay_seconds = delay_seconds

    async def _invoke_fastmcp(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        if self._delay_seconds:
            await asyncio.sleep(self._delay_seconds)
        if self._error is not None:
            raise self._error
        return self._result


async def test_mcp_client_rejects_unallowlisted_and_disabled() -> None:
    disabled = _FakeFastMCPClient(enabled=False)
    with pytest.raises(ExternalServiceError, match="disabled"):
        await disabled.call_tool("get_service_health", {"service": "checkout"})

    client = _FakeFastMCPClient()
    with pytest.raises(AuthorizationError, match="allowlist"):
        await client.call_tool("execute_shell", {"cmd": "whoami"})


async def test_mcp_client_handles_unavailable_timeout_oversized_and_malformed() -> None:
    unavailable = _FakeFastMCPClient(error=ConnectionError("Connection refused"))
    with pytest.raises(ExternalServiceError, match="unavailable"):
        await unavailable.call_tool("get_service_health", {"service": "checkout"})

    slow = _FakeFastMCPClient(delay_seconds=0.5, timeout_seconds=0.05)
    with pytest.raises(ExternalServiceError, match="timed out") as exc_info:
        await slow.call_tool("get_service_health", {"service": "checkout"})
    assert exc_info.value.status_code == 504

    malformed = _FakeFastMCPClient(result=SimpleNamespace(is_error=False, structured_content=12345))
    with pytest.raises(ExternalServiceError, match="malformed"):
        await malformed.call_tool("get_service_health", {"service": "checkout"})

    empty = _FakeFastMCPClient(result=SimpleNamespace(is_error=False, content=[], data=None))
    with pytest.raises(ExternalServiceError, match="empty"):
        await empty.call_tool("get_service_health", {"service": "checkout"})

    oversized = _FakeFastMCPClient(
        result=SimpleNamespace(
            is_error=False,
            structured_content={"token": "ghp_1234567890abcdefghijklmnop", "blob": "x" * 500},
        ),
        max_response_chars=120,
    )
    res = await oversized.call_tool("query_app_logs", {"service": "checkout"})
    assert res.truncated is True
    assert len(res.content) == 120
    assert "ghp_1234567890" not in res.content
    assert REDACTED_VALUE in res.content


async def test_agent_tool_executor_routes_obs_tools_and_sets_source() -> None:
    fake_mcp = _FakeFastMCPClient(
        result=SimpleNamespace(
            is_error=False,
            structured_content={"service": "payments-db", "status": "healthy"},
        )
    )
    executor = ReadOnlyToolExecutor(mcp_client=fake_mcp)
    payload, elapsed = await executor.execute(
        hypothesis_id="H2",
        tool_name="obs_service_health",
        args={"service": "payments-db"},
        default_repo=None,
        default_sha=None,
        default_run_id=None,
        default_file=None,
        default_service="checkout",
    )
    assert payload.ok is True
    assert payload.source == "health"
    assert payload.artifact == "mcp:health/payments-db"
    assert "healthy" in payload.content
    assert elapsed >= 0.0

    # Unavailable server returns structured ok=False without crashing the agent.
    down_executor = ReadOnlyToolExecutor(
        mcp_client=_FakeFastMCPClient(error=ConnectionError("refused"))
    )
    down_payload, _ = await down_executor.execute(
        hypothesis_id="H2",
        tool_name="obs_query_logs",
        args={},
        default_repo=None,
        default_sha=None,
        default_run_id=None,
        default_file=None,
        default_service="checkout",
    )
    assert down_payload.ok is False
    assert down_payload.source == "logs"
    assert down_payload.error is not None


async def test_observability_tools_wrapper_and_api_routes(dev_settings: Settings) -> None:
    fake_mcp = _FakeFastMCPClient(
        result=SimpleNamespace(
            is_error=False,
            structured_content={"service": "checkout", "status": "degraded"},
        )
    )
    tools = ObservabilityTools(fake_mcp)
    res = await tools.query_app_logs(service="checkout", level="ERROR", limit=99)
    assert res.tool_name == "query_app_logs"
    assert "degraded" in res.content

    app = create_app(
        settings=dev_settings,
        mcp_client=fake_mcp,
        db_manager_override=make_test_db(),
    )
    with TestClient(app) as client:
        logs = client.get("/api/v1/observability/logs?service=checkout&level=ERROR")
        assert logs.status_code == 200
        assert logs.json()["tool_name"] == "query_app_logs"

        health = client.get("/api/v1/observability/health?service=payments-db")
        assert health.status_code == 200
        assert health.json()["tool_name"] == "get_service_health"

        cfg = client.get("/api/v1/observability/config?service=checkout&keys=PAYMENT_API_URL")
        assert cfg.status_code == 200
        assert cfg.json()["tool_name"] == "check_env_config"

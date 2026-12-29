"""Hardened FastMCP client enforcing allowlists, timeouts, size caps, and redaction."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from pydantic import BaseModel, ConfigDict

from incidentiq.core.config import Settings
from incidentiq.core.exceptions import AuthorizationError, ExternalServiceError
from incidentiq.core.security import redact_secrets

logger = logging.getLogger(__name__)

ALLOWED_OBSERVABILITY_TOOLS = frozenset(
    {
        "query_app_logs",
        "get_service_health",
        "check_env_config",
    }
)


class MCPToolCallResult(BaseModel):
    """Normalized, secret-redacted, bounded output from an MCP tool invocation."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str
    content: str
    truncated: bool = False


class ObservabilityMCPClient:
    """Read-only client for the IncidentIQ Observability FastMCP server."""

    def __init__(
        self,
        *,
        target: str | object,
        enabled: bool = True,
        timeout_seconds: float = 10.0,
        max_response_chars: int = 24_000,
        allowed_tools: frozenset[str] = ALLOWED_OBSERVABILITY_TOOLS,
    ) -> None:
        self._target = target
        self._enabled = enabled
        self._timeout_seconds = timeout_seconds
        self._max_response_chars = max_response_chars
        self._allowed_tools = allowed_tools

    @classmethod
    def from_settings(cls, settings: Settings) -> ObservabilityMCPClient:
        """Build a client pointing to the configured FastMCP observability URL."""
        return cls(
            target=settings.mcp_observability_url,
            enabled=settings.mcp_observability_enabled,
            timeout_seconds=settings.mcp_timeout_seconds,
            max_response_chars=settings.mcp_max_response_chars,
        )

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> MCPToolCallResult:
        """Invoke an allowlisted MCP tool with timeout, validation, capping, and redaction."""
        if not self._enabled:
            raise ExternalServiceError("Observability MCP integration is disabled.")

        if tool_name not in self._allowed_tools:
            raise AuthorizationError(f"MCP tool '{tool_name}' is not in the read-only allowlist.")

        try:
            raw_result = await asyncio.wait_for(
                self._invoke_fastmcp(tool_name, arguments),
                timeout=self._timeout_seconds,
            )
        except TimeoutError as exc:
            logger.warning("MCP tool '%s' timed out after %.1fs", tool_name, self._timeout_seconds)
            raise ExternalServiceError(
                f"MCP tool '{tool_name}' timed out after {self._timeout_seconds}s.",
                status_code=504,
                error_code="mcp_timeout",
            ) from exc
        except (AuthorizationError, ExternalServiceError):
            raise
        except Exception as exc:
            safe_detail = redact_secrets(str(exc))[:300]
            logger.warning(
                "MCP tool '%s' failed (%s): %s", tool_name, type(exc).__name__, safe_detail
            )
            raise ExternalServiceError(
                f"MCP server unavailable or tool '{tool_name}' failed ({type(exc).__name__})"
                + (f": {safe_detail[:220]}" if safe_detail else ""),
                error_code="mcp_error",
            ) from exc

        serialized = self._extract_and_validate_payload(tool_name, raw_result)
        redacted = redact_secrets(serialized)
        truncated = len(redacted) > self._max_response_chars
        bounded = redacted[: self._max_response_chars]
        return MCPToolCallResult(tool_name=tool_name, content=bounded, truncated=truncated)

    async def _invoke_fastmcp(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        from fastmcp import Client

        async with Client(self._target) as client:  # type: ignore[arg-type]
            return await client.call_tool(
                tool_name,
                arguments,
                timeout=self._timeout_seconds,
                raise_on_error=True,
            )

    @staticmethod
    def _extract_and_validate_payload(tool_name: str, result: Any) -> str:
        """Convert FastMCP CallToolResult into validated JSON text."""
        if getattr(result, "is_error", False):
            raise ExternalServiceError(
                f"MCP tool '{tool_name}' returned an error flag.",
                error_code="mcp_tool_error",
            )

        structured = getattr(result, "structured_content", None)
        if structured is not None:
            if not isinstance(structured, (dict, list)):
                raise ExternalServiceError(
                    f"MCP tool '{tool_name}' returned malformed structured content.",
                    error_code="mcp_malformed_response",
                )
            return json.dumps(structured, default=str, ensure_ascii=False)

        content_blocks = getattr(result, "content", None)
        if isinstance(content_blocks, list) and content_blocks:
            texts: list[str] = []
            for block in content_blocks:
                text = getattr(block, "text", None)
                if isinstance(text, str):
                    texts.append(text)
            if texts:
                joined = "\n".join(texts).strip()
                if not joined:
                    raise ExternalServiceError(
                        f"MCP tool '{tool_name}' returned empty content.",
                        error_code="mcp_malformed_response",
                    )
                return joined

        data = getattr(result, "data", None)
        if data is not None:
            if hasattr(data, "model_dump_json"):
                return str(data.model_dump_json())
            return json.dumps(data, default=str, ensure_ascii=False)

        raise ExternalServiceError(
            f"MCP tool '{tool_name}' returned an unrecognized or empty response.",
            error_code="mcp_malformed_response",
        )

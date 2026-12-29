"""Allowlisted read-only tool executor wrapping GitHubClient and Observability MCP."""

from __future__ import annotations

import json
import time

from incidentiq.agents.state import AllowedToolName, EvidenceSource, ToolResultPayload
from incidentiq.core.exceptions import IncidentIQError
from incidentiq.core.security import redact_secrets
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.integrations.mcp.client import ObservabilityMCPClient
from incidentiq.integrations.mcp.tools import ObservabilityTools

MAX_TOOL_OUTPUT_CHARS = 8_000


class ReadOnlyToolExecutor:
    """Executes strictly allowlisted, read-only GitHub and Observability MCP tools."""

    def __init__(
        self,
        github_client: GitHubClient | None = None,
        mcp_client: ObservabilityMCPClient | None = None,
    ) -> None:
        self._github = github_client
        self._obs = ObservabilityTools(mcp_client) if mcp_client is not None else None
        self._mcp_client = mcp_client

    @property
    def github_client(self) -> GitHubClient | None:
        """Expose the configured read-only GitHub client for deterministic pre-hypothesis fetch."""
        return self._github

    async def execute(
        self,
        *,
        hypothesis_id: str,
        tool_name: AllowedToolName,
        args: dict[str, str],
        default_repo: str | None,
        default_sha: str | None,
        default_run_id: str | None,
        default_file: str | None,
        default_service: str | None = None,
    ) -> tuple[ToolResultPayload, float]:
        """Run one allowlisted read-only tool and return (payload, duration_ms)."""
        started = time.perf_counter()

        def finish(
            *,
            source: EvidenceSource,
            ok: bool,
            artifact: str,
            content: str,
            error: str | None = None,
        ) -> tuple[ToolResultPayload, float]:
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            bounded = redact_secrets(content)[:MAX_TOOL_OUTPUT_CHARS]
            return (
                ToolResultPayload(
                    hypothesis_id=hypothesis_id,
                    tool_name=tool_name,
                    source=source,
                    artifact=artifact,
                    ok=ok,
                    content=bounded,
                    error=error,
                ),
                elapsed,
            )

        if tool_name == "none":
            return finish(
                source="github",
                ok=False,
                artifact="none",
                content="",
                error="No tool selected.",
            )

        # --- Observability FastMCP tools ---
        if tool_name.startswith("obs_"):
            source_map: dict[str, EvidenceSource] = {
                "obs_query_logs": "logs",
                "obs_service_health": "health",
                "obs_check_env_config": "config",
            }
            ev_source = source_map.get(tool_name, "logs")
            if self._obs is None or self._mcp_client is None or not self._mcp_client.enabled:
                return finish(
                    source=ev_source,
                    ok=False,
                    artifact=f"mcp:{tool_name}:unavailable",
                    content="",
                    error="Observability MCP integration is not enabled.",
                )

            service = (args.get("service") or default_service or "").strip()
            if not service:
                return finish(
                    source=ev_source,
                    ok=False,
                    artifact=f"mcp:{tool_name}:missing-service",
                    content="",
                    error="Missing service identifier for observability lookup.",
                )

            try:
                if tool_name == "obs_query_logs":
                    raw_limit = args.get("limit", "20")
                    limit = int(raw_limit) if raw_limit.isdigit() else 20
                    res = await self._obs.query_app_logs(
                        service=service,
                        start_time=args.get("start_time"),
                        end_time=args.get("end_time"),
                        level=args.get("level"),
                        pattern=args.get("pattern"),
                        limit=limit,
                    )
                    return finish(
                        source="logs",
                        ok=True,
                        artifact=f"mcp:logs/{service}",
                        content=res.content,
                    )

                if tool_name == "obs_service_health":
                    res = await self._obs.get_service_health(service=service)
                    return finish(
                        source="health",
                        ok=True,
                        artifact=f"mcp:health/{service}",
                        content=res.content,
                    )

                if tool_name == "obs_check_env_config":
                    raw_keys = (
                        args.get("keys")
                        or args.get("config_key")
                        or args.get("variable")
                        or "PAYMENT_API_URL,TIMEOUT_SECONDS,LOG_LEVEL"
                    )
                    keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
                    res = await self._obs.check_env_config(service=service, keys=keys)
                    return finish(
                        source="config",
                        ok=True,
                        artifact=f"mcp:config/{service}",
                        content=res.content,
                    )
            except (IncidentIQError, ValueError) as exc:
                return finish(
                    source=ev_source,
                    ok=False,
                    artifact=f"mcp:{tool_name}/{service}",
                    content="",
                    error=redact_secrets(str(exc))[:400],
                )

        # --- GitHub read-only tools ---
        if self._github is None:
            return finish(
                source="github",
                ok=False,
                artifact="github:unavailable",
                content="",
                error="GitHub client is not configured.",
            )

        repo = (args.get("repo") or default_repo or "").strip()
        if not repo:
            return finish(
                source="github",
                ok=False,
                artifact="github:missing-repo",
                content="",
                error="Missing repository identifier for GitHub lookup.",
            )

        try:
            if tool_name == "github_recent_commits":
                path = args.get("path") or default_file
                commits = await self._github.list_recent_commits(repo, path=path, limit=5)
                artifact = f"github:{repo}/commits" + (f"?path={path}" if path else "")
                return finish(
                    source="github",
                    ok=True,
                    artifact=artifact,
                    content=json.dumps([c.model_dump(mode="json") for c in commits]),
                )

            if tool_name == "github_commit_diff":
                sha = (args.get("sha") or args.get("commit_sha") or default_sha or "").strip()
                if not sha:
                    return finish(
                        source="github",
                        ok=False,
                        artifact=f"github:{repo}/commit:missing-sha",
                        content="",
                        error="No commit SHA available to inspect diff.",
                    )
                detail = await self._github.get_commit_detail(repo, sha)
                return finish(
                    source="github",
                    ok=True,
                    artifact=f"github:{repo}@{detail.sha[:12]}",
                    content=detail.model_dump_json(),
                )

            if tool_name == "github_failed_runs":
                runs = await self._github.list_failed_workflow_runs(repo, limit=5)
                return finish(
                    source="github",
                    ok=True,
                    artifact=f"github:{repo}/actions/runs?status=failure",
                    content=json.dumps([r.model_dump(mode="json") for r in runs]),
                )

            if tool_name == "github_workflow_detail":
                run_id = (args.get("run_id") or default_run_id or "").strip()
                if not run_id:
                    return finish(
                        source="github",
                        ok=False,
                        artifact=f"github:{repo}/actions/run:missing-id",
                        content="",
                        error="No workflow run_id available.",
                    )
                wf = await self._github.get_workflow_run_detail(repo, run_id)
                return finish(
                    source="github",
                    ok=True,
                    artifact=f"github:{repo}/actions/runs/{wf.run.run_id}",
                    content=wf.model_dump_json(),
                )

            if tool_name == "github_file_content":
                path = (args.get("path") or args.get("file_path") or default_file or "").strip()
                if not path:
                    return finish(
                        source="github",
                        ok=False,
                        artifact=f"github:{repo}/contents:missing-path",
                        content="",
                        error="No file path available to inspect.",
                    )
                ref = args.get("ref") or default_sha
                file_obj = await self._github.get_file_content(repo, path, ref=ref)
                return finish(
                    source="github",
                    ok=True,
                    artifact=f"github:{repo}/{file_obj.path}" + (f"@{ref[:12]}" if ref else ""),
                    content=file_obj.model_dump_json(),
                )

        except (IncidentIQError, ValueError) as exc:
            return finish(
                source="github",
                ok=False,
                artifact=f"github:{repo}/{tool_name}",
                content="",
                error=redact_secrets(str(exc))[:400],
            )

        return finish(
            source="github",
            ok=False,
            artifact=f"tool:{tool_name}",
            content="",
            error=f"Tool '{tool_name}' is not allowlisted.",
        )

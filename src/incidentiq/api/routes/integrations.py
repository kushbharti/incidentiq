"""Integration health and repository-access validation endpoints (never expose secrets)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from incidentiq.api.dependencies import (
    get_app_settings,
    get_event_repo,
    get_github_client,
    get_incident_service,
    get_investigation_service,
    get_knowledge_base,
    get_mcp_client,
)
from incidentiq.core.config import Settings
from incidentiq.core.exceptions import IncidentIQError
from incidentiq.db.repositories import EventRepository
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.integrations.mcp.client import ObservabilityMCPClient
from incidentiq.rag.retrieval import HybridKnowledgeBase
from incidentiq.schemas.automation import (
    DemoRepoStatusResponse,
    GitHubRepoValidateRequest,
    GitHubRepoValidateResponse,
    IntegrationStatusItem,
)
from incidentiq.services.incident_service import IncidentService
from incidentiq.services.investigation_service import InvestigationService

router = APIRouter(prefix="/integrations", tags=["integrations"])


@router.get("/status", response_model=list[IntegrationStatusItem])
async def get_integrations_status(
    settings: Annotated[Settings, Depends(get_app_settings)],
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
    mcp_client: Annotated[ObservabilityMCPClient, Depends(get_mcp_client)],
    kb: Annotated[HybridKnowledgeBase, Depends(get_knowledge_base)],
) -> list[IntegrationStatusItem]:
    """Return truthful live status for all backend integrations without leaking secrets."""
    db_ok = incident_service.is_store_healthy()
    has_github_token = settings.github_read_token is not None
    has_llm_key = settings.openrouter_api_key is not None
    has_webhook_secret = settings.webhook_secret is not None

    mcp_status = "disabled"
    mcp_summary = "Observability MCP server is disabled."
    if mcp_client.enabled:
        try:
            await mcp_client.call_tool("get_service_health", {"service": "checkout"})
            mcp_status = "connected"
            mcp_summary = "FastMCP observability server responded to health check."
        except IncidentIQError as exc:
            mcp_status = "disconnected"
            mcp_summary = f"FastMCP server unreachable: {exc.message}"

    items: list[IntegrationStatusItem] = [
        IntegrationStatusItem(
            key="github",
            name="GitHub REST API (Read-Only)",
            category="vcs",
            status="configured" if has_github_token else "degraded",
            summary=(
                "Read-only token configured. Validate access for any repository below."
                if has_github_token
                else "No GITHUB_READ_TOKEN set (public repos only; lower rate limit)."
            ),
            details={
                "base_url": settings.github_api_base_url,
                "token_configured": "yes" if has_github_token else "no",
                "allowed_repos": (
                    ", ".join(settings.github_allowed_repos)
                    if settings.github_allowed_repos
                    else "all accessible"
                ),
            },
        ),
        IntegrationStatusItem(
            key="webhooks",
            name="GitHub Actions & Alert Webhooks",
            category="webhooks",
            status="connected" if has_webhook_secret else "configured",
            summary=(
                "HMAC-SHA256 verification active for /api/v1/webhooks/github and /api/v1/incidents."
                if settings.require_webhook_signature and has_webhook_secret
                else (
                    "Webhook secret configured; signature verification runs when headers are sent."
                    if has_webhook_secret
                    else "Running without WEBHOOK_SECRET (allowed only in dev/test)."
                )
            ),
            details={
                "require_signature": "yes" if settings.require_webhook_signature else "no",
                "auto_investigate_default": "yes" if settings.auto_investigate_on_webhook else "no",
                "replay_window_sec": str(settings.webhook_max_age_seconds),
            },
        ),
        IntegrationStatusItem(
            key="mcp_observability",
            name="Observability FastMCP Server",
            category="observability",
            status=mcp_status,  # type: ignore[arg-type]
            summary=mcp_summary,
            details={
                "url": settings.mcp_observability_url,
                "enabled": "yes" if mcp_client.enabled else "no",
                "allowlisted_services": "api, checkout, payments-db",
            },
        ),
        IntegrationStatusItem(
            key="openrouter",
            name="OpenRouter LLM Gateway",
            category="llm",
            status="configured" if has_llm_key else "disconnected",
            summary=(
                f"Configured model: {settings.openrouter_model}"
                if has_llm_key
                else "OPENROUTER_API_KEY is missing; investigations cannot invoke an LLM."
            ),
            details={
                "model": settings.openrouter_model,
                "max_tokens": str(settings.llm_max_tokens),
                "timeout_sec": str(settings.llm_timeout_seconds),
            },
        ),
        IntegrationStatusItem(
            key="postgresql",
            name="PostgreSQL + pgvector",
            category="database",
            status="connected" if db_ok else "disconnected",
            summary=(
                "Database connection healthy (stores incidents, events, rules, RAG, checkpoints)."
                if db_ok
                else "Database health check failed."
            ),
            details={
                "auto_create_tables": "yes" if settings.auto_create_tables else "no",
                "rag_chunks_loaded": str(kb.chunk_count),
            },
        ),
        IntegrationStatusItem(
            key="rag",
            name="Hybrid RAG (pgvector + BM25)",
            category="rag",
            status="connected" if settings.rag_enabled else "disabled",
            summary=(
                f"Indexed {kb.chunk_count} chunk(s) from {settings.rag_docs_dir}."
                if settings.rag_enabled
                else "RAG retrieval is disabled."
            ),
            details={
                "docs_dir": settings.rag_docs_dir,
                "top_k": str(settings.rag_top_k),
                "max_rewrites": str(settings.rag_max_rewrites),
            },
        ),
    ]
    return items


@router.post("/github/validate", response_model=GitHubRepoValidateResponse)
async def validate_github_repo_access(
    payload: GitHubRepoValidateRequest,
    github_client: Annotated[GitHubClient, Depends(get_github_client)],
) -> GitHubRepoValidateResponse:
    """Validate read-only GitHub API access to a repository by listing its latest commit."""
    try:
        commits = await github_client.list_recent_commits(payload.repo, limit=1)
        latest_sha = commits[0].sha if commits else None
        return GitHubRepoValidateResponse(
            repo=payload.repo.strip(),
            accessible=True,
            commit_count_checked=len(commits),
            latest_sha=latest_sha,
        )
    except (IncidentIQError, ValueError) as exc:
        return GitHubRepoValidateResponse(
            repo=payload.repo.strip(),
            accessible=False,
            error=str(exc),
        )


@router.get("/demo-status", response_model=DemoRepoStatusResponse)
async def get_demo_repo_status(
    repo: Annotated[str, Query(min_length=3, max_length=200, description="owner/repo")],
    github_client: Annotated[GitHubClient, Depends(get_github_client)],
    event_repo: Annotated[EventRepository, Depends(get_event_repo)],
    incident_service: Annotated[IncidentService, Depends(get_incident_service)],
    inv_service: Annotated[InvestigationService, Depends(get_investigation_service)],
) -> DemoRepoStatusResponse:
    """Return real CI, webhook event, and retained investigation status for a demo repository."""
    cleaned_repo = repo.strip()
    accessible = False
    repo_error: str | None = None
    try:
        await github_client.list_recent_commits(cleaned_repo, limit=1)
        accessible = True
    except (IncidentIQError, ValueError) as exc:
        repo_error = str(exc)

    all_events = event_repo.list_recent(source="github_actions", limit=100)
    repo_events = [e for e in all_events if e.repo_or_service.lower() == cleaned_repo.lower()]
    latest_event = repo_events[0] if repo_events else None

    # Latest CI run metadata from the newest completed workflow_run event.
    latest_ci = next(
        (e for e in repo_events if e.summary.get("conclusion") is not None),
        latest_event,
    )
    ci_summary = latest_ci.summary if latest_ci else {}

    incidents = [
        inc
        for inc in incident_service.list_incidents(limit=100)
        if (inc.repo or "").lower() == cleaned_repo.lower()
    ]
    incident_ids = {inc.incident_id for inc in incidents}
    repo_invs = [
        inv for inv in inv_service.list_investigations(limit=100) if inv.incident_id in incident_ids
    ]
    latest_inv = repo_invs[0] if repo_invs else None

    return DemoRepoStatusResponse(
        repo=cleaned_repo,
        repo_accessible=accessible,
        repo_error=repo_error,
        latest_event=latest_event,
        latest_ci_conclusion=str(ci_summary.get("conclusion"))
        if ci_summary.get("conclusion")
        else None,
        latest_ci_run_url=str(ci_summary.get("run_url")) if ci_summary.get("run_url") else None,
        latest_ci_run_id=str(ci_summary.get("run_id")) if ci_summary.get("run_id") else None,
        latest_ci_sha=str(ci_summary.get("commit_sha")) if ci_summary.get("commit_sha") else None,
        event_count=len(repo_events),
        failed_investigation_count=len(repo_invs),
        latest_investigation_id=latest_inv.investigation_id if latest_inv else None,
        latest_investigation_status=latest_inv.status if latest_inv else None,
        latest_investigation_outcome=latest_inv.outcome if latest_inv else None,
        latest_investigation_summary=(
            latest_inv.report.summary if latest_inv and latest_inv.report else None
        ),
    )

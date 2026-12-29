"""FastAPI application factory and ASGI entrypoint."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from incidentiq.api.routes import (
    approvals,
    automation,
    events,
    github,
    health,
    incidents,
    integrations,
    investigations,
    observability,
    rag,
)
from incidentiq.core.config import Settings, get_settings
from incidentiq.core.exceptions import register_exception_handlers
from incidentiq.core.logging import configure_logging, set_request_id
from incidentiq.db.repositories import (
    ApprovalRepository,
    AuditRepository,
    AutomationRuleRepository,
    EventRepository,
    InvestigationRepository,
    SQLAlchemyIncidentStore,
)
from incidentiq.db.session import DatabaseManager
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.integrations.mcp.client import ObservabilityMCPClient
from incidentiq.rag.retrieval import HybridKnowledgeBase
from incidentiq.services.incident_service import IncidentService, IncidentStore
from incidentiq.services.investigation_service import InvestigationService
from incidentiq.services.publish_adapters import PublishAdapter

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    incident_store: IncidentStore | None = None,
    github_client: GitHubClient | None = None,
    mcp_client: ObservabilityMCPClient | None = None,
    knowledge_base: HybridKnowledgeBase | None = None,
    publish_adapter: PublishAdapter | None = None,
    llm_client: StructuredLLMClient | None = None,
    db_manager_override: DatabaseManager | None = None,
    checkpointer_provider: Any | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings if settings is not None else get_settings()
    configure_logging(level=resolved_settings.log_level, json_output=resolved_settings.log_json)

    db_manager = (
        db_manager_override
        if db_manager_override is not None
        else DatabaseManager(resolved_settings.database_url)
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if resolved_settings.auto_create_tables and db_manager_override is None:
            db_manager.create_all()
        if resolved_settings.rag_enabled:
            if resolved_settings.rag_auto_ingest_on_startup:
                try:
                    summary = app.state.knowledge_base.ingest()
                    logger.info(
                        "Knowledge base hydrated on startup",
                        extra={
                            "total_chunks": summary.total_chunks,
                            "backend": summary.backend,
                        },
                    )
                except Exception as exc:
                    logger.warning("RAG startup ingestion skipped: %s", type(exc).__name__)
            else:
                try:
                    count = app.state.knowledge_base.hydrate_from_db()
                    logger.info(
                        "Knowledge base restored from PostgreSQL",
                        extra={"total_chunks": count},
                    )
                except Exception as exc:
                    logger.warning("RAG DB hydration skipped: %s", type(exc).__name__)
        logger.info(
            "Starting IncidentIQ service",
            extra={
                "app_env": resolved_settings.app_env,
                "version": resolved_settings.app_version,
                "require_webhook_signature": resolved_settings.require_webhook_signature,
                "require_approval_auth": resolved_settings.require_approval_auth,
                "auto_investigate_on_webhook": resolved_settings.auto_investigate_on_webhook,
            },
        )
        yield
        logger.info("Shutting down IncidentIQ service")
        db_manager.dispose()

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description="Autonomous, evidence-driven AI incident investigation service.",
        docs_url="/docs" if resolved_settings.app_env != "production" else None,
        redoc_url="/redoc" if resolved_settings.app_env != "production" else None,
        lifespan=lifespan,
    )

    store: IncidentStore = (
        incident_store if incident_store is not None else SQLAlchemyIncidentStore(db_manager)
    )
    incident_service = IncidentService(store=store)
    resolved_github = (
        github_client
        if github_client is not None
        else GitHubClient.from_settings(resolved_settings)
    )
    resolved_mcp = (
        mcp_client
        if mcp_client is not None
        else ObservabilityMCPClient.from_settings(resolved_settings)
    )
    resolved_kb = (
        knowledge_base
        if knowledge_base is not None
        else HybridKnowledgeBase(
            docs_dir=Path(resolved_settings.rag_docs_dir),
            db=db_manager if resolved_settings.rag_enabled else None,
        )
    )

    app.state.settings = resolved_settings
    app.state.db_manager = db_manager
    app.state.incident_service = incident_service
    app.state.event_repo = EventRepository(db_manager)
    app.state.rule_repo = AutomationRuleRepository(db_manager)
    app.state.github_client = resolved_github
    app.state.mcp_client = resolved_mcp
    app.state.knowledge_base = resolved_kb
    app.state.investigation_service = InvestigationService(
        settings=resolved_settings,
        incident_service=incident_service,
        investigation_repo=InvestigationRepository(db_manager),
        approval_repo=ApprovalRepository(db_manager),
        audit_repo=AuditRepository(db_manager),
        github_client=resolved_github,
        mcp_client=resolved_mcp,
        knowledge_base=resolved_kb,
        publish_adapter=publish_adapter,
        llm_client=llm_client,
        checkpointer_provider=checkpointer_provider,
    )

    if resolved_settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=[
                "Content-Type",
                "Authorization",
                "Idempotency-Key",
                "X-Request-ID",
                "X-Reviewer-ID",
                "X-Signature-256",
                "X-Hub-Signature-256",
                "X-GitHub-Event",
                "X-GitHub-Delivery",
                "X-Timestamp",
            ],
        )

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        incoming_id = request.headers.get("X-Request-ID")
        request_id = (
            incoming_id.strip()[:64] if incoming_id and incoming_id.strip() else str(uuid4())
        )
        request.state.request_id = request_id
        set_request_id(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "HTTP request processed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": duration_ms,
                },
            )
            set_request_id(None)
        response.headers["X-Request-ID"] = request_id
        return response

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(incidents.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(github.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(observability.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(rag.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(investigations.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(approvals.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(events.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(automation.router, prefix=resolved_settings.api_v1_prefix)
    app.include_router(integrations.router, prefix=resolved_settings.api_v1_prefix)

    return app


app = create_app()

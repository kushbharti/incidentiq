"""FastAPI dependency providers."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import Depends, Header, Request

from incidentiq.core.config import Settings
from incidentiq.core.exceptions import AuthenticationError
from incidentiq.db.repositories import AutomationRuleRepository, EventRepository
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.integrations.mcp.client import ObservabilityMCPClient
from incidentiq.rag.retrieval import HybridKnowledgeBase
from incidentiq.services.incident_service import IncidentService
from incidentiq.services.investigation_service import InvestigationService


def get_app_settings(request: Request) -> Settings:
    """Return Settings attached to the active FastAPI app state."""
    settings: Settings = request.app.state.settings
    return settings


def require_approval_auth(
    settings: Annotated[Settings, Depends(get_app_settings)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> None:
    """Enforce constant-time Bearer API-key authentication on human approval routes."""
    expected_secret = (
        settings.approval_api_key.get_secret_value() if settings.approval_api_key else ""
    )
    if not settings.require_approval_auth and not expected_secret:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Missing Bearer token for approval endpoint.")
    provided = authorization.removeprefix("Bearer ").strip()
    if not expected_secret or not hmac.compare_digest(expected_secret, provided):
        raise AuthenticationError("Invalid approval API key.")


def get_incident_service(request: Request) -> IncidentService:
    """Return the IncidentService attached to the active FastAPI app state."""
    service: IncidentService = request.app.state.incident_service
    return service


def get_github_client(request: Request) -> GitHubClient:
    """Return the read-only GitHubClient attached to the active FastAPI app state."""
    client: GitHubClient = request.app.state.github_client
    return client


def get_mcp_client(request: Request) -> ObservabilityMCPClient:
    """Return the read-only ObservabilityMCPClient attached to the active FastAPI app state."""
    client: ObservabilityMCPClient = request.app.state.mcp_client
    return client


def get_knowledge_base(request: Request) -> HybridKnowledgeBase:
    """Return the HybridKnowledgeBase attached to the active FastAPI app state."""
    kb: HybridKnowledgeBase = request.app.state.knowledge_base
    return kb


def get_investigation_service(request: Request) -> InvestigationService:
    """Return the InvestigationService attached to the active FastAPI app state."""
    service: InvestigationService = request.app.state.investigation_service
    return service


def get_event_repo(request: Request) -> EventRepository:
    """Return the EventRepository attached to the active FastAPI app state."""
    repo: EventRepository = request.app.state.event_repo
    return repo


def get_rule_repo(request: Request) -> AutomationRuleRepository:
    """Return the AutomationRuleRepository attached to the active FastAPI app state."""
    repo: AutomationRuleRepository = request.app.state.rule_repo
    return repo

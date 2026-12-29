"""Pydantic contracts for Incoming Events, Automation Rules, and Integrations."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

EventProcessingStatus = Literal[
    "received",
    "queued",
    "processed",
    "duplicate",
    "ignored",
    "failed",
]

AutomationEventSource = Literal[
    "github_actions",
    "monitoring",
    "github_issue",
    "all",
]

AutomationAction = Literal["auto_investigate"]


class IncomingEventRecord(BaseModel):
    """Observed external webhook/alert event tracked independently from investigations."""

    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    source: str
    event_type: str
    repo_or_service: str
    processing_status: EventProcessingStatus
    failure_reason: str | None = None
    incident_id: UUID | None = None
    investigation_id: UUID | None = None
    rule_id: UUID | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    received_at: datetime


class AutomationRuleCreate(BaseModel):
    """Request body to create a new event automation rule."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    enabled: bool = True
    event_source: AutomationEventSource = "github_actions"
    repo_or_service: str | None = Field(default=None, max_length=200)
    action: AutomationAction = "auto_investigate"


class AutomationRuleUpdate(BaseModel):
    """Partial update request body for toggling or updating an automation rule."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=160)
    enabled: bool | None = None
    event_source: AutomationEventSource | None = None
    repo_or_service: str | None = Field(default=None, max_length=200)


class AutomationRuleRecord(BaseModel):
    """Stored automation rule state including latest execution status."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str
    enabled: bool
    event_source: AutomationEventSource
    repo_or_service: str | None = None
    action: AutomationAction
    last_status: str | None = None
    last_investigation_id: UUID | None = None
    last_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class IntegrationStatusItem(BaseModel):
    """Truthful live status of one configured backend integration (never exposes secrets)."""

    model_config = ConfigDict(extra="forbid")

    key: str
    name: str
    category: Literal["vcs", "observability", "llm", "database", "webhooks", "rag"]
    status: Literal["connected", "configured", "degraded", "disconnected", "disabled"]
    summary: str
    details: dict[str, str] = Field(default_factory=dict)


class GitHubRepoValidateRequest(BaseModel):
    """Request to verify read-only access to a GitHub repository."""

    model_config = ConfigDict(extra="forbid")

    repo: str = Field(min_length=3, max_length=200)


class GitHubRepoValidateResponse(BaseModel):
    """Result of validating read-only access to a GitHub repository."""

    model_config = ConfigDict(extra="forbid")

    repo: str
    accessible: bool
    commit_count_checked: int = 0
    latest_sha: str | None = None
    error: str | None = None


class DemoRepoStatusResponse(BaseModel):
    """Truthful live view of a demo repository's latest CI, event, and investigation state."""

    model_config = ConfigDict(extra="forbid")

    repo: str
    repo_accessible: bool
    repo_error: str | None = None
    latest_event: IncomingEventRecord | None = None
    latest_ci_conclusion: str | None = None
    latest_ci_run_url: str | None = None
    latest_ci_run_id: str | None = None
    latest_ci_sha: str | None = None
    event_count: int = 0
    failed_investigation_count: int = 0
    latest_investigation_id: UUID | None = None
    latest_investigation_status: str | None = None
    latest_investigation_outcome: str | None = None
    latest_investigation_summary: str | None = None

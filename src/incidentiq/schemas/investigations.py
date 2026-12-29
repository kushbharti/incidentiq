"""Schemas for LangGraph investigation runs, lifecycle status, and reports."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from incidentiq.agents.state import (
    ApprovalStatus,
    ConfidenceLevel,
    EvidenceItem,
    HypothesisItem,
    InvestigationOutcome,
    InvestigationReport,
    InvestigationStatus,
    ToolCallRecord,
)


class InvestigationResult(BaseModel):
    """Complete result snapshot of a persisted incident investigation run."""

    model_config = ConfigDict(extra="forbid")

    investigation_id: UUID
    incident_id: UUID
    status: InvestigationStatus = "awaiting_approval"
    outcome: InvestigationOutcome
    confidence: ConfidenceLevel
    approval_status: ApprovalStatus = "pending"
    reviewer_id: str | None = None
    reviewer_feedback: str | None = None
    rejection_count: int = Field(default=0, ge=0)
    version: int = Field(default=1, ge=1)
    iteration_count: int = Field(ge=0)
    tool_call_count: int = Field(ge=0)
    duplicate_call_count: int = Field(ge=0)
    token_count: int = Field(ge=0)
    estimated_cost_usd: float = Field(ge=0.0)
    budget_exhausted_reason: str | None = None
    hypotheses: list[HypothesisItem] = Field(default_factory=list)
    evidence_log: list[EvidenceItem] = Field(default_factory=list)
    tool_history: list[ToolCallRecord] = Field(default_factory=list)
    report: InvestigationReport | None = None
    final_report: InvestigationReport | None = None
    publish_receipt: dict[str, Any] | None = None
    trace_events: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))

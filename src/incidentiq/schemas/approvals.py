"""Schemas for human-in-the-loop review decisions and audit history."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from incidentiq.agents.state import ApprovalStatus, InvestigationReport, InvestigationStatus

ApprovalAction = Literal["approve", "edit", "reject"]


class ApprovalDecisionRequest(BaseModel):
    """Authorized human decision submitted at the approval gate."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: ApprovalAction
    reviewer_id: str = Field(min_length=1, max_length=120)
    feedback: str | None = Field(default=None, max_length=2000)
    edited_report: InvestigationReport | None = None
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=160)

    @model_validator(mode="after")
    def validate_action_requirements(self) -> ApprovalDecisionRequest:
        if self.action == "edit" and self.edited_report is None:
            raise ValueError("edited_report is required when action='edit'.")
        if self.action == "reject" and not self.feedback:
            raise ValueError("feedback is required when action='reject'.")
        return self


class ApprovalDecisionResponse(BaseModel):
    """Result returned after applying a human approval, edit, or rejection."""

    model_config = ConfigDict(extra="forbid")

    investigation_id: UUID
    action: ApprovalAction
    status: InvestigationStatus
    approval_status: ApprovalStatus
    reviewer_id: str
    duplicate_request: bool = False
    publish_status: Literal["pending", "published", "skipped", "failed"] = "skipped"
    publish_receipt: dict[str, Any] | None = None
    rejection_count: int = Field(ge=0)
    version: int = Field(ge=1)
    final_report: InvestigationReport | None = None
    updated_at: datetime


class AuditLogEntry(BaseModel):
    """Immutable audit log entry returned by the audit trail endpoints."""

    model_config = ConfigDict(extra="forbid")

    id: str
    event_type: str
    actor: str
    details: dict[str, Any]
    investigation_id: str | None = None
    incident_id: str | None = None
    created_at: datetime

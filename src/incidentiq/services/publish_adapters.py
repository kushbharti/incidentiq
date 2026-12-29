"""Deterministic publication adapters strictly isolated from LLM tools.

Write actions are invoked ONLY by the post-approval publish node after authorization,
approval status checks, schema validation, and idempotency enforcement succeed.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from incidentiq.agents.state import InvestigationReport
from incidentiq.core.security import redact_secrets


class PublishAdapter(Protocol):
    """Contract for publishing an explicitly approved incident report."""

    async def publish_report(
        self,
        *,
        investigation_id: UUID,
        incident_id: UUID,
        report: InvestigationReport,
        reviewer_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Publish the approved report and return a structured receipt."""
        ...


class LocalAuditPublishAdapter:
    """Safe default adapter storing publish receipts locally without external side effects."""

    def __init__(self, *, target: str = "local_audit_log") -> None:
        self._target = target

    async def publish_report(
        self,
        *,
        investigation_id: UUID,
        incident_id: UUID,
        report: InvestigationReport,
        reviewer_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        sanitized_summary = redact_secrets(report.summary)[:240]
        return {
            "target": self._target,
            "mode": "dry_run_local",
            "idempotency_key": idempotency_key,
            "investigation_id": str(investigation_id),
            "incident_id": str(incident_id),
            "approved_by": reviewer_id,
            "summary_preview": sanitized_summary,
            "published_at": datetime.now(tz=UTC).isoformat(),
        }

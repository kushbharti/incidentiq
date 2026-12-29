"""Human approval gate and defense-in-depth publish node."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from incidentiq.agents.state import AgentState, InvestigationReport
from incidentiq.core.exceptions import AuthorizationError
from incidentiq.services.publish_adapters import PublishAdapter

logger = logging.getLogger(__name__)


async def approval_gate_node(state: AgentState) -> dict[str, Any]:
    """Pass-through gate paused BEFORE execution via LangGraph interrupt_before.

    Resumes only after ApprovalService verifies auth, records the decision, and updates state.
    """
    trace = list(state.get("trace_events", []))
    decision = state.get("approval", "pending")
    trace.append(f"approval_gate: resumed with decision='{decision}'")
    return {"trace_events": trace}


def make_publish_node(publish_adapter: PublishAdapter | None) -> Any:
    """Create the deterministic publish node enforcing explicit human approval."""

    async def publish_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        approval = state.get("approval", "pending")

        # Defense-in-depth: never publish unless explicitly approved or edited by a human.
        if approval not in {"approved", "edited"}:
            raise AuthorizationError(
                f"Refusing to publish investigation with approval='{approval}'."
            )

        selected_report: InvestigationReport | None = (
            state.get("edited_report") if approval == "edited" else state.get("report_draft")
        )
        if selected_report is None:
            trace.append("publish: failed (missing report payload)")
            return {"publish_status": "failed", "trace_events": trace}

        if publish_adapter is None:
            trace.append("publish: skipped (no publish adapter configured)")
            return {"publish_status": "skipped", "trace_events": trace}

        inv_id = UUID(str(state.get("investigation_id")))
        inc_id = UUID(str(state.get("incident_id")))
        reviewer_id = state.get("reviewer_id") or "unknown-reviewer"
        idempotency_key = f"publish:{inv_id}"

        receipt = await publish_adapter.publish_report(
            investigation_id=inv_id,
            incident_id=inc_id,
            report=selected_report,
            reviewer_id=reviewer_id,
            idempotency_key=idempotency_key,
        )
        trace.append(f"publish: completed via {receipt.get('target', 'adapter')}")
        return {
            "publish_status": "published",
            "publish_receipt": {str(k): str(v) for k, v in receipt.items()},
            "trace_events": trace,
        }

    return publish_node

"""Application service orchestrating durable LangGraph investigations and human review."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from incidentiq.agents.budgets import InvestigationBudget
from incidentiq.agents.graph import build_investigation_graph
from incidentiq.agents.state import AgentState, InvestigationReport
from incidentiq.agents.tools import ReadOnlyToolExecutor
from incidentiq.core.config import Settings
from incidentiq.core.exceptions import ConflictError, NotFoundError
from incidentiq.core.security import redact_secrets
from incidentiq.db.repositories import (
    ApprovalRepository,
    AuditRepository,
    InvestigationRepository,
)
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.integrations.llm.factory import StructuredLLMClient, create_llm_client
from incidentiq.integrations.mcp.client import ObservabilityMCPClient
from incidentiq.rag.retrieval import HybridKnowledgeBase
from incidentiq.schemas.approvals import ApprovalDecisionRequest, ApprovalDecisionResponse
from incidentiq.schemas.investigations import InvestigationResult
from incidentiq.services.incident_service import IncidentService
from incidentiq.services.publish_adapters import LocalAuditPublishAdapter, PublishAdapter


def _redact_report(report: InvestigationReport) -> InvestigationReport:
    """Apply secret redaction across editable text fields of an InvestigationReport."""
    return report.model_copy(
        update={
            "summary": redact_secrets(report.summary),
            "proposed_root_cause": (
                redact_secrets(report.proposed_root_cause) if report.proposed_root_cause else None
            ),
            "timeline": [redact_secrets(line) for line in report.timeline],
            "suggested_next_step": redact_secrets(report.suggested_next_step),
            "limitations": [redact_secrets(line) for line in report.limitations],
        }
    )


def _snapshot_from_state(
    *,
    investigation_id: UUID,
    incident_id: UUID,
    final_state: dict[str, Any],
    status: str,
    approval_status: str,
    reviewer_id: str | None = None,
    reviewer_feedback: str | None = None,
    rejection_count: int = 0,
    version: int = 1,
    final_report: InvestigationReport | None = None,
    publish_receipt: dict[str, Any] | None = None,
) -> InvestigationResult:
    now = datetime.now(tz=UTC)
    return InvestigationResult(
        investigation_id=investigation_id,
        incident_id=incident_id,
        status=status,  # type: ignore[arg-type]
        outcome=final_state.get("outcome", "inconclusive"),
        confidence=final_state.get("confidence", "none"),
        approval_status=approval_status,  # type: ignore[arg-type]
        reviewer_id=reviewer_id,
        reviewer_feedback=reviewer_feedback,
        rejection_count=rejection_count,
        version=version,
        iteration_count=int(final_state.get("iteration_count", 0)),
        tool_call_count=int(final_state.get("tool_call_count", 0)),
        duplicate_call_count=int(final_state.get("duplicate_call_count", 0)),
        token_count=int(final_state.get("token_count", 0)),
        estimated_cost_usd=float(final_state.get("estimated_cost_usd", 0.0)),
        budget_exhausted_reason=final_state.get("budget_exhausted_reason"),
        hypotheses=list(final_state.get("hypotheses", [])),
        evidence_log=list(final_state.get("evidence_log", [])),
        tool_history=list(final_state.get("tool_history", [])),
        report=final_state.get("report_draft"),
        final_report=final_report,
        publish_receipt=publish_receipt,
        trace_events=list(final_state.get("trace_events", [])),
        created_at=now,
        updated_at=now,
    )


class InvestigationService:
    """Runs durable investigations pausing at the human gate, persisted via SQLAlchemy."""

    def __init__(
        self,
        *,
        settings: Settings,
        incident_service: IncidentService,
        investigation_repo: InvestigationRepository,
        approval_repo: ApprovalRepository,
        audit_repo: AuditRepository,
        github_client: GitHubClient,
        mcp_client: ObservabilityMCPClient | None = None,
        knowledge_base: HybridKnowledgeBase | None = None,
        publish_adapter: PublishAdapter | None = None,
        llm_client: StructuredLLMClient | None = None,
        checkpointer_provider: Any | None = None,
    ) -> None:
        self._settings = settings
        self._incident_service = incident_service
        self._inv_repo = investigation_repo
        self._approval_repo = approval_repo
        self._audit_repo = audit_repo
        self._github_client = github_client
        self._mcp_client = mcp_client
        self._knowledge_base = knowledge_base
        self._publish_adapter = (
            publish_adapter if publish_adapter is not None else LocalAuditPublishAdapter()
        )
        self._llm_client = llm_client
        self._checkpointer_provider = checkpointer_provider

    @asynccontextmanager
    async def _open_checkpointer(self) -> AsyncIterator[Any]:
        if self._checkpointer_provider is not None:
            yield self._checkpointer_provider
            return
        async with AsyncPostgresSaver.from_conn_string(self._settings.psycopg_dsn) as saver:
            await saver.setup()
            yield saver

    def _resolve_llm(self) -> StructuredLLMClient:
        if self._llm_client is None:
            self._llm_client = create_llm_client(self._settings)
        return self._llm_client

    def _build_graph(self, llm: StructuredLLMClient, checkpointer: Any) -> Any:
        budget = InvestigationBudget.from_settings(self._settings)
        tool_executor = ReadOnlyToolExecutor(
            github_client=self._github_client,
            mcp_client=self._mcp_client,
        )
        return build_investigation_graph(
            llm=llm,
            tool_executor=tool_executor,
            budget=budget,
            knowledge_base=self._knowledge_base if self._settings.rag_enabled else None,
            rag_top_k=self._settings.rag_top_k,
            rag_max_rewrites=self._settings.rag_max_rewrites,
            rag_use_llm_grader=self._settings.rag_use_llm_grader,
            checkpointer=checkpointer,
            publish_adapter=self._publish_adapter,
            enable_human_gate=True,
            enable_followup=True,
            max_rejections=self._settings.max_human_rejections,
        )

    async def run_for_incident(self, incident_id: UUID) -> InvestigationResult:
        """Execute LangGraph until the human approval gate and persist checkpoint + DB record."""
        incident = self._incident_service.get_incident(incident_id)
        llm = self._resolve_llm()
        investigation_id = uuid4()
        thread_cfg: dict[str, Any] = {"configurable": {"thread_id": str(investigation_id)}}

        initial_state: AgentState = {
            "incident_id": str(incident.incident_id),
            "investigation_id": str(investigation_id),
            "service": incident.service,
            "repo": incident.repo,
            "commit_sha": incident.commit_sha,
            "run_id": incident.run_id,
            "raw_log": incident.raw_log or "",
            "fallback_error_message": incident.error_message,
            "approval": "pending",
            "rejection_count": 0,
            "publish_status": "pending",
        }

        async with self._open_checkpointer() as checkpointer:
            graph = self._build_graph(llm, checkpointer)
            final_state: dict[str, Any] = await graph.ainvoke(initial_state, config=thread_cfg)

        result = _snapshot_from_state(
            investigation_id=investigation_id,
            incident_id=incident.incident_id,
            final_state=final_state,
            status="awaiting_approval",
            approval_status="pending",
        )
        saved = self._inv_repo.save(result)
        self._audit_repo.record(
            event_type="investigation_paused_for_approval",
            actor="agent",
            investigation_id=investigation_id,
            incident_id=incident.incident_id,
            details={
                "outcome": saved.outcome,
                "confidence": saved.confidence,
                "tool_call_count": saved.tool_call_count,
                "token_count": saved.token_count,
            },
        )
        return saved

    def get_investigation(self, investigation_id: UUID) -> InvestigationResult:
        result = self._inv_repo.get(investigation_id)
        if result is None:
            raise NotFoundError(f"Investigation '{investigation_id}' was not found.")
        return result

    def list_investigations(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[InvestigationResult]:
        return self._inv_repo.list_by_status(status=status, limit=limit)

    def delete_investigation(self, investigation_id: UUID) -> None:
        self.get_investigation(investigation_id)
        deleted = self._inv_repo.delete(investigation_id)
        if not deleted:
            raise NotFoundError(f"Investigation '{investigation_id}' was not found.")

    def get_audit_trail(self, investigation_id: UUID) -> list[dict[str, Any]]:
        self.get_investigation(investigation_id)
        return self._audit_repo.list_for_investigation(investigation_id)

    def list_recent_audit(self, *, limit: int = 100) -> list[dict[str, Any]]:
        return self._audit_repo.list_recent(limit=limit)

    async def apply_decision(
        self,
        investigation_id: UUID,
        decision: ApprovalDecisionRequest,
        *,
        header_idempotency_key: str | None = None,
    ) -> ApprovalDecisionResponse:
        """Apply an authorized approve, edit, or reject decision and resume the graph safely."""
        current = self.get_investigation(investigation_id)
        effective_key = decision.idempotency_key or header_idempotency_key

        # 1. Explicit idempotency key replay returns prior decision without double-publishing.
        if effective_key:
            prior = self._approval_repo.get_by_idempotency_key(effective_key)
            if prior is not None:
                import json

                prior_receipt = (
                    json.loads(prior.publish_receipt_json) if prior.publish_receipt_json else None
                )
                return ApprovalDecisionResponse(
                    investigation_id=current.investigation_id,
                    action=prior.action,  # type: ignore[arg-type]
                    status=current.status,
                    approval_status=current.approval_status,
                    reviewer_id=prior.reviewer_id,
                    duplicate_request=True,
                    publish_status=prior.publish_status,  # type: ignore[arg-type]
                    publish_receipt=prior_receipt,
                    rejection_count=current.rejection_count,
                    version=current.version,
                    final_report=current.final_report,
                    updated_at=current.updated_at,
                )

        # 2. Prevent duplicate publication when retrying an already published investigation.
        if current.status == "published" and decision.action in {"approve", "edit"}:
            return ApprovalDecisionResponse(
                investigation_id=current.investigation_id,
                action=decision.action,
                status="published",
                approval_status=current.approval_status,
                reviewer_id=current.reviewer_id or decision.reviewer_id,
                duplicate_request=True,
                publish_status="published",
                publish_receipt=current.publish_receipt,
                rejection_count=current.rejection_count,
                version=current.version,
                final_report=current.final_report,
                updated_at=current.updated_at,
            )

        # 3. Only investigations awaiting human approval may be decided.
        if current.status != "awaiting_approval":
            raise ConflictError(
                f"Investigation status '{current.status}' cannot accept a review decision."
            )

        # 4. Optimistic concurrency check prevents stale UI tabs from overwriting decisions.
        if decision.expected_version is not None and decision.expected_version != current.version:
            raise ConflictError(
                f"Version conflict: expected {decision.expected_version}, "
                f"current {current.version}."
            )

        publish_idem_key = effective_key or f"publish:{investigation_id}"
        thread_cfg: dict[str, Any] = {"configurable": {"thread_id": str(investigation_id)}}
        llm = self._resolve_llm()

        if decision.action in {"approve", "edit"}:
            sanitized_edit = (
                _redact_report(decision.edited_report)
                if decision.action == "edit" and decision.edited_report is not None
                else None
            )
            approval_val = "edited" if decision.action == "edit" else "approved"
            state_update: dict[str, Any] = {
                "approval": approval_val,
                "reviewer_id": decision.reviewer_id,
                "reviewer_feedback": redact_secrets(decision.feedback)
                if decision.feedback
                else None,
            }
            if sanitized_edit is not None:
                state_update["edited_report"] = sanitized_edit

            async with self._open_checkpointer() as checkpointer:
                graph = self._build_graph(llm, checkpointer)
                await graph.aupdate_state(thread_cfg, state_update)
                resumed_state: dict[str, Any] = await graph.ainvoke(None, config=thread_cfg)

            final_report = sanitized_edit or resumed_state.get("report_draft") or current.report
            publish_status = resumed_state.get("publish_status", "skipped")
            publish_receipt = resumed_state.get("publish_receipt")
            new_status = "published" if publish_status == "published" else approval_val

            updated = _snapshot_from_state(
                investigation_id=investigation_id,
                incident_id=current.incident_id,
                final_state=resumed_state,
                status=new_status,
                approval_status=approval_val,
                reviewer_id=decision.reviewer_id,
                reviewer_feedback=state_update["reviewer_feedback"],
                rejection_count=current.rejection_count,
                version=current.version + 1,
                final_report=final_report,
                publish_receipt=publish_receipt,
            )
            saved = self._inv_repo.save(updated)
            self._approval_repo.create(
                investigation_id=investigation_id,
                action=decision.action,
                reviewer_id=decision.reviewer_id,
                feedback=state_update["reviewer_feedback"],
                edited_report_json=sanitized_edit.model_dump_json() if sanitized_edit else None,
                idempotency_key=publish_idem_key,
                publish_status=publish_status,
                publish_receipt=publish_receipt,
            )
            self._audit_repo.record(
                event_type=f"investigation_{new_status}",
                actor=decision.reviewer_id,
                investigation_id=investigation_id,
                incident_id=current.incident_id,
                details={
                    "action": decision.action,
                    "publish_status": publish_status,
                    "idempotency_key": publish_idem_key,
                },
            )
            return ApprovalDecisionResponse(
                investigation_id=saved.investigation_id,
                action=decision.action,
                status=saved.status,
                approval_status=saved.approval_status,
                reviewer_id=decision.reviewer_id,
                duplicate_request=False,
                publish_status=publish_status,
                publish_receipt=publish_receipt,
                rejection_count=saved.rejection_count,
                version=saved.version,
                final_report=saved.final_report,
                updated_at=saved.updated_at,
            )

        # --- Reject with feedback ---
        next_rejections = current.rejection_count + 1
        sanitized_feedback = redact_secrets(decision.feedback or "")
        reject_update: dict[str, Any] = {
            "approval": "rejected",
            "reviewer_id": decision.reviewer_id,
            "reviewer_feedback": sanitized_feedback,
            "rejection_count": next_rejections,
        }
        async with self._open_checkpointer() as checkpointer:
            graph = self._build_graph(llm, checkpointer)
            await graph.aupdate_state(thread_cfg, reject_update)
            resumed_state = await graph.ainvoke(None, config=thread_cfg)

        reached_cap = next_rejections >= self._settings.max_human_rejections
        new_status = "rejected" if reached_cap else "awaiting_approval"
        new_approval = "rejected" if reached_cap else "pending"

        updated = _snapshot_from_state(
            investigation_id=investigation_id,
            incident_id=current.incident_id,
            final_state=resumed_state,
            status=new_status,
            approval_status=new_approval,
            reviewer_id=decision.reviewer_id,
            reviewer_feedback=sanitized_feedback,
            rejection_count=next_rejections,
            version=current.version + 1,
            final_report=None,
            publish_receipt=None,
        )
        saved = self._inv_repo.save(updated)
        self._approval_repo.create(
            investigation_id=investigation_id,
            action="reject",
            reviewer_id=decision.reviewer_id,
            feedback=sanitized_feedback,
            edited_report_json=None,
            idempotency_key=effective_key,
            publish_status="skipped",
            publish_receipt=None,
        )
        self._audit_repo.record(
            event_type="investigation_rejected",
            actor=decision.reviewer_id,
            investigation_id=investigation_id,
            incident_id=current.incident_id,
            details={
                "rejection_count": next_rejections,
                "reached_cap": reached_cap,
                "feedback": sanitized_feedback,
            },
        )
        return ApprovalDecisionResponse(
            investigation_id=saved.investigation_id,
            action="reject",
            status=saved.status,
            approval_status=saved.approval_status,
            reviewer_id=decision.reviewer_id,
            duplicate_request=False,
            publish_status="skipped",
            publish_receipt=None,
            rejection_count=saved.rejection_count,
            version=saved.version,
            final_report=None,
            updated_at=saved.updated_at,
        )

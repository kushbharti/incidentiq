"""Typed LangGraph agent state and structured LLM output schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from incidentiq.schemas.incidents import ParsedIncident

EvidenceSource = Literal["github", "logs", "health", "config", "docs"]
HypothesisStatus = Literal["open", "supported", "refuted", "inconclusive"]
FalsifierObserved = Literal["yes", "no", "unclear"]
ConfidenceLevel = Literal["high", "medium", "low", "none"]
InvestigationOutcome = Literal["completed", "inconclusive", "failed"]
InvestigationStatus = Literal[
    "queued",
    "running",
    "awaiting_approval",
    "approved",
    "edited",
    "rejected",
    "published",
    "inconclusive",
    "failed",
]
ApprovalStatus = Literal["pending", "approved", "edited", "rejected"]
AllowedToolName = Literal[
    "github_recent_commits",
    "github_commit_diff",
    "github_failed_runs",
    "github_workflow_detail",
    "github_file_content",
    "obs_query_logs",
    "obs_service_health",
    "obs_check_env_config",
    "none",
]


class EvidenceItem(BaseModel):
    """Concrete, source-attributed piece of investigation evidence."""

    model_config = ConfigDict(extra="forbid")

    id: str
    source: EvidenceSource
    artifact: str
    summary: str
    supports: list[str] = Field(default_factory=list)
    refutes: list[str] = Field(default_factory=list)
    excerpt_redacted: str | None = None
    verified_log_quote: str | None = None
    verified_diff_quote: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))


class HypothesisItem(BaseModel):
    """Hypothesis tracked in the investigation ledger with a required falsifier."""

    model_config = ConfigDict(extra="forbid")

    id: str
    rank: int = Field(ge=1, le=10)
    claim: str = Field(min_length=1, max_length=500)
    falsifier: str = Field(min_length=1, max_length=500)
    target_file: str | None = Field(default=None, max_length=260)
    suggested_tool: AllowedToolName = "none"
    suggested_args: dict[str, str] = Field(default_factory=dict)
    status: HypothesisStatus = "open"
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    refuting_evidence_ids: list[str] = Field(default_factory=list)


class ToolCallRecord(BaseModel):
    """Audit record of a single tool invocation or guard block."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str
    args_hash: str
    status: Literal["ok", "error", "blocked_duplicate", "blocked_budget"]
    duration_ms: float = Field(ge=0.0)
    artifact: str = ""
    summary: str = ""


class ToolResultPayload(BaseModel):
    """Normalized result passed from verify node to update_ledger node."""

    model_config = ConfigDict(extra="forbid")

    hypothesis_id: str
    tool_name: str
    source: EvidenceSource
    artifact: str
    ok: bool
    content: str
    error: str | None = None


class InvestigationReport(BaseModel):
    """Structured final report produced at the end of an investigation run."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    outcome: InvestigationOutcome
    confidence: ConfidenceLevel
    proposed_root_cause: str | None = None
    timeline: list[str] = Field(default_factory=list)
    evidence_items: list[EvidenceItem] = Field(default_factory=list)
    refuted_hypotheses: list[str] = Field(default_factory=list)
    open_hypotheses: list[str] = Field(default_factory=list)
    documentation_note: str
    suggested_next_step: str
    limitations: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Strict Pydantic schemas for structured LLM outputs
# ---------------------------------------------------------------------------


class ProposedHypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim: str = Field(min_length=1, max_length=500)
    falsifier: str = Field(min_length=1, max_length=500)
    target_file: str = Field(min_length=1, max_length=260)
    suggested_tool: AllowedToolName = "none"
    suggested_args: dict[str, str] = Field(default_factory=dict)


class SameCauseOutput(BaseModel):
    """Result of checking whether tied supported hypotheses describe the same defect."""

    model_config = ConfigDict(extra="ignore")

    same_cause: bool
    reason: str = Field(min_length=1, max_length=400)


class HypothesizeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypotheses: list[ProposedHypothesis] = Field(min_length=1, max_length=4)


class EvidenceEvaluationOutput(BaseModel):
    """Factual evaluation findings; hypothesis status is derived deterministically in code."""

    model_config = ConfigDict(extra="forbid")

    falsifier_observed: FalsifierObserved
    direct_proof_observed: bool = False
    supporting_log_quote: str | None = Field(default=None, max_length=400)
    supporting_diff_quote: str | None = Field(default=None, max_length=400)
    refuting_quote: str | None = Field(default=None, max_length=400)
    refuted_absent_file: str | None = Field(default=None, max_length=200)
    summary: str = Field(min_length=1, max_length=800)


class ReportDraftOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = Field(min_length=1, max_length=1200)
    proposed_root_cause: str | None = Field(default=None, max_length=600)
    timeline: list[str] = Field(default_factory=list, max_length=15)
    suggested_next_step: str = Field(min_length=1, max_length=800)
    limitations: list[str] = Field(default_factory=list, max_length=10)


class AgentState(TypedDict, total=False):
    """State passed across LangGraph nodes for a single incident investigation."""

    incident_id: str
    investigation_id: str
    service: str
    repo: str | None
    commit_sha: str | None
    run_id: str | None
    raw_log: str
    fallback_error_message: str
    parsed: ParsedIncident
    rag_query: str
    rewrite_count: int
    retrieved_docs: list[dict[str, str]]
    retrieval_grade: Literal["relevant", "low", "empty"]
    documentation_note: str
    hypotheses: list[HypothesisItem]
    evidence_log: list[EvidenceItem]
    tool_history: list[ToolCallRecord]
    active_hypothesis_id: str | None
    last_tool_result: ToolResultPayload | None
    iteration_count: int
    tool_call_count: int
    duplicate_call_count: int
    token_count: int
    estimated_cost_usd: float
    started_at_monotonic: float
    budget_exhausted_reason: str | None
    ci_failure_lines: list[str]
    ci_changed_files: list[str]
    ci_diff_hunks: list[str]
    ci_logs_missing_reason: str | None
    ci_evidence_ready: bool
    followup_done: bool
    needs_followup: bool
    same_cause_winner_id: str | None
    same_cause_note: str | None
    outcome: InvestigationOutcome
    confidence: ConfidenceLevel
    report_draft: InvestigationReport | None
    approval: ApprovalStatus
    reviewer_id: str | None
    reviewer_feedback: str | None
    edited_report: InvestigationReport | None
    rejection_count: int
    publish_status: Literal["pending", "published", "skipped", "failed"]
    publish_receipt: dict[str, str] | None
    error_info: str | None
    trace_events: list[str]

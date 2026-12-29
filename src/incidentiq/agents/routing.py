"""Conditional edge routing functions for the LangGraph investigation workflow."""

from __future__ import annotations

from typing import Literal

from incidentiq.agents.state import AgentState


def route_after_grade(
    state: AgentState,
    *,
    max_rewrites: int = 2,
) -> Literal["rewrite_query", "fetch_ci_evidence"]:
    """Retry retrieval on low relevance until max_rewrites is exhausted."""
    grade = state.get("retrieval_grade", "empty")
    rewrite_count = state.get("rewrite_count", 0)
    if grade == "low" and rewrite_count < max_rewrites:
        return "rewrite_query"
    return "fetch_ci_evidence"


def route_after_ci_evidence(state: AgentState) -> Literal["hypothesize", "draft_report"]:
    """Abort to inconclusive report when required CI failure logs could not be retrieved."""
    if state.get("ci_logs_missing_reason"):
        return "draft_report"
    return "hypothesize"


def route_after_decide(state: AgentState) -> Literal["verify", "followup", "draft_report"]:
    """Continue open hypotheses, attempt a single follow-up pivot, or draft final report."""
    if state.get("error_info") or state.get("budget_exhausted_reason"):
        return "draft_report"

    hypotheses = state.get("hypotheses", [])
    has_open = any(h.status == "open" and h.suggested_tool != "none" for h in hypotheses)
    if has_open and state.get("active_hypothesis_id") is not None:
        return "verify"
    if state.get("needs_followup"):
        return "followup"
    return "draft_report"


def route_after_followup(state: AgentState) -> Literal["verify", "draft_report"]:
    """Verify the newly proposed follow-up hypothesis, or finalize report if none."""
    if state.get("active_hypothesis_id") is not None:
        return "verify"
    return "draft_report"


def route_after_approval_gate(
    state: AgentState,
    *,
    max_rejections: int = 2,
) -> Literal["publish", "hypothesize", "stop_rejected"]:
    """Route strictly BEFORE publish so rejected runs never touch publication logic."""
    approval = state.get("approval", "pending")
    if approval in {"approved", "edited"}:
        return "publish"
    if approval == "rejected":
        rejection_count = state.get("rejection_count", 0)
        if rejection_count < max_rejections:
            return "hypothesize"
    return "stop_rejected"

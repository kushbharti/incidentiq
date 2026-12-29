"""Ingest and deterministic triage nodes."""

from __future__ import annotations

import time
from typing import Any

from incidentiq.agents.state import AgentState
from incidentiq.parsing.log_parser import parse_incident_log


async def ingest_node(state: AgentState) -> dict[str, Any]:
    """Initialize counters, timing, and empty ledger collections for a new run."""
    trace = list(state.get("trace_events", []))
    trace.append("ingest: initialized investigation state")
    return {
        "hypotheses": list(state.get("hypotheses", [])),
        "evidence_log": list(state.get("evidence_log", [])),
        "tool_history": list(state.get("tool_history", [])),
        "retrieved_docs": list(state.get("retrieved_docs", [])),
        "iteration_count": state.get("iteration_count", 0),
        "tool_call_count": state.get("tool_call_count", 0),
        "duplicate_call_count": state.get("duplicate_call_count", 0),
        "token_count": state.get("token_count", 0),
        "estimated_cost_usd": state.get("estimated_cost_usd", 0.0),
        "started_at_monotonic": state.get("started_at_monotonic") or time.monotonic(),
        "budget_exhausted_reason": None,
        "trace_events": trace,
    }


async def triage_node(state: AgentState) -> dict[str, Any]:
    """Extract structured incident fields deterministically before calling any LLM."""
    parsed = parse_incident_log(
        raw_log=state.get("raw_log"),
        service=state.get("service", "unknown"),
        fallback_error_message=state.get("fallback_error_message"),
        repo=state.get("repo"),
        commit_sha=state.get("commit_sha"),
        run_id=state.get("run_id"),
    )
    trace = list(state.get("trace_events", []))
    trace.append(
        f"triage: category={parsed.error_category}, type={parsed.error_type or 'none'}, "
        f"file={parsed.primary_file or 'none'}"
    )
    return {"parsed": parsed, "trace_events": trace}

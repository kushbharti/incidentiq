"""Verification node executing one allowlisted read-only tool with guards."""

from __future__ import annotations

from typing import Any

from incidentiq.agents.budgets import (
    InvestigationBudget,
    check_budget_exhausted,
    hash_tool_call,
    is_duplicate_limit_exceeded,
)
from incidentiq.agents.state import AgentState, ToolCallRecord, ToolResultPayload
from incidentiq.agents.tools import ReadOnlyToolExecutor


def make_verify_node(
    tool_executor: ReadOnlyToolExecutor,
    budget: InvestigationBudget,
) -> Any:
    """Create the verify node guarded by duplicate-call and budget checks."""

    async def verify_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        history = list(state.get("tool_history", []))
        hypotheses = list(state.get("hypotheses", []))
        active_id = state.get("active_hypothesis_id")
        target = next((h for h in hypotheses if h.id == active_id), None)

        if target is None or target.suggested_tool == "none":
            trace.append("verify: no executable open hypothesis")
            return {"last_tool_result": None, "trace_events": trace}

        exhausted = check_budget_exhausted(state, budget)
        if exhausted is not None:
            trace.append(f"verify: blocked by budget ({exhausted})")
            return {
                "budget_exhausted_reason": exhausted,
                "last_tool_result": None,
                "trace_events": trace,
            }

        args = dict(target.suggested_args)
        args_hash = hash_tool_call(target.suggested_tool, args)
        if is_duplicate_limit_exceeded(
            history,
            target.suggested_tool,
            args_hash,
            max_repeated_calls=budget.max_repeated_tool_calls,
        ):
            history.append(
                ToolCallRecord(
                    tool_name=target.suggested_tool,
                    args_hash=args_hash,
                    status="blocked_duplicate",
                    duration_ms=0.0,
                    summary=f"Blocked repeated call for {target.id}.",
                )
            )
            trace.append(f"verify: blocked duplicate tool call {target.suggested_tool}")
            return {
                "tool_history": history,
                "duplicate_call_count": state.get("duplicate_call_count", 0) + 1,
                "last_tool_result": ToolResultPayload(
                    hypothesis_id=target.id,
                    tool_name=target.suggested_tool,
                    source="github",
                    artifact="blocked:duplicate",
                    ok=False,
                    content="",
                    error="Duplicate tool call blocked by loop guard.",
                ),
                "trace_events": trace,
            }

        parsed = state.get("parsed")
        result, duration_ms = await tool_executor.execute(
            hypothesis_id=target.id,
            tool_name=target.suggested_tool,
            args=args,
            default_repo=state.get("repo") or (parsed.repo if parsed else None),
            default_sha=state.get("commit_sha") or (parsed.commit_sha if parsed else None),
            default_run_id=state.get("run_id") or (parsed.run_id if parsed else None),
            default_file=parsed.primary_file if parsed else None,
            default_service=state.get("service") or (parsed.service if parsed else None),
        )
        history.append(
            ToolCallRecord(
                tool_name=target.suggested_tool,
                args_hash=args_hash,
                status="ok" if result.ok else "error",
                duration_ms=duration_ms,
                artifact=result.artifact,
                summary=result.error or "Tool call completed.",
            )
        )
        trace.append(
            f"verify: {target.id} -> {target.suggested_tool} "
            f"({'ok' if result.ok else 'error'}, {duration_ms}ms)"
        )
        return {
            "tool_history": history,
            "tool_call_count": state.get("tool_call_count", 0) + 1,
            "last_tool_result": result,
            "trace_events": trace,
        }

    return verify_node

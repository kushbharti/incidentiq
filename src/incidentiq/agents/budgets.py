"""Configurable safety budgets and duplicate-call detection for investigations."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from incidentiq.agents.state import AgentState, ToolCallRecord
from incidentiq.core.config import Settings

DEFAULT_COST_PER_1K_TOKENS_USD = 0.002


class InvestigationBudget(BaseModel):
    """Hard execution limits preventing runaway loops and cost spikes."""

    model_config = ConfigDict(extra="forbid")

    max_iterations: int = Field(default=6, ge=1, le=20)
    max_tool_calls: int = Field(default=10, ge=1, le=50)
    max_repeated_tool_calls: int = Field(default=1, ge=0, le=5)
    max_token_budget: int = Field(default=50_000, ge=1000, le=500_000)
    max_cost_usd: float = Field(default=0.50, ge=0.01, le=20.0)
    max_duration_seconds: int = Field(default=120, ge=5, le=900)

    @classmethod
    def from_settings(cls, settings: Settings) -> InvestigationBudget:
        return cls(
            max_iterations=settings.agent_max_iterations,
            max_tool_calls=settings.agent_max_tool_calls,
            max_repeated_tool_calls=settings.agent_max_repeated_tool_calls,
            max_token_budget=settings.agent_max_token_budget,
            max_cost_usd=settings.agent_max_cost_usd,
            max_duration_seconds=settings.agent_max_duration_seconds,
        )


def estimate_token_cost_usd(tokens: int) -> float:
    """Conservative blended cost estimate per 1K tokens."""
    return round((max(0, tokens) / 1000.0) * DEFAULT_COST_PER_1K_TOKENS_USD, 6)


def hash_tool_call(tool_name: str, args: Mapping[str, str]) -> str:
    """Produce a deterministic hash for duplicate tool-call detection."""
    canonical = json.dumps({"tool": tool_name, "args": dict(sorted(args.items()))}, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def is_duplicate_limit_exceeded(
    history: list[ToolCallRecord],
    tool_name: str,
    args_hash: str,
    *,
    max_repeated_calls: int,
) -> bool:
    """Return True if invoking (tool_name, args_hash) again exceeds max_repeated_calls."""
    prior_matches = sum(
        1
        for rec in history
        if rec.tool_name == tool_name
        and rec.args_hash == args_hash
        and rec.status in {"ok", "error"}
    )
    return prior_matches > max_repeated_calls


def check_budget_exhausted(
    state: AgentState,
    budget: InvestigationBudget,
    *,
    now_monotonic: float | None = None,
) -> str | None:
    """Return the first exceeded budget reason, or None if execution may continue."""
    if state.get("iteration_count", 0) >= budget.max_iterations:
        return f"Max investigation iterations reached ({budget.max_iterations})."
    if state.get("tool_call_count", 0) >= budget.max_tool_calls:
        return f"Max tool calls reached ({budget.max_tool_calls})."
    if state.get("token_count", 0) >= budget.max_token_budget:
        return f"Max token budget reached ({budget.max_token_budget})."
    if state.get("estimated_cost_usd", 0.0) >= budget.max_cost_usd:
        return f"Max estimated cost reached (${budget.max_cost_usd:.2f})."

    started = state.get("started_at_monotonic")
    if started is not None:
        current = time.monotonic() if now_monotonic is None else now_monotonic
        if (current - started) >= budget.max_duration_seconds:
            return f"Max duration reached ({budget.max_duration_seconds}s)."

    return None

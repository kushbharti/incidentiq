"""Hypothesis generation node producing 2-4 ranked causes with falsifiers."""

from __future__ import annotations

import logging
from typing import Any

from incidentiq.agents.budgets import estimate_token_cost_usd
from incidentiq.agents.state import (
    AgentState,
    HypothesisItem,
    HypothesizeOutput,
    ProposedHypothesis,
)
from incidentiq.core.security import redact_secrets
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.prompts.hypotheses import (
    FOLLOWUP_SYSTEM_PROMPT,
    HYPOTHESIZE_SYSTEM_PROMPT,
    build_followup_user_prompt,
    build_hypothesize_user_prompt,
)

logger = logging.getLogger(__name__)

_DEFAULT_MCP_SERVICES = frozenset({"api", "checkout", "payments-db"})


def build_tool_availability_note(
    state: AgentState,
    *,
    mcp_allowlisted_services: frozenset[str] = _DEFAULT_MCP_SERVICES,
) -> str:
    """Summarize which read-only tools are genuinely usable for the current incident."""
    parsed = state.get("parsed")
    repo = (state.get("repo") or (parsed.repo if parsed else None) or "").strip()
    sha = (state.get("commit_sha") or (parsed.commit_sha if parsed else None) or "").strip()
    run_id = (state.get("run_id") or (parsed.run_id if parsed else None) or "").strip()
    service = (state.get("service") or (parsed.service if parsed else None) or "").strip().lower()
    primary_file = (parsed.primary_file if parsed else None) or ""

    lines: list[str] = []
    if repo:
        lines.append(f"- GitHub repo '{repo}': github_recent_commits, github_failed_runs.")
        if sha:
            lines.append(f"- Commit SHA '{sha[:12]}': github_commit_diff.")
        else:
            lines.append("- No commit SHA provided: do NOT call github_commit_diff without a SHA.")
        if run_id:
            lines.append(f"- Workflow run_id '{run_id}': github_workflow_detail.")
        else:
            lines.append("- No workflow run_id provided: use github_failed_runs instead.")
        if primary_file:
            lines.append(f"- Candidate file path '{primary_file}': github_file_content.")
        else:
            lines.append(
                "- No primary file path extracted: only call github_file_content if known."
            )
    else:
        lines.append("- No GitHub repo provided: github_* tools are unavailable.")

    if service and service in mcp_allowlisted_services:
        lines.append(
            f"- Observability MCP tools ARE available for service '{service}': "
            "obs_check_env_config, obs_service_health, obs_query_logs."
        )
    else:
        allowed_list = ", ".join(sorted(mcp_allowlisted_services))
        lines.append(
            f"- Observability MCP tools do NOT have telemetry for service '{service or 'unknown'}' "
            f"(only configured for: {allowed_list}). Do NOT choose obs_* tools for this incident."
        )
    return "\n".join(lines)


def make_hypothesize_node(llm: StructuredLLMClient) -> Any:
    """Create the hypothesize node bound to the configured LLM client."""

    async def hypothesize_node(state: AgentState) -> dict[str, Any]:
        parsed = state.get("parsed")
        parsed_summary = parsed.model_dump_json() if parsed else "{}"
        raw_excerpt = redact_secrets(state.get("raw_log", ""))[:4_000]
        docs = state.get("retrieved_docs", [])
        docs_text = (
            "\n".join(f"[{d.get('source', 'doc')}] {d.get('content', '')}" for d in docs)
            if docs
            else state.get("documentation_note", "No prior documentation found.")
        )
        feedback = state.get("reviewer_feedback")
        if feedback:
            safe_fb = redact_secrets(feedback)
            docs_text = f"{docs_text}\n\nHuman reviewer feedback from prior rejection: {safe_fb}"

        tool_note = build_tool_availability_note(state)
        ci_parts: list[str] = []
        ci_lines = state.get("ci_failure_lines", [])
        ci_hunks = state.get("ci_diff_hunks", [])
        if ci_lines:
            ci_parts.append("Failed CI job log lines:\n" + "\n".join(ci_lines))
        if ci_hunks:
            ci_parts.append("Commit diff hunks:\n" + "\n\n".join(ci_hunks))
        ci_evidence_text = "\n\n".join(ci_parts)

        trace = list(state.get("trace_events", []))
        token_count = state.get("token_count", 0)
        cost = state.get("estimated_cost_usd", 0.0)

        try:
            output, used_tokens = await llm.generate_structured(
                system_prompt=HYPOTHESIZE_SYSTEM_PROMPT,
                user_prompt=build_hypothesize_user_prompt(
                    parsed_summary=parsed_summary,
                    raw_log_excerpt=raw_excerpt,
                    retrieved_docs_text=docs_text,
                    tool_availability_note=tool_note,
                    ci_evidence_text=ci_evidence_text,
                ),
                response_model=HypothesizeOutput,
            )
            token_count += used_tokens
            cost += estimate_token_cost_usd(used_tokens)
        except Exception as exc:
            detail = redact_secrets(str(exc))[:200]
            logger.warning("Hypothesis LLM call failed (%s): %s", type(exc).__name__, detail)
            trace.append(f"hypothesize: failed ({type(exc).__name__})")
            return {
                "hypotheses": [],
                "active_hypothesis_id": None,
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
                "error_info": f"Hypothesis generation failed ({type(exc).__name__}): {detail}",
                "trace_events": trace,
            }

        hypotheses = [
            HypothesisItem(
                id=f"H{idx}",
                rank=idx,
                claim=item.claim,
                falsifier=item.falsifier,
                target_file=item.target_file,
                suggested_tool=item.suggested_tool,
                suggested_args=dict(item.suggested_args),
                status="open",
            )
            for idx, item in enumerate(output.hypotheses, start=1)
        ]
        first_open = next(
            (h.id for h in hypotheses if h.status == "open" and h.suggested_tool != "none"),
            None,
        )
        trace.append(f"hypothesize: generated {len(hypotheses)} hypothesis(es)")
        return {
            "hypotheses": hypotheses,
            "active_hypothesis_id": first_open,
            "token_count": token_count,
            "estimated_cost_usd": round(cost, 6),
            "trace_events": trace,
        }

    return hypothesize_node


def make_followup_node(llm: StructuredLLMClient) -> Any:
    """Create a bounded single-step follow-up planner when initial hypotheses are inconclusive."""

    async def followup_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        hypotheses = list(state.get("hypotheses", []))
        evidence_log = state.get("evidence_log", [])
        parsed = state.get("parsed")
        token_count = state.get("token_count", 0)
        cost = state.get("estimated_cost_usd", 0.0)

        hyp_text = (
            "\n".join(
                f"- {h.id} [{h.status}] target_file={h.target_file or 'none'} "
                f"tool={h.suggested_tool} args={h.suggested_args} :: {h.claim}"
                for h in hypotheses
            )
            or "None"
        )
        ev_text = (
            "\n".join(f"- {e.id} [{e.source}] {e.artifact}: {e.summary}" for e in evidence_log)
            or "None"
        )
        tool_note = build_tool_availability_note(state)

        try:
            proposal, used_tokens = await llm.generate_structured(
                system_prompt=FOLLOWUP_SYSTEM_PROMPT,
                user_prompt=build_followup_user_prompt(
                    parsed_summary=parsed.model_dump_json() if parsed else "{}",
                    hypotheses_text=hyp_text,
                    evidence_text=ev_text,
                    tool_availability_note=tool_note,
                ),
                response_model=ProposedHypothesis,
            )
            token_count += used_tokens
            cost += estimate_token_cost_usd(used_tokens)
        except Exception as exc:
            detail = redact_secrets(str(exc))[:200]
            logger.warning("Follow-up LLM call failed (%s): %s", type(exc).__name__, detail)
            prev_err = state.get("error_info")
            msg = f"Follow-up planning failed ({type(exc).__name__}): {detail}"
            trace.append(f"followup: failed ({type(exc).__name__})")
            return {
                "followup_done": True,
                "needs_followup": False,
                "active_hypothesis_id": None,
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
                "error_info": f"{prev_err}; {msg}" if prev_err else msg,
                "trace_events": trace,
            }

        if proposal.suggested_tool == "none":
            trace.append("followup: no new untried evidence path")
            return {
                "followup_done": True,
                "needs_followup": False,
                "active_hypothesis_id": None,
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
                "trace_events": trace,
            }

        new_id = f"H{len(hypotheses) + 1}"
        hypotheses.append(
            HypothesisItem(
                id=new_id,
                rank=len(hypotheses) + 1,
                claim=proposal.claim,
                falsifier=proposal.falsifier,
                target_file=proposal.target_file,
                suggested_tool=proposal.suggested_tool,
                suggested_args=dict(proposal.suggested_args),
                status="open",
            )
        )
        trace.append(f"followup: added {new_id} ({proposal.suggested_tool})")
        return {
            "hypotheses": hypotheses,
            "followup_done": True,
            "needs_followup": False,
            "active_hypothesis_id": new_id,
            "token_count": token_count,
            "estimated_cost_usd": round(cost, 6),
            "trace_events": trace,
        }

    return followup_node

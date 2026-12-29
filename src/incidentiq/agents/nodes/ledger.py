"""Evidence ledger update node and budget/termination decision node."""

from __future__ import annotations

import logging
from typing import Any

from incidentiq.agents.budgets import (
    InvestigationBudget,
    check_budget_exhausted,
    estimate_token_cost_usd,
)
from incidentiq.agents.confidence import compute_outcome_and_confidence
from incidentiq.agents.state import (
    AgentState,
    EvidenceEvaluationOutput,
    EvidenceItem,
    FalsifierObserved,
    HypothesisItem,
    HypothesisStatus,
)
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.prompts.hypotheses import (
    EVALUATE_EVIDENCE_SYSTEM_PROMPT,
    build_evaluate_user_prompt,
)

logger = logging.getLogger(__name__)

MIN_SUPPORTING_QUOTE_CHARS = 6
_TRIVIAL_QUOTE_TOKENS = frozenset(
    {"fail", "failed", "failure", "error", "errors", "assert", "warning", "passed", "success"}
)


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def _unescape_newlines(text: str) -> str:
    return text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "\n")


def quote_exists_in_output(quote: str | None, tool_output: str) -> bool:
    """Verify every non-empty quoted line appears within a single line of tool_output."""
    if not quote or not tool_output:
        return False
    quote_lines = [
        _normalize_whitespace(line)
        for line in _unescape_newlines(quote).replace("\r\n", "\n").replace("\r", "\n").splitlines()
    ]
    non_empty_quote_lines = [line for line in quote_lines if line]
    if not non_empty_quote_lines:
        return False

    output_lines = [
        _normalize_whitespace(line)
        for line in _unescape_newlines(tool_output)
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .splitlines()
    ]
    non_empty_output_lines = [line for line in output_lines if line]
    if not non_empty_output_lines:
        return False

    for q_line in non_empty_quote_lines:
        if len(q_line) < MIN_SUPPORTING_QUOTE_CHARS or q_line.lower() in _TRIVIAL_QUOTE_TOKENS:
            return False
        if not any(q_line in out_line for out_line in non_empty_output_lines):
            return False
    return True


def derive_hypothesis_verdict(
    *,
    falsifier_observed: FalsifierObserved,
    direct_proof_observed: bool,
    supporting_quote: str | None,
    tool_output: str,
) -> tuple[HypothesisStatus, bool, bool, bool]:
    """Deterministically derive (status, is_supporting, is_refuting, quote_verified).

    Mapping:
      - falsifier_observed == "yes"                                -> refuted
      - falsifier_observed == "no" AND verified direct proof       -> supported
      - falsifier_observed == "no" AND no/unverified direct proof  -> inconclusive
      - falsifier_observed == "unclear"                            -> inconclusive
    """
    quote_verified = (
        quote_exists_in_output(supporting_quote, tool_output) if direct_proof_observed else False
    )
    if falsifier_observed == "yes":
        return "refuted", False, True, quote_verified
    if falsifier_observed == "no" and direct_proof_observed and quote_verified:
        return "supported", True, False, True
    return "inconclusive", False, False, quote_verified


def make_update_ledger_node(llm: StructuredLLMClient) -> Any:
    """Create the update_ledger node that records evidence and updates hypothesis status."""

    async def update_ledger_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        hypotheses: list[HypothesisItem] = [
            h.model_copy(deep=True) for h in state.get("hypotheses", [])
        ]
        evidence_log: list[EvidenceItem] = list(state.get("evidence_log", []))
        iteration = state.get("iteration_count", 0) + 1
        token_count = state.get("token_count", 0)
        cost = state.get("estimated_cost_usd", 0.0)
        result = state.get("last_tool_result")

        if result is None:
            trace.append(f"update_ledger: iteration {iteration}, no tool result to record")
            return {
                "iteration_count": iteration,
                "trace_events": trace,
            }

        target = next((h for h in hypotheses if h.id == result.hypothesis_id), None)
        if target is None:
            return {"iteration_count": iteration, "trace_events": trace}

        # Failed/blocked tool calls cannot confirm or refute a hypothesis.
        if not result.ok:
            target.status = "inconclusive"
            trace.append(
                f"update_ledger: {target.id} marked inconclusive (tool failed: {result.error})"
            )
            return {
                "hypotheses": hypotheses,
                "iteration_count": iteration,
                "trace_events": trace,
            }

        parsed = state.get("parsed")
        incident_summary = parsed.model_dump_json() if parsed else ""
        prior_evidence_text = "\n".join(
            f"- {e.id} [{e.source}] {e.artifact}: {e.summary}" for e in evidence_log
        )
        doc_note = state.get("documentation_note", "")

        try:
            evaluation, used_tokens = await llm.generate_structured(
                system_prompt=EVALUATE_EVIDENCE_SYSTEM_PROMPT,
                user_prompt=build_evaluate_user_prompt(
                    hypothesis_id=target.id,
                    claim=target.claim,
                    falsifier=target.falsifier,
                    tool_name=result.tool_name,
                    artifact=result.artifact,
                    tool_output=result.content,
                    incident_summary=incident_summary,
                    prior_evidence_text=prior_evidence_text,
                    documentation_note=doc_note,
                ),
                response_model=EvidenceEvaluationOutput,
            )
            token_count += used_tokens
            cost += estimate_token_cost_usd(used_tokens)
        except Exception as exc:
            logger.warning("Evidence evaluation LLM call failed: %s", type(exc).__name__)
            target.status = "inconclusive"
            trace.append(f"update_ledger: evaluation failed ({type(exc).__name__})")
            return {
                "hypotheses": hypotheses,
                "iteration_count": iteration,
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
                "trace_events": trace,
            }

        ev_id = f"E{len(evidence_log) + 1}"
        derived_status, is_supporting, is_refuting, quote_verified = derive_hypothesis_verdict(
            falsifier_observed=evaluation.falsifier_observed,
            direct_proof_observed=evaluation.direct_proof_observed,
            supporting_quote=evaluation.supporting_quote,
            tool_output=result.content,
        )
        summary_text = evaluation.summary
        if evaluation.direct_proof_observed and not quote_verified:
            summary_text = (
                f"{summary_text} [Note: claimed direct proof rejected — "
                "supporting quote was missing or not found verbatim in tool output.]"
            )
        supports = [target.id] if is_supporting else []
        refutes = [target.id] if is_refuting else []
        evidence_log.append(
            EvidenceItem(
                id=ev_id,
                source=result.source,
                artifact=result.artifact,
                summary=summary_text,
                supports=supports,
                refutes=refutes,
                excerpt_redacted=result.content[:500] or None,
            )
        )

        if is_supporting and ev_id not in target.supporting_evidence_ids:
            target.supporting_evidence_ids.append(ev_id)
        if is_refuting and ev_id not in target.refuting_evidence_ids:
            target.refuting_evidence_ids.append(ev_id)
        target.status = derived_status

        trace.append(
            f"update_ledger: recorded {ev_id} ({result.artifact}) "
            f"falsifier={evaluation.falsifier_observed} "
            f"proof={evaluation.direct_proof_observed and quote_verified} "
            f"-> {target.id}={target.status}"
        )
        return {
            "hypotheses": hypotheses,
            "evidence_log": evidence_log,
            "iteration_count": iteration,
            "token_count": token_count,
            "estimated_cost_usd": round(cost, 6),
            "trace_events": trace,
        }

    return update_ledger_node


def make_decide_node(
    budget: InvestigationBudget,
    *,
    enable_followup: bool = False,
) -> Any:
    """Create the decide node checking budget limits and selecting the next open hypothesis."""

    async def decide_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        hypotheses = state.get("hypotheses", [])
        evidence_log = state.get("evidence_log", [])

        exhausted = state.get("budget_exhausted_reason") or check_budget_exhausted(state, budget)
        if exhausted is not None:
            trace.append(f"decide: stopping ({exhausted})")
            return {
                "budget_exhausted_reason": exhausted,
                "active_hypothesis_id": None,
                "needs_followup": False,
                "trace_events": trace,
            }

        next_open = next(
            (h for h in hypotheses if h.status == "open" and h.suggested_tool != "none"),
            None,
        )
        # Keep checking open hypotheses so alternatives can be refuted or corroborated.
        if next_open is not None:
            trace.append(f"decide: continuing to verify {next_open.id}")
            return {
                "active_hypothesis_id": next_open.id,
                "needs_followup": False,
                "trace_events": trace,
            }

        outcome, confidence, winner = compute_outcome_and_confidence(
            hypotheses,
            evidence_log,
            budget_exhausted=False,
        )
        if (
            enable_followup
            and outcome == "inconclusive"
            and evidence_log
            and not state.get("followup_done", False)
        ):
            trace.append("decide: inconclusive after initial pass; attempting 1 follow-up pivot")
            return {
                "active_hypothesis_id": None,
                "needs_followup": True,
                "outcome": outcome,
                "confidence": confidence,
                "trace_events": trace,
            }

        trace.append(
            f"decide: done (outcome={outcome}, confidence={confidence}, "
            f"winner={winner.id if winner else 'none'})"
        )
        return {
            "active_hypothesis_id": None,
            "needs_followup": False,
            "outcome": outcome,
            "confidence": confidence,
            "trace_events": trace,
        }

    return decide_node

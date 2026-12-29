"""Report drafting node grounded strictly in the evidence ledger."""

from __future__ import annotations

import logging
from typing import Any

from incidentiq.agents.budgets import estimate_token_cost_usd
from incidentiq.agents.confidence import compute_outcome_and_confidence
from incidentiq.agents.state import AgentState, InvestigationReport, ReportDraftOutput
from incidentiq.core.security import redact_secrets
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.prompts.reporting import REPORT_SYSTEM_PROMPT, build_report_user_prompt

logger = logging.getLogger(__name__)


def make_draft_report_node(llm: StructuredLLMClient) -> Any:
    """Create the draft_report node using deterministic outcome/confidence rules."""

    async def draft_report_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        hypotheses = state.get("hypotheses", [])
        evidence_log = state.get("evidence_log", [])
        budget_reason = state.get("budget_exhausted_reason")
        doc_note = state.get("documentation_note", "No relevant prior documentation found.")
        parsed = state.get("parsed")
        token_count = state.get("token_count", 0)
        cost = state.get("estimated_cost_usd", 0.0)

        outcome, confidence, winner = compute_outcome_and_confidence(
            hypotheses,
            evidence_log,
            budget_exhausted=bool(budget_reason),
        )
        ci_missing_reason = state.get("ci_logs_missing_reason")
        if ci_missing_reason:
            outcome = "inconclusive"
            confidence = "none"
            winner = None
        elif state.get("error_info") and not hypotheses and not evidence_log:
            outcome = "failed"
            confidence = "none"

        refuted = [f"{h.id}: {h.claim}" for h in hypotheses if h.status == "refuted"]
        open_or_inc = [
            f"{h.id} ({h.status}): {h.claim}"
            for h in hypotheses
            if h.status in {"open", "inconclusive"}
        ]
        default_limitations: list[str] = []
        if ci_missing_reason:
            default_limitations.append(ci_missing_reason)
        if budget_reason:
            default_limitations.append(budget_reason)
        if state.get("error_info"):
            default_limitations.append(str(state["error_info"]))
        if outcome == "inconclusive":
            default_limitations.append(
                "Evidence was insufficient to confirm a single root cause reliably."
            )

        hyp_text = (
            "\n".join(
                f"- {h.id} [{h.status}] {h.claim} (falsifier: {h.falsifier})" for h in hypotheses
            )
            or "None"
        )
        ev_text = (
            "\n".join(f"- {e.id} [{e.source}] {e.artifact}: {e.summary}" for e in evidence_log)
            or "No tool evidence collected."
        )

        try:
            draft, used_tokens = await llm.generate_structured(
                system_prompt=REPORT_SYSTEM_PROMPT,
                user_prompt=build_report_user_prompt(
                    outcome=outcome,
                    confidence=confidence,
                    parsed_summary=parsed.model_dump_json() if parsed else "{}",
                    hypotheses_text=hyp_text,
                    evidence_text=ev_text,
                    documentation_note=doc_note,
                ),
                response_model=ReportDraftOutput,
            )
            token_count += used_tokens
            cost += estimate_token_cost_usd(used_tokens)
            report = InvestigationReport(
                summary=draft.summary,
                outcome=outcome,
                confidence=confidence,
                proposed_root_cause=(
                    draft.proposed_root_cause if outcome == "completed" and winner else None
                ),
                timeline=draft.timeline,
                evidence_items=evidence_log,
                refuted_hypotheses=refuted,
                open_hypotheses=open_or_inc,
                documentation_note=doc_note,
                suggested_next_step=draft.suggested_next_step,
                limitations=list(dict.fromkeys([*default_limitations, *draft.limitations])),
            )
        except Exception as exc:
            detail = redact_secrets(str(exc))[:200]
            logger.warning("Report drafting LLM call failed (%s): %s", type(exc).__name__, detail)
            fallback_root = winner.claim if outcome == "completed" and winner else None
            report = InvestigationReport(
                summary=(
                    f"Investigation finished with outcome '{outcome}' "
                    f"(confidence: {confidence}) based on {len(evidence_log)} evidence item(s)."
                ),
                outcome=outcome,
                confidence=confidence,
                proposed_root_cause=fallback_root,
                timeline=[],
                evidence_items=evidence_log,
                refuted_hypotheses=refuted,
                open_hypotheses=open_or_inc,
                documentation_note=doc_note,
                suggested_next_step=(
                    "Review collected evidence and manually inspect logs/commits."
                ),
                limitations=[
                    *default_limitations,
                    f"Report LLM unavailable ({type(exc).__name__}): {detail}",
                ],
            )

        trace.append(f"draft_report: outcome={report.outcome}, confidence={report.confidence}")
        return {
            "outcome": report.outcome,
            "confidence": report.confidence,
            "report_draft": report,
            "token_count": token_count,
            "estimated_cost_usd": round(cost, 6),
            "trace_events": trace,
        }

    return draft_report_node

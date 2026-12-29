"""Report drafting node grounded strictly in the evidence ledger."""

from __future__ import annotations

import logging
import re
from typing import Any

from incidentiq.agents.budgets import estimate_token_cost_usd
from incidentiq.agents.confidence import compute_outcome_and_confidence
from incidentiq.agents.nodes.ledger import quote_exists_in_output
from incidentiq.agents.state import AgentState, InvestigationReport, ReportDraftOutput
from incidentiq.core.security import redact_secrets
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.prompts.reporting import REPORT_SYSTEM_PROMPT, build_report_user_prompt

logger = logging.getLogger(__name__)

_HUNK_FILE_RE = re.compile(r"^file:\s+(\S+)", re.MULTILINE)
_HUNK_FUNC_RE = re.compile(
    r"^@@[^@]+@@\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)


def _is_test_file(path: str) -> bool:
    norm = path.strip().replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return False
    if any(seg in {"tests", "test", "__tests__", "spec"} for seg in parts[:-1]):
        return True
    name = parts[-1]
    return (
        name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", "_test.rs"))
        or ".test." in name
        or ".spec." in name
    )


def _extract_file_and_symbol(
    ci_diff_hunks: list[str], verified_diff_quote: str | None
) -> tuple[str | None, str | None]:
    if not ci_diff_hunks or not verified_diff_quote:
        return None, None
    matched = next(
        (h for h in ci_diff_hunks if quote_exists_in_output(verified_diff_quote, h)),
        None,
    )
    if not matched:
        return None, None
    file_match = _HUNK_FILE_RE.search(matched)
    func_match = _HUNK_FUNC_RE.search(matched)
    return (
        file_match.group(1) if file_match else None,
        func_match.group(1) if func_match else None,
    )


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
            merged_winner_id=state.get("same_cause_winner_id"),
        )
        ci_missing_reason = state.get("ci_logs_missing_reason")
        error_info = state.get("error_info")
        if error_info:
            outcome = "failed"
            confidence = "none"
            winner = None
        elif ci_missing_reason:
            outcome = "inconclusive"
            confidence = "none"
            winner = None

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
        ci_changed_files = list(state.get("ci_changed_files", []))
        tests_unchanged_note: str | None = None
        if (
            outcome == "completed"
            and winner is not None
            and ci_changed_files
            and not any(_is_test_file(f) for f in ci_changed_files)
        ):
            tests_unchanged_note = (
                "Assumes the existing tests reflect intended behavior "
                "(no test files were modified in this commit)."
            )
            default_limitations.append(tests_unchanged_note)
        same_cause_note = state.get("same_cause_note")
        if same_cause_note:
            default_limitations.append(same_cause_note)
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
        commit_sha = state.get("commit_sha") or (parsed.commit_sha if parsed else None) or ""
        ci_diff_hunks = list(state.get("ci_diff_hunks", []))
        ci_parts: list[str] = []
        if state.get("ci_changed_files"):
            ci_parts.append("Changed files: " + ", ".join(state.get("ci_changed_files", [])))
        if state.get("ci_failure_lines"):
            ci_parts.append("CI failure lines:\n" + "\n".join(state.get("ci_failure_lines", [])))
        if ci_diff_hunks:
            ci_parts.append("CI diff hunks:\n" + "\n\n".join(ci_diff_hunks))
        verified_log_q = next(
            (e.verified_log_quote for e in evidence_log if e.verified_log_quote), None
        )
        verified_diff_q = next(
            (e.verified_diff_quote for e in evidence_log if e.verified_diff_quote), None
        )
        cited_file, cited_symbol = _extract_file_and_symbol(ci_diff_hunks, verified_diff_q)
        if verified_log_q:
            ci_parts.append(f"Verified failing log quote: {verified_log_q}")
        if verified_diff_q:
            ci_parts.append(f"Verified diff hunk quote: {verified_diff_q}")
        ci_evidence_text = "\n\n".join(ci_parts)

        def _ensure_citations(text: str) -> str:
            """Guarantee completed CI reports cite SHA, file, symbol, log quote, and diff quote."""
            if outcome != "completed" or not winner:
                return text
            additions: list[str] = []
            if commit_sha and commit_sha[:7] not in text:
                additions.append(f"commit {commit_sha}")
            if cited_file and cited_file not in text:
                additions.append(f"file {cited_file}")
            if cited_symbol and cited_symbol not in text:
                additions.append(f"symbol {cited_symbol}")
            if verified_log_q and verified_log_q not in text:
                additions.append(f'log: "{verified_log_q}"')
            if verified_diff_q and verified_diff_q not in text:
                additions.append(f'diff: "{verified_diff_q}"')
            result_text = f"{text} Evidence: {'; '.join(additions)}." if additions else text
            if tests_unchanged_note and "intended behavior" not in result_text.lower():
                result_text = f"{result_text} {tests_unchanged_note}"
            return result_text

        # When an upstream LLM API error already failed the run, return a deterministic failed
        # report with the exact reason instead of making another failing API call.
        if error_info:
            report = InvestigationReport(
                summary=f"Investigation failed due to LLM API error: {error_info}",
                outcome="failed",
                confidence="none",
                proposed_root_cause=None,
                timeline=[],
                evidence_items=evidence_log,
                refuted_hypotheses=refuted,
                open_hypotheses=open_or_inc,
                documentation_note=doc_note,
                suggested_next_step=(
                    "Resolve the LLM API error (credits, rate limit, or timeout) and rerun."
                ),
                limitations=default_limitations,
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
                    commit_sha=commit_sha,
                    ci_evidence_text=ci_evidence_text,
                ),
                response_model=ReportDraftOutput,
            )
            token_count += used_tokens
            cost += estimate_token_cost_usd(used_tokens)
            report = InvestigationReport(
                summary=_ensure_citations(draft.summary),
                outcome=outcome,
                confidence=confidence,
                proposed_root_cause=(
                    _ensure_citations(draft.proposed_root_cause)
                    if outcome == "completed" and winner and draft.proposed_root_cause
                    else (
                        _ensure_citations(winner.claim)
                        if outcome == "completed" and winner
                        else None
                    )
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
            outcome = "failed"
            confidence = "none"
            winner = None
            report = InvestigationReport(
                summary=(
                    f"Investigation failed during report drafting ({type(exc).__name__}): {detail}"
                ),
                outcome="failed",
                confidence="none",
                proposed_root_cause=None,
                timeline=[],
                evidence_items=evidence_log,
                refuted_hypotheses=refuted,
                open_hypotheses=open_or_inc,
                documentation_note=doc_note,
                suggested_next_step=(
                    "Resolve the LLM API error (credits, rate limit, or timeout) and rerun."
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

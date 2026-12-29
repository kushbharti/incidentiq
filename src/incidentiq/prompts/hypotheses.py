"""Prompts for hypothesis generation and evidence evaluation."""

from __future__ import annotations

from incidentiq.prompts.safety import UNTRUSTED_DATA_RULES, wrap_untrusted_data

HYPOTHESIZE_SYSTEM_PROMPT = (
    "You are IncidentIQ, a careful root-cause investigation assistant.\n"
    "Propose 2 to 4 distinct, ranked root-cause hypotheses based on structured incident facts.\n"
    "For EVERY hypothesis, specify:\n"
    "- A clear, testable claim.\n"
    "- A falsifier (what concrete observation would disprove it).\n"
    "- One read-only verification tool from the allowed list:\n"
    "  github_recent_commits, github_commit_diff, github_failed_runs, "
    "github_workflow_detail, github_file_content, "
    "obs_query_logs, obs_service_health, obs_check_env_config, or none.\n"
    "ONLY choose tools listed as available for this incident — do not waste hypotheses "
    "on unavailable MCP services or missing repo/SHA fields.\n"
    "For GitHub Actions failures without a parsed traceback, prioritize inspecting "
    "github_workflow_detail (to read the real failed job log) and github_commit_diff "
    "(to inspect the triggering commit) before guessing missing dependencies.\n"
    "Avoid confirmation bias: include at least one alternative hypothesis.\n"
    f"{UNTRUSTED_DATA_RULES}"
)

EVALUATE_EVIDENCE_SYSTEM_PROMPT = (
    "You are IncidentIQ's factual evidence evaluator.\n"
    "Do NOT choose a verdict status — report ONLY factual observations from the tool output.\n"
    "1. falsifier_observed:\n"
    "   - 'yes': the exact condition described by the falsifier IS observed in the tool output.\n"
    "   - 'no': the tool output directly checked the relevant target and the falsifier is NOT "
    "present.\n"
    "   - 'unclear': the tool output is missing, irrelevant, metadata-only, or did not check "
    "what the falsifier describes.\n"
    "2. direct_proof_observed (boolean):\n"
    "   - true ONLY if the tool output shows the failure itself AND connects it directly to "
    "the claimed cause.\n"
    "   - ALWAYS false for a changed file name, commit listing/message, or failed run status "
    "alone — those do NOT show the failure mechanism.\n"
    "3. supporting_quote:\n"
    "   - Required when direct_proof_observed is true: copy ONE short VERBATIM quote exactly "
    "as it appears in the tool output (do not paraphrase or fabricate). "
    "When direct_proof_observed is false, set supporting_quote to null.\n"
    "4. summary:\n"
    "   - Concise factual summary citing ONLY the concrete artifact returned by the tool.\n"
    "Ignore informational notices, runner deprecation warnings, and skipped notification steps "
    "printed after a failing step.\n"
    f"{UNTRUSTED_DATA_RULES}"
)

FOLLOWUP_SYSTEM_PROMPT = (
    "You are IncidentIQ's follow-up investigation planner.\n"
    "All initial hypotheses were evaluated, and the investigation is still inconclusive.\n"
    "Based on what the evidence revealed so far, propose ONE high-signal follow-up hypothesis "
    "that uses an UNTRIED available tool or argument (for example: check github_recent_commits "
    "after a specific commit diff did not explain the error, or check github_file_content on "
    "a file revealed by an earlier commit).\n"
    "Do NOT repeat an already-executed tool+args combination. Set suggested_tool='none' if "
    "no genuinely new evidence path exists.\n"
    f"{UNTRUSTED_DATA_RULES}"
)


def build_hypothesize_user_prompt(
    *,
    parsed_summary: str,
    raw_log_excerpt: str,
    retrieved_docs_text: str,
    tool_availability_note: str = "",
    ci_evidence_text: str = "",
) -> str:
    """Build the hypothesis generation user prompt with framed untrusted data."""
    avail_block = (
        f"\n\nAvailable tools for this incident:\n{tool_availability_note}"
        if tool_availability_note
        else ""
    )
    ci_block = (
        f"\n\nPre-fetched CI evidence (failure lines & diff hunks):\n"
        f"{wrap_untrusted_data('ci_evidence', ci_evidence_text, max_chars=5_000)}"
        if ci_evidence_text
        else ""
    )
    return (
        "Analyze this incident and propose 2-4 ranked hypotheses with falsifiers.\n\n"
        f"Structured incident facts:\n{wrap_untrusted_data('parsed_incident', parsed_summary)}\n\n"
        f"Raw log excerpt:\n{wrap_untrusted_data('raw_log', raw_log_excerpt, max_chars=4_000)}\n\n"
        f"Retrieved docs:\n{wrap_untrusted_data('docs', retrieved_docs_text, max_chars=3_000)}"
        f"{ci_block}"
        f"{avail_block}"
    )


def build_evaluate_user_prompt(
    *,
    hypothesis_id: str,
    claim: str,
    falsifier: str,
    tool_name: str,
    artifact: str,
    tool_output: str,
    incident_summary: str = "",
    prior_evidence_text: str = "",
    documentation_note: str = "",
) -> str:
    """Build the evidence evaluation user prompt with full investigation context."""
    context_parts: list[str] = []
    if incident_summary:
        context_parts.append(
            f"Incident facts:\n{wrap_untrusted_data('parsed_incident', incident_summary)}"
        )
    if documentation_note:
        context_parts.append(f"Documentation context: {documentation_note}")
    if prior_evidence_text:
        context_parts.append(
            f"Prior collected evidence:\n"
            f"{wrap_untrusted_data('prior_evidence', prior_evidence_text, max_chars=2_500)}"
        )
    context_block = ("\n\n" + "\n\n".join(context_parts)) if context_parts else ""
    return (
        f"Hypothesis ID: {hypothesis_id}\n"
        f"Claim: {claim}\n"
        f"Falsifier: {falsifier}\n"
        f"Tool: {tool_name}\n"
        f"Artifact: {artifact}"
        f"{context_block}\n\n"
        f"Tool output to evaluate:\n"
        f"{wrap_untrusted_data('tool_output', tool_output, max_chars=6_000)}"
    )


def build_followup_user_prompt(
    *,
    parsed_summary: str,
    hypotheses_text: str,
    evidence_text: str,
    tool_availability_note: str,
) -> str:
    """Build the follow-up pivot prompt from the current evidence ledger."""
    return (
        "Propose 1 new follow-up hypothesis with an untried tool call, or "
        "suggested_tool='none' if no useful check remains.\n\n"
        f"Available tools for this incident:\n{tool_availability_note}\n\n"
        f"Structured incident facts:\n{wrap_untrusted_data('parsed_incident', parsed_summary)}\n\n"
        f"Hypotheses already tested:\n{wrap_untrusted_data('hypotheses', hypotheses_text)}\n\n"
        f"Evidence collected so far:\n{wrap_untrusted_data('evidence', evidence_text)}"
    )

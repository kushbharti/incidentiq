"""Prompts for hypothesis generation and evidence evaluation."""

from __future__ import annotations

from incidentiq.prompts.safety import UNTRUSTED_DATA_RULES, wrap_untrusted_data

HYPOTHESIZE_SYSTEM_PROMPT = (
    "You are IncidentIQ, a careful root-cause investigation assistant.\n"
    "Propose 2 to 4 distinct, ranked root-cause hypotheses based on structured incident facts.\n"
    "For EVERY hypothesis, specify:\n"
    "- A clear, testable claim.\n"
    "- A falsifier that is CHECKABLE WITH READ-ONLY EVIDENCE we can collect (commit diffs, "
    "changed file list, failed workflow job logs, repository file contents, or observability "
    "logs/config/health).\n"
    "- Write the falsifier as a DECLARATIVE condition that would DISPROVE the claim "
    "(e.g. 'The referenced file was not modified in the commit diff, or the log reports a "
    "different error'). NEVER write imperative instructions or questions such as 'Check if...', "
    "'Verify whether...', or 'Inspect...'.\n"
    "- target_file: the exact repo-relative file path this hypothesis blames "
    "(for example 'src/pkg/module.py' or 'pyproject.toml'). Use 'none' ONLY when the "
    "hypothesis does not blame any specific file.\n"
    "- STRICT BAN on uncheckable falsifiers: NEVER write falsifiers requiring reverting code, "
    "rerunning tests, changing test expectations, deploying, or testing in another environment.\n"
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
    "Do NOT choose a verdict status — report ONLY verifiable facts from the provided evidence "
    "(pre-fetched CI failure lines, CI diff hunks, changed file list, and tool output).\n"
    "Evaluate against the HYPOTHESIS CLAIM first, then set the fields consistently:\n"
    "1. direct_proof_observed (boolean):\n"
    "   - true ONLY if BOTH the failure log AND the commit diff (when CI evidence is present) "
    "show the failure itself AND directly prove THIS SPECIFIC hypothesis's claimed cause (not a "
    "different hypothesis, file, or component).\n"
    "   - If the diff proves a DIFFERENT cause than this hypothesis claims (for example, this "
    "hypothesis blames test expectations, workflow YAML, environment config, or dependencies, "
    "but the diff actually changed application logic in another file), direct_proof_observed "
    "MUST be false.\n"
    "   - ALWAYS false for a changed file name, commit listing/message, or failed run status "
    "alone.\n"
    "2. falsifier_observed:\n"
    "   - 'no': when direct_proof_observed is true, OR when the evidence checked the relevant "
    "target and does NOT contradict the hypothesis claim.\n"
    "   - 'yes': ONLY when the evidence genuinely DISPROVES the hypothesis claim (the claim "
    "itself is contradicted by the log/diff/changed files — NEVER set 'yes' when your own "
    "summary says the claim caused the failure, even if the falsifier text is awkwardly worded "
    "or says 'not present in the previous commit' or 'Check if...'). A failure line that relates "
    "to the hypothesis's target_file diff hunk CANNOT refute that hypothesis. A value or variable "
    "simply missing from the log is NOT proof of anything (set 'unclear'). Must supply "
    "refuting_quote verbatim OR refuted_absent_file when claiming a file was not modified.\n"
    "   - 'unclear': the evidence is missing, irrelevant, metadata-only, or cannot check the "
    "claim/falsifier (for example, any falsifier asking to revert or rerun code).\n"
    "3. supporting_log_quote & supporting_diff_quote:\n"
    "   - When direct_proof_observed is true on a CI failure, copy ONE short VERBATIM line "
    "from the CI failure lines into supporting_log_quote AND ONE short VERBATIM changed "
    "('+' or '-') line from the diff hunks into supporting_diff_quote (prefer the '+' line "
    "that introduced the defect when present). On non-CI incidents, copy a verbatim "
    "quote from tool_output into supporting_log_quote and leave supporting_diff_quote null.\n"
    "   - When direct_proof_observed is false, leave both null.\n"
    "4. refuting_quote & refuted_absent_file:\n"
    "   - When falsifier_observed is 'yes', provide a verbatim contradicting quote in "
    "refuting_quote, OR if the falsifier is an absence claim such as '<file> was not modified', "
    "put that filename into refuted_absent_file so code verifies it against changed files.\n"
    "5. summary:\n"
    "   - Concise factual summary citing exact file paths, function names, diff lines, and "
    "failing assertions when present.\n"
    "Ignore informational notices, runner deprecation warnings, and skipped notification steps.\n"
    f"{UNTRUSTED_DATA_RULES}"
)

FOLLOWUP_SYSTEM_PROMPT = (
    "You are IncidentIQ's follow-up investigation planner.\n"
    "All initial hypotheses were evaluated, and the investigation is still inconclusive.\n"
    "Based on what the evidence revealed so far, propose ONE high-signal follow-up hypothesis "
    "that uses an UNTRIED available tool or argument.\n"
    "- target_file: ALWAYS declare the exact repo-relative file path this hypothesis blames "
    "(or 'none' only if no specific file applies).\n"
    "- falsifier: write a READ-ONLY DECLARATIVE condition that would DISPROVE the claim "
    "(e.g. 'The referenced file was not modified in the commit diff, or the log reports a "
    "different error'). STRICT BAN on imperative instructions or questions such as "
    "'Check if...', 'Verify whether...', 'Inspect...', or asking to revert, rerun, or edit code.\n"
    "Do NOT repeat an already-executed tool+args combination. Set suggested_tool='none' if "
    "no genuinely new evidence path exists.\n"
    f"{UNTRUSTED_DATA_RULES}"
)

SAME_CAUSE_SYSTEM_PROMPT = (
    "You are IncidentIQ's duplicate-hypothesis reviewer.\n"
    "Multiple supported hypotheses cite the SAME target_file and diff hunk.\n"
    "Decide whether they describe the SAME underlying code defect in that file/hunk "
    "(same_cause=true — e.g. two phrasings of the same bug or its direct test assertion failure) "
    "or genuinely DISTINCT, incompatible root causes (same_cause=false — e.g. blaming "
    "unrelated logic vs claiming the change was not in the commit).\n"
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
    target_file: str | None = None,
    tool_name: str,
    artifact: str,
    tool_output: str,
    incident_summary: str = "",
    prior_evidence_text: str = "",
    documentation_note: str = "",
    ci_failure_lines_text: str = "",
    ci_diff_hunks_text: str = "",
    ci_changed_files_text: str = "",
) -> str:
    """Build the evidence evaluation user prompt with full investigation & CI context."""
    context_parts: list[str] = []
    if incident_summary:
        context_parts.append(
            f"Incident facts:\n{wrap_untrusted_data('parsed_incident', incident_summary)}"
        )
    if ci_failure_lines_text:
        context_parts.append(
            f"Pre-fetched CI failure lines:\n"
            f"{wrap_untrusted_data('ci_failure_lines', ci_failure_lines_text, max_chars=4_000)}"
        )
    if ci_changed_files_text:
        context_parts.append(
            f"Changed files in triggering commit:\n"
            f"{wrap_untrusted_data('ci_changed_files', ci_changed_files_text, max_chars=1_000)}"
        )
    if ci_diff_hunks_text:
        context_parts.append(
            f"Pre-fetched CI commit diff hunks:\n"
            f"{wrap_untrusted_data('ci_diff_hunks', ci_diff_hunks_text, max_chars=4_000)}"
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
        f"Target file: {target_file or 'none'}\n"
        f"Claim: {claim}\n"
        f"Falsifier: {falsifier}\n"
        f"Tool: {tool_name}\n"
        f"Artifact: {artifact}"
        f"{context_block}\n\n"
        f"Tool output to evaluate:\n"
        f"{wrap_untrusted_data('tool_output', tool_output, max_chars=6_000)}"
    )


def build_same_cause_user_prompt(
    *,
    shared_file: str,
    shared_hunk: str,
    hypotheses_text: str,
) -> str:
    """Build the prompt checking whether supported hypotheses refer to the same defect."""
    return (
        f"Shared target_file: {shared_file}\n\n"
        f"Shared diff hunk:\n{wrap_untrusted_data('shared_hunk', shared_hunk, max_chars=3_000)}\n\n"
        f"Supported hypotheses to compare:\n"
        f"{wrap_untrusted_data('hypotheses', hypotheses_text, max_chars=2_500)}"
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

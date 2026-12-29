"""Evidence ledger update node and budget/termination decision node."""

from __future__ import annotations

import logging
import re
from pathlib import Path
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
    SameCauseOutput,
)
from incidentiq.core.security import redact_secrets
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.prompts.hypotheses import (
    EVALUATE_EVIDENCE_SYSTEM_PROMPT,
    SAME_CAUSE_SYSTEM_PROMPT,
    build_evaluate_user_prompt,
    build_same_cause_user_prompt,
)

logger = logging.getLogger(__name__)

MIN_SUPPORTING_QUOTE_CHARS = 6
_TRIVIAL_QUOTE_TOKENS = frozenset(
    {"fail", "failed", "failure", "error", "errors", "assert", "warning", "passed", "success"}
)
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}|\d+\.\d+(?:\.\d+)*")
_FILE_MENTION_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\."
    r"(?:py|toml|yml|yaml|json|txt|cfg|ini|lock|js|ts|tsx|jsx|go|rs|java|rb|sql|sh)\b",
    re.IGNORECASE,
)
_HUNK_HEADER_FILE_RE = re.compile(r"^file:\s+(\S+)", re.MULTILINE)
_GENERIC_IDENTIFIERS = frozenset(
    {
        "return",
        "import",
        "from",
        "assert",
        "true",
        "false",
        "none",
        "null",
        "error",
        "errors",
        "exception",
        "fail",
        "failed",
        "failure",
        "failures",
        "test",
        "tests",
        "passed",
        "warning",
        "warnings",
        "file",
        "files",
        "line",
        "lines",
        "modified",
        "added",
        "deleted",
        "raise",
        "with",
        "self",
        "class",
        "async",
        "await",
        "where",
        "python",
        "pytest",
        "info",
        "debug",
        "value",
        "round",
        "main",
        "json",
        "text",
        "name",
        "status",
        "lint",
        "exit",
        "code",
        "process",
        "completed",
    }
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


def _extract_identifiers(text: str) -> set[str]:
    result: set[str] = set()
    for match in _IDENT_RE.findall(text):
        low = match.lower()
        if low in _GENERIC_IDENTIFIERS:
            continue
        result.add(low)
    return result


def is_file_absent_in_changes(filename: str | None, changed_files: list[str]) -> bool:
    """Verify in code that a claimed-absent file is not in the commit's changed_files list."""
    if not filename or not filename.strip() or not changed_files:
        return False
    target = filename.strip().replace("\\", "/").lower()
    target_base = Path(target).name
    for changed in changed_files:
        norm = changed.strip().replace("\\", "/").lower()
        if norm == target or Path(norm).name == target_base:
            return False
    return True


_GENERIC_STEMS = frozenset(
    {
        "service",
        "utils",
        "helper",
        "helpers",
        "config",
        "common",
        "types",
        "models",
        "schemas",
        "errors",
        "client",
        "server",
        "routes",
        "views",
        "index",
        "handler",
        "handlers",
        "manager",
        "module",
        "package",
    }
)


def quotes_are_related(
    *,
    log_quote: str,
    diff_quote: str,
    ci_failure_lines: list[str],
    ci_diff_hunks: list[str],
    ci_changed_files: list[str],
) -> bool:
    """Check in code that the failing log evidence and diff hunk share a concrete symbol/file."""
    # Scope to the matching diff hunk (which carries file path and `@@ ... def func(` header).
    matched_hunks = [h for h in ci_diff_hunks if quote_exists_in_output(diff_quote, h)]
    hunk_context = "\n".join(matched_hunks) if matched_hunks else diff_quote

    # Scope to the matching failure lines plus all extracted CI failure lines for context.
    log_context = "\n".join(ci_failure_lines) if ci_failure_lines else log_quote

    # 1. File basename/path overlap (e.g., pyproject.toml, service.py, requirements.txt)
    log_lower = log_context.lower()
    for file_path in ci_changed_files:
        base = Path(file_path).name.lower()
        stem = Path(file_path).stem.lower()
        if matched_hunks and file_path.lower() not in hunk_context.lower():
            continue
        if len(base) >= 4 and (file_path.lower() in log_lower or base in log_lower):
            return True
        if len(stem) >= 5 and stem not in _GENERIC_STEMS and stem in log_lower:
            return True

    # 2. Shared non-trivial identifier / function / version token overlap
    log_ids = _extract_identifiers(log_context) - _GENERIC_STEMS
    diff_ids = _extract_identifiers(hunk_context) - _GENERIC_STEMS
    return bool(log_ids & diff_ids)


def claim_matches_diff_files(
    *,
    claim: str,
    diff_quote: str,
    ci_diff_hunks: list[str],
) -> bool:
    """Reject CI support when the claim blames a specific file different from the diff hunk.

    If the claim mentions no file paths/names, returns True (prompt-level checks apply).
    """
    if not claim:
        return True
    mentioned = {m.replace("\\", "/").lower() for m in _FILE_MENTION_RE.findall(claim)}
    if not mentioned:
        return True
    matched_hunks = [h for h in ci_diff_hunks if quote_exists_in_output(diff_quote, h)]
    if not matched_hunks:
        return True
    hunk_files: set[str] = set()
    for hunk in matched_hunks:
        match = _HUNK_HEADER_FILE_RE.search(hunk)
        if match:
            fp = match.group(1).replace("\\", "/").lower()
            hunk_files.add(fp)
            hunk_files.add(Path(fp).name)
    if not hunk_files:
        return True
    for raw_name in mentioned:
        if raw_name in hunk_files or Path(raw_name).name in hunk_files:
            return True
    return False


_NO_TARGET_VALUES = frozenset({"", "none", "unknown", "n/a", "null"})


def _normalize_repo_path(path: str) -> str:
    norm = path.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lower()


def _resolve_changed_file(target_file: str | None, ci_changed_files: list[str]) -> str | None:
    """Resolve target_file to a unique path in ci_changed_files, or None if missing/ambiguous."""
    if not target_file or not ci_changed_files:
        return None
    norm_target = _normalize_repo_path(target_file)
    if norm_target in _NO_TARGET_VALUES:
        return None
    for changed in ci_changed_files:
        if _normalize_repo_path(changed) == norm_target:
            return changed
    target_base = Path(norm_target).name
    matches = [c for c in ci_changed_files if Path(_normalize_repo_path(c)).name == target_base]
    return matches[0] if len(matches) == 1 else None


def target_file_matches_diff_quote(
    *,
    target_file: str | None,
    diff_quote: str,
    ci_changed_files: list[str],
    ci_diff_hunks: list[str],
) -> tuple[bool, str | None]:
    """Require target_file to be in ci_changed_files and match the hunk with diff_quote."""
    if not ci_changed_files:
        return False, "Claimed proof rejected — no changed files available to verify target_file."
    resolved = _resolve_changed_file(target_file, ci_changed_files)
    if resolved is None:
        return (
            False,
            f"Claimed proof rejected — target_file '{target_file or 'none'}' is missing or not "
            "in the commit's changed files.",
        )
    if not ci_diff_hunks:
        return True, None
    resolved_norm = _normalize_repo_path(resolved)
    for hunk in ci_diff_hunks:
        match = _HUNK_HEADER_FILE_RE.search(hunk)
        if not match:
            continue
        if _normalize_repo_path(match.group(1)) == resolved_norm and quote_exists_in_output(
            diff_quote, hunk
        ):
            return True, None
    return (
        False,
        f"Claimed proof rejected — target_file '{resolved}' does not match the diff hunk "
        "containing the verified diff quote.",
    )


def find_shared_file_and_hunk(
    supported: list[HypothesisItem],
    evidence_log: list[EvidenceItem],
    ci_diff_hunks: list[str],
    ci_changed_files: list[str],
) -> tuple[str, str] | None:
    """Return (shared_file, shared_hunk) if all supported hypotheses share file and diff hunk."""
    if len(supported) < 2 or not ci_diff_hunks:
        return None
    evidence_by_id = {e.id: e for e in evidence_log}
    shared_file: str | None = None
    shared_hunk: str | None = None
    for hyp in supported:
        resolved = _resolve_changed_file(hyp.target_file, ci_changed_files)
        if resolved is None:
            return None
        resolved_norm = _normalize_repo_path(resolved)
        diff_quotes = [
            evidence_by_id[eid].verified_diff_quote
            for eid in hyp.supporting_evidence_ids
            if eid in evidence_by_id and evidence_by_id[eid].verified_diff_quote
        ]
        if not diff_quotes:
            return None
        matched_hunk = next(
            (
                h
                for h in ci_diff_hunks
                if (
                    (m := _HUNK_HEADER_FILE_RE.search(h))
                    and _normalize_repo_path(m.group(1)) == resolved_norm
                    and any(quote_exists_in_output(q, h) for q in diff_quotes)
                )
            ),
            None,
        )
        if matched_hunk is None:
            return None
        if shared_file is None:
            shared_file = resolved
            shared_hunk = matched_hunk
        elif _normalize_repo_path(shared_file) != resolved_norm or shared_hunk != matched_hunk:
            return None
    if shared_file is None or shared_hunk is None:
        return None
    return shared_file, shared_hunk


def derive_hypothesis_verdict(
    *,
    falsifier_observed: FalsifierObserved,
    direct_proof_observed: bool,
    supporting_log_quote: str | None,
    supporting_diff_quote: str | None = None,
    refuting_quote: str | None = None,
    refuted_absent_file: str | None = None,
    tool_output: str,
    claim: str = "",
    target_file: str | None = None,
    ci_failure_lines: list[str] | None = None,
    ci_diff_hunks: list[str] | None = None,
    ci_changed_files: list[str] | None = None,
) -> tuple[HypothesisStatus, bool, bool, bool, str | None]:
    """Deterministically derive (status, is_supporting, is_refuting, proof_verified, note).

    Rules:
      - refuted:   falsifier_observed == "yes" AND (verified refuting_quote OR code-checked
                   refuted_absent_file not in ci_changed_files). Otherwise inconclusive.
      - supported: falsifier_observed == "no" AND direct_proof_observed AND:
                     * CI mode: verified log quote AND verified diff quote AND related symbol/file.
                     * Non-CI mode: verified supporting_log_quote in tool_output.
      - otherwise: inconclusive.
    """
    log_lines = ci_failure_lines or []
    diff_hunks = ci_diff_hunks or []
    changed_files = ci_changed_files or []
    is_ci_mode = bool(log_lines or diff_hunks)

    log_corpus = "\n".join(log_lines) if log_lines else tool_output
    diff_corpus = "\n".join(diff_hunks) if diff_hunks else tool_output
    combined_corpus = "\n".join(part for part in (tool_output, log_corpus, diff_corpus) if part)

    if falsifier_observed == "yes":
        absence_verified = is_file_absent_in_changes(refuted_absent_file, changed_files)
        ref_quote_ok = quote_exists_in_output(refuting_quote, combined_corpus)
        if not absence_verified and not ref_quote_ok:
            return (
                "inconclusive",
                False,
                False,
                False,
                "Claimed refutation rejected — no verified contradicting quote or "
                "absent-file proof.",
            )
        # In CI mode, a failure line or diff line belonging to the hypothesis's own modified
        # target_file diff hunk cannot be used to refute that hypothesis.
        if is_ci_mode and not absence_verified and ref_quote_ok and refuting_quote is not None:
            resolved_target = _resolve_changed_file(target_file, changed_files)
            if resolved_target is not None:
                resolved_norm = _normalize_repo_path(resolved_target)
                target_hunks = [
                    h
                    for h in diff_hunks
                    if (m := _HUNK_HEADER_FILE_RE.search(h))
                    and _normalize_repo_path(m.group(1)) == resolved_norm
                ]
                if target_hunks:
                    quoted_from_target_hunk = any(
                        quote_exists_in_output(refuting_quote, h) for h in target_hunks
                    )
                    quoted_from_log = quote_exists_in_output(refuting_quote, log_corpus)
                    related_to_target = quoted_from_log and any(
                        quotes_are_related(
                            log_quote=refuting_quote,
                            diff_quote=h,
                            ci_failure_lines=[refuting_quote],
                            ci_diff_hunks=[h],
                            ci_changed_files=[resolved_target],
                        )
                        for h in target_hunks
                    )
                    if quoted_from_target_hunk or related_to_target:
                        return (
                            "inconclusive",
                            False,
                            False,
                            False,
                            f"Claimed refutation rejected — quoted line relates to target_file "
                            f"'{resolved_target}' diff hunk and cannot refute it.",
                        )
        return "refuted", False, True, False, None

    if falsifier_observed == "no" and direct_proof_observed:
        if is_ci_mode:
            log_ok = quote_exists_in_output(supporting_log_quote, log_corpus)
            diff_ok = quote_exists_in_output(supporting_diff_quote, diff_corpus)
            if not log_ok or not diff_ok:
                return (
                    "inconclusive",
                    False,
                    False,
                    False,
                    "Claimed proof rejected — CI support requires both a verified log quote "
                    "and a verified diff quote.",
                )
            assert supporting_log_quote is not None and supporting_diff_quote is not None
            tf_ok, tf_err = target_file_matches_diff_quote(
                target_file=target_file,
                diff_quote=supporting_diff_quote,
                ci_changed_files=changed_files,
                ci_diff_hunks=diff_hunks,
            )
            if not tf_ok:
                return "inconclusive", False, False, False, tf_err
            if not quotes_are_related(
                log_quote=supporting_log_quote,
                diff_quote=supporting_diff_quote,
                ci_failure_lines=log_lines,
                ci_diff_hunks=diff_hunks,
                ci_changed_files=changed_files,
            ):
                return (
                    "inconclusive",
                    False,
                    False,
                    False,
                    "Claimed proof rejected — log quote and diff quote share no related "
                    "function, file, or symbol.",
                )
            if not claim_matches_diff_files(
                claim=claim,
                diff_quote=supporting_diff_quote,
                ci_diff_hunks=diff_hunks,
            ):
                return (
                    "inconclusive",
                    False,
                    False,
                    False,
                    "Claimed proof rejected — hypothesis blames a different file than the "
                    "cited diff hunk.",
                )
            return "supported", True, False, True, None

        quote_ok = quote_exists_in_output(supporting_log_quote, tool_output)
        if quote_ok:
            return "supported", True, False, True, None
        return (
            "inconclusive",
            False,
            False,
            False,
            "Claimed direct proof rejected — supporting quote was missing or not found verbatim.",
        )

    return "inconclusive", False, False, False, None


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
        ci_failure_lines = list(state.get("ci_failure_lines", []))
        ci_diff_hunks = list(state.get("ci_diff_hunks", []))
        ci_changed_files = list(state.get("ci_changed_files", []))

        try:
            evaluation, used_tokens = await llm.generate_structured(
                system_prompt=EVALUATE_EVIDENCE_SYSTEM_PROMPT,
                user_prompt=build_evaluate_user_prompt(
                    hypothesis_id=target.id,
                    claim=target.claim,
                    falsifier=target.falsifier,
                    target_file=target.target_file,
                    tool_name=result.tool_name,
                    artifact=result.artifact,
                    tool_output=result.content,
                    incident_summary=incident_summary,
                    prior_evidence_text=prior_evidence_text,
                    documentation_note=doc_note,
                    ci_failure_lines_text="\n".join(ci_failure_lines),
                    ci_diff_hunks_text="\n\n".join(ci_diff_hunks),
                    ci_changed_files_text=", ".join(ci_changed_files),
                ),
                response_model=EvidenceEvaluationOutput,
            )
            token_count += used_tokens
            cost += estimate_token_cost_usd(used_tokens)
        except Exception as exc:
            detail = redact_secrets(str(exc))[:200]
            logger.warning(
                "Evidence evaluation LLM call failed (%s): %s", type(exc).__name__, detail
            )
            prev_err = state.get("error_info")
            msg = f"Evidence evaluation failed ({type(exc).__name__}): {detail}"
            target.status = "inconclusive"
            trace.append(f"update_ledger: evaluation failed ({type(exc).__name__})")
            return {
                "hypotheses": hypotheses,
                "iteration_count": iteration,
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
                "error_info": f"{prev_err}; {msg}" if prev_err else msg,
                "trace_events": trace,
            }

        ev_id = f"E{len(evidence_log) + 1}"
        derived_status, is_supporting, is_refuting, proof_verified, reject_note = (
            derive_hypothesis_verdict(
                falsifier_observed=evaluation.falsifier_observed,
                direct_proof_observed=evaluation.direct_proof_observed,
                supporting_log_quote=evaluation.supporting_log_quote,
                supporting_diff_quote=evaluation.supporting_diff_quote,
                refuting_quote=evaluation.refuting_quote,
                refuted_absent_file=evaluation.refuted_absent_file,
                tool_output=result.content,
                claim=target.claim,
                target_file=target.target_file,
                ci_failure_lines=ci_failure_lines,
                ci_diff_hunks=ci_diff_hunks,
                ci_changed_files=ci_changed_files,
            )
        )
        summary_text = (
            f"{evaluation.summary} [Note: {reject_note}]" if reject_note else evaluation.summary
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
                excerpt_redacted=result.content[:2_000] or None,
                verified_log_quote=evaluation.supporting_log_quote if proof_verified else None,
                verified_diff_quote=evaluation.supporting_diff_quote if proof_verified else None,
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
            f"proof={proof_verified} "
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
    llm: StructuredLLMClient | None = None,
) -> Any:
    """Create the decide node checking budget limits and selecting the next open hypothesis."""

    async def decide_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        hypotheses = state.get("hypotheses", [])
        evidence_log = state.get("evidence_log", [])
        token_count = state.get("token_count", 0)
        cost = state.get("estimated_cost_usd", 0.0)
        same_cause_winner_id = state.get("same_cause_winner_id")
        same_cause_note = state.get("same_cause_note")

        if state.get("error_info"):
            trace.append("decide: stopping due to LLM API error")
            return {
                "active_hypothesis_id": None,
                "needs_followup": False,
                "outcome": "failed",
                "confidence": "none",
                "trace_events": trace,
            }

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

        # Before treating tied supported hypotheses as competing causes, check whether they
        # share the exact same target_file and diff hunk and describe the same defect.
        supported = [h for h in hypotheses if h.status == "supported"]
        if len(supported) > 1 and llm is not None and same_cause_winner_id is None:
            shared = find_shared_file_and_hunk(
                supported,
                evidence_log,
                list(state.get("ci_diff_hunks", [])),
                list(state.get("ci_changed_files", [])),
            )
            if shared is not None:
                shared_file, shared_hunk = shared
                hyp_text = "\n".join(
                    f"- {h.id} (target_file={h.target_file}): {h.claim}" for h in supported
                )
                try:
                    sc_out, used_tokens = await llm.generate_structured(
                        system_prompt=SAME_CAUSE_SYSTEM_PROMPT,
                        user_prompt=build_same_cause_user_prompt(
                            shared_file=shared_file,
                            shared_hunk=shared_hunk,
                            hypotheses_text=hyp_text,
                        ),
                        response_model=SameCauseOutput,
                    )
                    token_count += used_tokens
                    cost += estimate_token_cost_usd(used_tokens)
                    if sc_out.same_cause:
                        ranked = sorted(
                            supported,
                            key=lambda h: (
                                len(h.supporting_evidence_ids) - len(h.refuting_evidence_ids),
                                -h.rank,
                            ),
                            reverse=True,
                        )
                        same_cause_winner_id = ranked[0].id
                        same_cause_note = (
                            f"Merged {', '.join(h.id for h in supported)} as same defect in "
                            f"{shared_file}: {sc_out.reason}"
                        )
                        trace.append(
                            f"decide: same-cause merge in {shared_file} -> "
                            f"winner={same_cause_winner_id}"
                        )
                    else:
                        trace.append(
                            f"decide: tied hypotheses in {shared_file} are distinct causes"
                        )
                except Exception as exc:
                    detail = redact_secrets(str(exc))[:200]
                    logger.warning(
                        "Same-cause check LLM call failed (%s): %s", type(exc).__name__, detail
                    )
                    prev_err = state.get("error_info")
                    msg = f"Same-cause check failed ({type(exc).__name__}): {detail}"
                    trace.append(f"decide: same-cause check failed ({type(exc).__name__})")
                    return {
                        "active_hypothesis_id": None,
                        "needs_followup": False,
                        "token_count": token_count,
                        "estimated_cost_usd": round(cost, 6),
                        "error_info": f"{prev_err}; {msg}" if prev_err else msg,
                        "outcome": "failed",
                        "confidence": "none",
                        "trace_events": trace,
                    }

        outcome, confidence, winner = compute_outcome_and_confidence(
            hypotheses,
            evidence_log,
            budget_exhausted=False,
            merged_winner_id=same_cause_winner_id,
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
                "same_cause_winner_id": same_cause_winner_id,
                "same_cause_note": same_cause_note,
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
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
            "same_cause_winner_id": same_cause_winner_id,
            "same_cause_note": same_cause_note,
            "token_count": token_count,
            "estimated_cost_usd": round(cost, 6),
            "outcome": outcome,
            "confidence": confidence,
            "trace_events": trace,
        }

    return decide_node

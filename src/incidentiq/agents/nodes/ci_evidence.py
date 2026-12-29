"""Mandatory pre-hypothesis CI evidence node fetching all failed job logs and diff hunks."""

from __future__ import annotations

import logging
import time
from typing import Any

from incidentiq.agents.budgets import hash_tool_call
from incidentiq.agents.state import AgentState, EvidenceItem, ToolCallRecord
from incidentiq.agents.tools import ReadOnlyToolExecutor
from incidentiq.core.exceptions import IncidentIQError
from incidentiq.core.security import redact_secrets
from incidentiq.parsing.ci_extractor import extract_diff_hunks, extract_failure_lines

logger = logging.getLogger(__name__)

MAX_CI_EVIDENCE_EXCERPT_CHARS = 2_000


def make_fetch_ci_evidence_node(tool_executor: ReadOnlyToolExecutor) -> Any:
    """Create the node that fetches ALL failed CI job logs and commit diff before hypothesizing."""

    async def fetch_ci_evidence_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        parsed = state.get("parsed")
        repo = (state.get("repo") or (parsed.repo if parsed else None) or "").strip()
        run_id = (state.get("run_id") or (parsed.run_id if parsed else None) or "").strip()
        commit_sha = (
            state.get("commit_sha") or (parsed.commit_sha if parsed else None) or ""
        ).strip()

        # Non-CI incidents (no repo+run_id) pass straight through to hypothesize.
        if not repo or not run_id:
            return {
                "ci_failure_lines": list(state.get("ci_failure_lines", [])),
                "ci_changed_files": list(state.get("ci_changed_files", [])),
                "ci_diff_hunks": list(state.get("ci_diff_hunks", [])),
                "ci_logs_missing_reason": None,
                "ci_evidence_ready": True,
                "trace_events": trace,
            }

        gh = tool_executor.github_client
        history = list(state.get("tool_history", []))
        evidence_log = list(state.get("evidence_log", []))
        tool_call_count = state.get("tool_call_count", 0)

        if gh is None:
            reason = f"CI logs unavailable for {repo} run {run_id}: GitHub client not configured."
            trace.append(f"fetch_ci_evidence: unavailable ({reason})")
            return {
                "ci_failure_lines": [],
                "ci_changed_files": [],
                "ci_diff_hunks": [],
                "ci_logs_missing_reason": reason,
                "ci_evidence_ready": False,
                "trace_events": trace,
            }

        # 1. Fetch workflow run details + logs for ALL failed jobs.
        started = time.perf_counter()
        wf_args = {"repo": repo, "run_id": run_id}
        wf_hash = hash_tool_call("github_workflow_detail", wf_args)
        failure_lines: list[str] = []
        missing_job_reasons: list[str] = []
        used_fallback = False

        try:
            wf_detail = await gh.get_workflow_run_detail(repo, run_id, include_logs=True)
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            failed_jobs = [job for job in wf_detail.jobs if job.conclusion == "failure"]

            for job in failed_jobs:
                if job.failed_log_excerpt and job.failed_log_excerpt.strip():
                    lines, fallback = extract_failure_lines(job.failed_log_excerpt)
                    if fallback:
                        used_fallback = True
                    failure_lines.extend(f"[{job.name}] {ln}" for ln in lines)
                else:
                    detail_why = job.log_warning or "empty or inaccessible job log"
                    missing_job_reasons.append(f"job '{job.name}' ({job.job_id}): {detail_why}")

            tool_call_count += 1
            history.append(
                ToolCallRecord(
                    tool_name="github_workflow_detail",
                    args_hash=wf_hash,
                    status="ok" if failure_lines else "error",
                    duration_ms=duration_ms,
                    artifact=f"github:{repo}/actions/runs/{wf_detail.run.run_id}",
                    summary=(
                        f"Fetched {len(failed_jobs)} failed job(s), "
                        f"extracted {len(failure_lines)} failure line(s)"
                        + (" (tail fallback)." if used_fallback else ".")
                    ),
                )
            )
        except (IncidentIQError, ValueError) as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            safe_err = redact_secrets(str(exc))[:300]
            reason = f"CI logs unavailable for {repo} run {run_id}: {safe_err}"
            tool_call_count += 1
            history.append(
                ToolCallRecord(
                    tool_name="github_workflow_detail",
                    args_hash=wf_hash,
                    status="error",
                    duration_ms=duration_ms,
                    artifact=f"github:{repo}/actions/runs/{run_id}",
                    summary=safe_err,
                )
            )
            trace.append(f"fetch_ci_evidence: failed ({safe_err})")
            return {
                "ci_failure_lines": [],
                "ci_changed_files": [],
                "ci_diff_hunks": [],
                "ci_logs_missing_reason": reason,
                "ci_evidence_ready": False,
                "tool_history": history,
                "tool_call_count": tool_call_count,
                "trace_events": trace,
            }

        if not failure_lines:
            if missing_job_reasons:
                reason = f"Failed job logs unavailable for {repo} run {run_id}: " + "; ".join(
                    missing_job_reasons
                )
            else:
                reason = f"No failed jobs with retrievable logs found for {repo} run {run_id}."
            trace.append(f"fetch_ci_evidence: logs unavailable ({reason[:140]})")
            return {
                "ci_failure_lines": [],
                "ci_changed_files": [],
                "ci_diff_hunks": [],
                "ci_logs_missing_reason": redact_secrets(reason)[:400],
                "ci_evidence_ready": False,
                "tool_history": history,
                "tool_call_count": tool_call_count,
                "trace_events": trace,
            }

        # Record the extracted CI failure log evidence immediately.
        log_ev_id = f"E{len(evidence_log) + 1}"
        log_excerpt = redact_secrets("\n".join(failure_lines))[:MAX_CI_EVIDENCE_EXCERPT_CHARS]
        evidence_log.append(
            EvidenceItem(
                id=log_ev_id,
                source="github",
                artifact=f"github:{repo}/actions/runs/{run_id}/logs",
                summary=(
                    f"Extracted {len(failure_lines)} failure line(s) from failed CI job(s)"
                    + (" using bounded log tail fallback." if used_fallback else ".")
                ),
                excerpt_redacted=log_excerpt or None,
            )
        )

        # 2. Best-effort commit diff hunk extraction when commit_sha is available.
        changed_files: list[str] = []
        diff_hunks: list[str] = []
        if commit_sha:
            diff_started = time.perf_counter()
            diff_args = {"repo": repo, "sha": commit_sha}
            diff_hash = hash_tool_call("github_commit_diff", diff_args)
            try:
                commit_detail = await gh.get_commit_detail(repo, commit_sha)
                diff_ms = round((time.perf_counter() - diff_started) * 1000, 2)
                changed_files, diff_hunks, truncated = extract_diff_hunks(commit_detail.files)
                tool_call_count += 1
                history.append(
                    ToolCallRecord(
                        tool_name="github_commit_diff",
                        args_hash=diff_hash,
                        status="ok",
                        duration_ms=diff_ms,
                        artifact=f"github:{repo}@{commit_detail.sha[:12]}",
                        summary=(
                            f"Extracted {len(changed_files)} changed file(s) "
                            f"and {len(diff_hunks)} diff hunk(s)"
                            + (" (truncated)." if truncated else ".")
                        ),
                    )
                )
                diff_ev_id = f"E{len(evidence_log) + 1}"
                diff_excerpt = redact_secrets("\n\n".join(diff_hunks))[
                    :MAX_CI_EVIDENCE_EXCERPT_CHARS
                ]
                evidence_log.append(
                    EvidenceItem(
                        id=diff_ev_id,
                        source="github",
                        artifact=f"github:{repo}@{commit_detail.sha[:12]}",
                        summary=(
                            f"Changed file(s) in {commit_detail.sha[:12]}: "
                            + (", ".join(changed_files[:10]) if changed_files else "none")
                        ),
                        excerpt_redacted=diff_excerpt or None,
                    )
                )
            except (IncidentIQError, ValueError) as exc:
                diff_ms = round((time.perf_counter() - diff_started) * 1000, 2)
                safe_err = redact_secrets(str(exc))[:300]
                tool_call_count += 1
                history.append(
                    ToolCallRecord(
                        tool_name="github_commit_diff",
                        args_hash=diff_hash,
                        status="error",
                        duration_ms=diff_ms,
                        artifact=f"github:{repo}@{commit_sha[:12]}",
                        summary=safe_err,
                    )
                )
                logger.warning("CI commit diff fetch failed for %s@%s", repo, commit_sha[:12])

        partial_note = (
            f" (partial: {'; '.join(missing_job_reasons)})" if missing_job_reasons else ""
        )
        trace.append(
            f"fetch_ci_evidence: {len(failure_lines)} failure line(s), "
            f"{len(diff_hunks)} diff hunk(s){partial_note}"
        )
        return {
            "ci_failure_lines": failure_lines,
            "ci_changed_files": changed_files,
            "ci_diff_hunks": diff_hunks,
            "ci_logs_missing_reason": None,
            "ci_evidence_ready": True,
            "evidence_log": evidence_log,
            "tool_history": history,
            "tool_call_count": tool_call_count,
            "trace_events": trace,
        }

    return fetch_ci_evidence_node

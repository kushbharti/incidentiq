"""Unit and graph tests for Phase 2 mandatory CI evidence fetching and extraction."""

from __future__ import annotations

import httpx

from incidentiq.agents.graph import build_investigation_graph
from incidentiq.agents.state import ReportDraftOutput
from incidentiq.agents.tools import ReadOnlyToolExecutor
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.integrations.github.schemas import GitHubFileDiff
from incidentiq.parsing.ci_extractor import extract_diff_hunks, extract_failure_lines


class _UnusedHypothesizeLLM:
    """Fails the test if hypothesize is called when CI logs are unavailable."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[object],
    ) -> tuple[object, int]:
        name = response_model.__name__
        self.calls.append(name)
        if name == "ReportDraftOutput":
            return (
                ReportDraftOutput(
                    summary="CI logs were unavailable; investigation is inconclusive.",
                    proposed_root_cause=None,
                    timeline=[],
                    suggested_next_step="Configure GITHUB_READ_TOKEN and retry.",
                    limitations=[],
                ),
                15,
            )
        raise AssertionError(f"Unexpected LLM call '{name}' when CI logs are missing.")


def test_extract_failure_lines_pytest_assertion_and_secret_redaction() -> None:
    log = (
        "2026-12-28T17:04:55Z ##[group]Run pytest\n"
        "2026-12-28T17:04:56Z tests/test_app.py::test_health PASSED\n"
        "2026-12-28T17:04:56Z tests/test_app.py::test_calc FAILED\n"
        "2026-12-28T17:04:56Z === FAILURES ===\n"
        "2026-12-28T17:04:56Z E   assert 110.0 == 90.0\n"
        "2026-12-28T17:04:56Z token=ghp_superSecretTokenValue12345678\n"
        "2026-12-28T17:04:56Z Node.js 20 is deprecated.\n"
    )
    lines, used_fallback = extract_failure_lines(log)
    joined = "\n".join(lines)
    assert used_fallback is False
    assert "assert 110.0 == 90.0" in joined
    assert "test_calc FAILED" in joined
    assert "ghp_superSecretTokenValue12345678" not in joined
    assert "Node.js 20 is deprecated" not in joined


def test_extract_failure_lines_dependency_install_and_tail_fallback() -> None:
    dep_log = (
        "Collecting fastapi==999.999.999\n"
        "ERROR: No matching distribution found for fastapi==999.999.999\n"
        "Process completed with exit code 1.\n"
    )
    dep_lines, dep_fallback = extract_failure_lines(dep_log)
    assert dep_fallback is False
    assert any("No matching distribution found" in ln for ln in dep_lines)

    # Generic non-pytest output with no known marker uses bounded tail fallback.
    generic_log = "\n".join(f"build step line {i}" for i in range(1, 101))
    fb_lines, used_fallback = extract_failure_lines(generic_log, max_lines=10)
    assert used_fallback is True
    assert len(fb_lines) == 10
    assert fb_lines[-1] == "build step line 100"


def test_extract_diff_hunks_redacts_and_caps() -> None:
    files = [
        GitHubFileDiff(
            filename="src/service.py",
            status="modified",
            additions=1,
            deletions=1,
            changes=2,
            patch="-return subtotal - discount\n+return subtotal + discount",
        ),
        GitHubFileDiff(
            filename="config.py",
            status="modified",
            additions=1,
            deletions=0,
            changes=1,
            patch="+API_KEY=sk-proj-secretValue1234567890",
        ),
    ]
    changed, hunks, truncated = extract_diff_hunks(files, max_chars=4_000)
    assert changed == ["src/service.py", "config.py"]
    assert truncated is False
    joined = "\n".join(hunks)
    assert "+return subtotal + discount" in joined
    assert "sk-proj-secretValue1234567890" not in joined
    assert "[REDACTED]" in joined


async def test_fetch_ci_evidence_fetches_all_failed_jobs_and_skips_passing() -> None:
    fetched_jobs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/actions/runs/42"):
            return httpx.Response(200, json={"id": 42, "name": "CI", "conclusion": "failure"})
        if path.endswith("/actions/runs/42/jobs"):
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {"id": 100, "name": "unit", "conclusion": "failure"},
                        {"id": 101, "name": "lint", "conclusion": "success"},
                        {"id": 102, "name": "build", "conclusion": "failure"},
                    ]
                },
            )
        if path.endswith("/actions/jobs/100/logs"):
            fetched_jobs.append("100")
            return httpx.Response(200, text="E   assert 110.0 == 90.0\n")
        if path.endswith("/actions/jobs/102/logs"):
            fetched_jobs.append("102")
            return httpx.Response(
                200,
                text="ERROR: No matching distribution found for badpkg==9.9.9\n",
            )
        if path.endswith("/commits/abc1234"):
            return httpx.Response(
                200,
                json={
                    "sha": "abc1234",
                    "commit": {"message": "bad"},
                    "files": [
                        {
                            "filename": "src/service.py",
                            "status": "modified",
                            "additions": 1,
                            "deletions": 1,
                            "changes": 2,
                            "patch": "-return a - b\n+return a + b",
                        }
                    ],
                },
            )
        return httpx.Response(404)

    gh = GitHubClient(transport=httpx.MockTransport(handler))
    from incidentiq.agents.nodes.ci_evidence import make_fetch_ci_evidence_node

    node = make_fetch_ci_evidence_node(ReadOnlyToolExecutor(github_client=gh))
    out = await node(
        {
            "repo": "acme/demo",
            "run_id": "42",
            "commit_sha": "abc1234",
            "tool_history": [],
            "evidence_log": [],
            "trace_events": [],
        }
    )

    assert sorted(fetched_jobs) == ["100", "102"]
    assert out["ci_evidence_ready"] is True
    assert out["ci_logs_missing_reason"] is None
    joined = "\n".join(out["ci_failure_lines"])
    assert "[unit]" in joined and "assert 110.0 == 90.0" in joined
    assert "[build]" in joined and "No matching distribution" in joined
    assert "[lint]" not in joined
    assert out["ci_changed_files"] == ["src/service.py"]
    assert any("+return a + b" in h for h in out["ci_diff_hunks"])


async def test_missing_ci_log_short_circuits_to_inconclusive() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs/99"):
            return httpx.Response(200, json={"id": 99, "name": "CI", "conclusion": "failure"})
        if request.url.path.endswith("/actions/runs/99/jobs"):
            return httpx.Response(
                200,
                json={"jobs": [{"id": 200, "name": "test", "conclusion": "failure"}]},
            )
        if request.url.path.endswith("/actions/jobs/200/logs"):
            return httpx.Response(401, json={"message": "Requires authentication"})
        return httpx.Response(404)

    llm = _UnusedHypothesizeLLM()
    gh = GitHubClient(transport=httpx.MockTransport(handler))
    graph = build_investigation_graph(
        llm=llm,  # type: ignore[arg-type]
        tool_executor=ReadOnlyToolExecutor(github_client=gh),
    )

    state = await graph.ainvoke(
        {
            "incident_id": "inc-nolog",
            "investigation_id": "inv-nolog",
            "service": "acme/demo",
            "repo": "acme/demo",
            "run_id": "99",
            "commit_sha": "abc1234",
            "raw_log": "",
            "fallback_error_message": "CI failed",
        }
    )

    # Must NEVER call hypothesize when required CI logs are missing.
    assert "HypothesizeOutput" not in llm.calls
    assert state["ci_logs_missing_reason"] is not None
    assert "authentication" in state["ci_logs_missing_reason"].lower()
    assert state["outcome"] == "inconclusive"
    assert state["confidence"] == "none"
    assert state["report_draft"].proposed_root_cause is None
    assert any("authentication" in lim.lower() for lim in state["report_draft"].limitations)


async def test_very_large_log_is_capped_and_preserves_late_failure() -> None:
    huge_prefix = "INFO installing step output line 1234567890\n" * 40_000  # ~1.7 MB
    tail_error = (
        "tests/test_calc.py::test_discount FAILED\n"
        "E   AssertionError: assert 110.0 == 90.0\n"
        "api_key=sk-proj-verySecretKey999999999\n"
    )
    huge_log = huge_prefix + tail_error

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/jobs/777/logs"):
            return httpx.Response(200, text=huge_log)
        return httpx.Response(404)

    gh = GitHubClient(transport=httpx.MockTransport(handler))
    excerpt = await gh.get_job_logs("acme/demo", 777)
    assert len(excerpt) <= 6_000
    assert "AssertionError: assert 110.0 == 90.0" in excerpt
    assert "sk-proj-verySecretKey999999999" not in excerpt
    assert "[REDACTED]" in excerpt

    lines, fallback = extract_failure_lines(excerpt)
    assert fallback is False
    assert len("\n".join(lines)) <= 4_000
    assert any("AssertionError" in ln for ln in lines)

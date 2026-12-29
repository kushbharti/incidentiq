"""Deterministic integration tests for the Phase 4 LangGraph investigation workflow."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

import httpx
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from tests.conftest import make_test_db

from incidentiq.agents.budgets import InvestigationBudget
from incidentiq.agents.graph import build_investigation_graph
from incidentiq.agents.state import (
    EvidenceEvaluationOutput,
    HypothesizeOutput,
    ProposedHypothesis,
    ReportDraftOutput,
)
from incidentiq.agents.tools import ReadOnlyToolExecutor
from incidentiq.core.config import Settings
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.main import create_app

TModel = TypeVar("TModel", bound=BaseModel)


class FakeLLMClient:
    """Deterministic async structured LLM stub returning scripted responses."""

    def __init__(self, responses: list[BaseModel | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> tuple[TModel, int]:
        self.calls.append(response_model.__name__)
        if not self._responses:
            raise AssertionError(f"Unexpected extra LLM call for {response_model.__name__}")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, response_model)
        return item, 150


def _mock_github() -> GitHubClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/abc1234"):
            return httpx.Response(
                200,
                json={
                    "sha": "abc1234",
                    "commit": {"message": "Change payment URL"},
                    "files": [
                        {
                            "filename": "payment_client.py",
                            "status": "modified",
                            "additions": 1,
                            "deletions": 1,
                            "changes": 2,
                            "patch": "-URL='https://pay.example'\n+URL='https://bad.invalid'",
                        }
                    ],
                },
            )
        if request.url.path.endswith("/actions/runs/10"):
            return httpx.Response(
                200,
                json={"id": 10, "name": "CI", "conclusion": "failure", "head_sha": "abc1234"},
            )
        if request.url.path.endswith("/actions/runs/10/jobs"):
            return httpx.Response(
                200,
                json={"jobs": [{"id": 1010, "name": "test", "conclusion": "failure"}]},
            )
        if request.url.path.endswith("/actions/jobs/1010/logs"):
            return httpx.Response(
                200,
                text="E   AssertionError: payment_client.py bad URL https://bad.invalid\n",
            )
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(
                200,
                json={"workflow_runs": [{"id": 10, "name": "CI", "conclusion": "failure"}]},
            )
        return httpx.Response(404)

    return GitHubClient(transport=httpx.MockTransport(handler))


async def test_langgraph_completes_with_supported_and_refuted_hypotheses() -> None:
    llm = FakeLLMClient(
        [
            HypothesizeOutput(
                hypotheses=[
                    ProposedHypothesis(
                        claim="Commit abc1234 changed payment URL to invalid host",
                        falsifier="payment_client.py diff does not touch URL",
                        target_file="payment_client.py",
                        suggested_tool="github_commit_diff",
                        suggested_args={"sha": "abc1234"},
                    ),
                    ProposedHypothesis(
                        claim="Unrelated CI outage caused timeout",
                        falsifier="Only this commit's run failed",
                        target_file="none",
                        suggested_tool="github_failed_runs",
                        suggested_args={},
                    ),
                ]
            ),
            EvidenceEvaluationOutput(
                falsifier_observed="no",
                direct_proof_observed=True,
                supporting_log_quote="+URL='https://bad.invalid'",
                summary="Commit abc1234 changed URL to https://bad.invalid.",
            ),
            EvidenceEvaluationOutput(
                falsifier_observed="yes",
                direct_proof_observed=False,
                refuting_quote='"conclusion": "failure"',
                summary="Only one isolated failed run tied to abc1234 exists.",
            ),
            ReportDraftOutput(
                summary="Root cause is commit abc1234 changing the payment URL.",
                proposed_root_cause="Commit abc1234 changed PAYMENT_API_URL to an invalid host.",
                timeline=["14:00 commit abc1234 merged", "14:05 ConnectionTimeout raised"],
                suggested_next_step="Revert the URL change in payment_client.py.",
                limitations=[],
            ),
        ]
    )
    graph = build_investigation_graph(
        llm=llm,
        tool_executor=ReadOnlyToolExecutor(github_client=_mock_github()),
        budget=InvestigationBudget(max_iterations=5, max_tool_calls=5),
    )

    state = await graph.ainvoke(
        {
            "incident_id": "inc-1",
            "investigation_id": "inv-1",
            "service": "checkout",
            "repo": "acme/shop",
            "commit_sha": "abc1234",
            "raw_log": '  File "payment_client.py", line 42\nConnectionTimeout: bad.invalid',
            "fallback_error_message": "ConnectionTimeout",
        }
    )

    assert state["outcome"] == "completed"
    # 1 supporting evidence item + 1 refuted alternative => medium confidence
    assert state["confidence"] == "medium"
    assert state["tool_call_count"] == 2
    assert len(state["evidence_log"]) == 2
    assert state["evidence_log"][0].artifact == "github:acme/shop@abc1234"
    report = state["report_draft"]
    assert report is not None
    assert report.proposed_root_cause is not None
    assert "H2: Unrelated CI outage" in report.refuted_hypotheses[0]


async def test_langgraph_reports_inconclusive_when_evidence_insufficient() -> None:
    llm = FakeLLMClient(
        [
            HypothesizeOutput(
                hypotheses=[
                    ProposedHypothesis(
                        claim="Recent commit broke config",
                        falsifier="Diff unrelated",
                        target_file="payment_client.py",
                        suggested_tool="github_commit_diff",
                        suggested_args={"sha": "abc1234"},
                    ),
                ]
            ),
            EvidenceEvaluationOutput(
                falsifier_observed="unclear",
                direct_proof_observed=False,
                supporting_log_quote=None,
                summary="Diff did not conclusively explain timeout.",
            ),
            ReportDraftOutput(
                summary="Insufficient evidence to determine root cause.",
                proposed_root_cause="Should be cleared because outcome is inconclusive",
                timeline=[],
                suggested_next_step="Collect additional runtime logs.",
                limitations=[],
            ),
        ]
    )
    graph = build_investigation_graph(
        llm=llm,
        tool_executor=ReadOnlyToolExecutor(github_client=_mock_github()),
    )

    state = await graph.ainvoke(
        {
            "incident_id": "inc-2",
            "investigation_id": "inv-2",
            "service": "checkout",
            "repo": "acme/shop",
            "commit_sha": "abc1234",
            "raw_log": "TimeoutError: unknown",
            "fallback_error_message": "TimeoutError",
        }
    )

    assert state["outcome"] == "inconclusive"
    assert state["confidence"] == "none"
    assert state["report_draft"].proposed_root_cause is None


async def test_langgraph_blocks_duplicate_tool_calls_and_enforces_budget() -> None:
    llm = FakeLLMClient(
        [
            HypothesizeOutput(
                hypotheses=[
                    ProposedHypothesis(
                        claim="Hypothesis 1",
                        falsifier="Check diff",
                        target_file="payment_client.py",
                        suggested_tool="github_commit_diff",
                        suggested_args={"sha": "abc1234"},
                    ),
                    ProposedHypothesis(
                        claim="Hypothesis 2 repeats same tool call",
                        falsifier="Check same diff",
                        target_file="payment_client.py",
                        suggested_tool="github_commit_diff",
                        suggested_args={"sha": "abc1234"},
                    ),
                ]
            ),
            EvidenceEvaluationOutput(
                falsifier_observed="unclear",
                direct_proof_observed=False,
                supporting_log_quote=None,
                summary="First call inconclusive.",
            ),
            ReportDraftOutput(
                summary="Stopped after duplicate call was blocked.",
                proposed_root_cause=None,
                timeline=[],
                suggested_next_step="Try a different evidence source.",
                limitations=[],
            ),
        ]
    )
    graph = build_investigation_graph(
        llm=llm,
        tool_executor=ReadOnlyToolExecutor(github_client=_mock_github()),
        budget=InvestigationBudget(max_iterations=5, max_tool_calls=5, max_repeated_tool_calls=0),
    )

    state = await graph.ainvoke(
        {
            "incident_id": "inc-3",
            "investigation_id": "inv-3",
            "service": "checkout",
            "repo": "acme/shop",
            "commit_sha": "abc1234",
            "raw_log": "TimeoutError",
            "fallback_error_message": "TimeoutError",
        }
    )

    assert state["duplicate_call_count"] == 1
    assert state["tool_call_count"] == 1
    assert any(rec.status == "blocked_duplicate" for rec in state["tool_history"])


async def test_langgraph_handles_llm_failure_gracefully() -> None:
    llm = FakeLLMClient(
        [
            RuntimeError("provider timeout"),
            RuntimeError("provider still down"),
        ]
    )
    graph = build_investigation_graph(
        llm=llm,
        tool_executor=ReadOnlyToolExecutor(github_client=_mock_github()),
    )

    state = await graph.ainvoke(
        {
            "incident_id": "inc-4",
            "investigation_id": "inv-4",
            "service": "api",
            "repo": "acme/shop",
            "raw_log": "RuntimeError: boom",
            "fallback_error_message": "RuntimeError: boom",
        }
    )

    assert state["outcome"] == "failed"
    assert state["confidence"] == "none"
    assert state["report_draft"] is not None


def test_investigation_api_endpoints_end_to_end(dev_settings: Settings) -> None:
    make_responses: Callable[[], list[BaseModel]] = lambda: [  # noqa: E731
        HypothesizeOutput(
            hypotheses=[
                ProposedHypothesis(
                    claim="Commit abc1234 changed URL",
                    falsifier="Diff untouched",
                    target_file="payment_client.py",
                    suggested_tool="github_commit_diff",
                    suggested_args={"sha": "abc1234"},
                )
            ]
        ),
        EvidenceEvaluationOutput(
            falsifier_observed="no",
            direct_proof_observed=True,
            supporting_log_quote="E   AssertionError: payment_client.py bad URL https://bad.invalid",
            supporting_diff_quote="+URL='https://bad.invalid'",
            summary="Diff changed URL to invalid host.",
        ),
        ReportDraftOutput(
            summary="Commit abc1234 likely broke payment API URL.",
            proposed_root_cause="Invalid URL in payment_client.py",
            timeline=["14:00 commit abc1234"],
            suggested_next_step="Revert payment_client.py",
            limitations=[],
        ),
    ]
    app = create_app(
        settings=dev_settings,
        github_client=_mock_github(),
        llm_client=FakeLLMClient(list(make_responses())),
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )

    with TestClient(app) as client:
        inc = client.post(
            "/api/v1/incidents",
            json={
                "source": "github_actions",
                "service": "checkout",
                "error_message": "ConnectionTimeout",
                "raw_log": '  File "payment_client.py", line 42\nConnectionTimeout: bad.invalid',
                "repo": "acme/shop",
                "commit_sha": "abc1234",
                "run_id": "10",
            },
        )
        assert inc.status_code == 202
        incident_id = inc.json()["incident_id"]

        run = client.post(f"/api/v1/investigations/{incident_id}")
        assert run.status_code == 201
        data = run.json()
        assert data["outcome"] == "completed"
        assert data["confidence"] == "low"
        artifacts = [item["artifact"] for item in data["report"]["evidence_items"]]
        assert "github:acme/shop/actions/runs/10/logs" in artifacts
        assert "github:acme/shop@abc1234" in artifacts

        fetched = client.get(f"/api/v1/investigations/{data['investigation_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["investigation_id"] == data["investigation_id"]

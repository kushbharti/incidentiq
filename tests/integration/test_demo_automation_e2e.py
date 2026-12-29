"""End-to-end verification of Tests A-E for the IncidentIQ demo GitHub Actions pipeline."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from tests.conftest import make_test_db

from incidentiq.agents.state import (
    EvidenceEvaluationOutput,
    HypothesizeOutput,
    ProposedHypothesis,
    ReportDraftOutput,
)
from incidentiq.core.config import load_settings
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.main import create_app
from incidentiq.services.publish_adapters import LocalAuditPublishAdapter

DEMO_REPO = "kushbharti/incidentiq-demo-shop"
WEBHOOK_SECRET = "demo-webhook-secret-min-16-chars"
APPROVAL_KEY = "demo-approval-api-key-123456"


def _hub_sig(body: bytes) -> str:
    return "sha256=" + hmac.new(WEBHOOK_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _workflow_payload(*, run_id: int, sha: str, conclusion: str) -> dict[str, Any]:
    return {
        "action": "completed",
        "repository": {
            "full_name": DEMO_REPO,
            "html_url": f"https://github.com/{DEMO_REPO}",
        },
        "workflow_run": {
            "id": run_id,
            "name": "Demo Shop CI",
            "head_branch": "main",
            "head_sha": sha,
            "conclusion": conclusion,
            "html_url": f"https://github.com/{DEMO_REPO}/actions/runs/{run_id}",
        },
    }


class _DemoScriptedLLM:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
    ) -> tuple[Any, int]:
        if not self._responses:
            raise AssertionError("No more scripted LLM responses.")
        return self._responses.pop(0), 20


def _failure_cycle(
    sha: str,
    claim: str,
    summary: str,
    *,
    target_file: str,
    log_quote: str,
    diff_quote: str,
) -> list[Any]:
    return [
        HypothesizeOutput(
            hypotheses=[
                ProposedHypothesis(
                    claim=claim,
                    falsifier="Workflow logs show all tests passing",
                    target_file=target_file,
                    suggested_tool="github_workflow_detail",
                    suggested_args={"repo": DEMO_REPO},
                )
            ]
        ),
        EvidenceEvaluationOutput(
            falsifier_observed="no",
            direct_proof_observed=True,
            supporting_log_quote=log_quote,
            supporting_diff_quote=diff_quote,
            summary=summary,
        ),
        ReportDraftOutput(
            summary=summary,
            proposed_root_cause=claim,
            timeline=[f"CI failed at commit {sha}"],
            suggested_next_step="Revert faulty calculation change and push recovery commit.",
            limitations=[],
        ),
    ]


def test_demo_tests_a_through_e_and_secure_log_redirect() -> None:
    storage_auth_headers_seen: list[str | None] = []

    def github_handler(request: httpx.Request) -> httpx.Response:
        # Redirect target must NOT receive the GitHub Authorization header.
        if request.url.path.endswith("/job-5002.txt"):
            storage_auth_headers_seen.append(request.headers.get("Authorization"))
            return httpx.Response(
                200,
                text=(
                    "tests/test_app.py::test_create_item FAILED\n"
                    "E   AssertionError: assert 200 == 201\n"
                    "E    +  where 200 = create_item().status_code\n"
                ),
            )
        if request.url.host == "logs.githubusercontent.example":
            storage_auth_headers_seen.append(request.headers.get("Authorization"))
            return httpx.Response(
                200,
                text=(
                    "tests/test_app.py::test_calculate_endpoint_normal_and_discount FAILED\n"
                    "E   AssertionError: assert 110.0 == 90.0\n"
                    "E    +  where 110.0 = calculate_total(100.0, 1, 10.0)\n"
                    "ghp_secretTokenMustBeRedacted123456\n"
                ),
            )
        if request.url.path.endswith("/commits/aaa1111"):
            return httpx.Response(
                200,
                json={
                    "sha": "aaa1111",
                    "commit": {"message": "invert discount", "author": {"name": "dev"}},
                    "files": [
                        {
                            "filename": "src/demo_shop/service.py",
                            "status": "modified",
                            "additions": 1,
                            "deletions": 1,
                            "changes": 2,
                            "patch": (
                                "@@ -10,3 +10,3 @@ def calculate_total(price, qty, discount):\n"
                                "-    return round(subtotal - discount, 2)\n"
                                "+    return round(subtotal + discount, 2)"
                            ),
                        }
                    ],
                },
            )
        if request.url.path.endswith("/commits/bbb2222"):
            return httpx.Response(
                200,
                json={
                    "sha": "bbb2222",
                    "commit": {"message": "status regression", "author": {"name": "dev"}},
                    "files": [
                        {
                            "filename": "src/demo_shop/app.py",
                            "status": "modified",
                            "additions": 1,
                            "deletions": 1,
                            "changes": 2,
                            "patch": (
                                "@@ -20,3 +20,3 @@ def create_item(item):\n"
                                "-    return JSONResponse(item, status_code=201)\n"
                                "+    return JSONResponse(item, status_code=200)"
                            ),
                        }
                    ],
                },
            )
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[{"sha": "1111111", "commit": {"message": "demo", "author": {"name": "dev"}}}],
            )
        if request.url.path.endswith("/actions/runs/1001"):
            return httpx.Response(
                200,
                json={
                    "id": 1001,
                    "name": "Demo Shop CI",
                    "status": "completed",
                    "conclusion": "failure",
                    "head_sha": "aaa1111",
                    "head_branch": "main",
                    "html_url": f"https://github.com/{DEMO_REPO}/actions/runs/1001",
                },
            )
        if request.url.path.endswith("/actions/runs/1001/jobs"):
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 5001,
                            "name": "Lint and Test",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [{"name": "Run pytest", "conclusion": "failure"}],
                        }
                    ]
                },
            )
        if request.url.path.endswith("/actions/jobs/5001/logs"):
            return httpx.Response(
                302,
                headers={"Location": "https://logs.githubusercontent.example/job-5001.txt"},
            )
        if request.url.path.endswith("/actions/runs/1002"):
            return httpx.Response(
                200,
                json={
                    "id": 1002,
                    "name": "Demo Shop CI",
                    "status": "completed",
                    "conclusion": "failure",
                    "head_sha": "bbb2222",
                    "head_branch": "main",
                    "html_url": f"https://github.com/{DEMO_REPO}/actions/runs/1002",
                },
            )
        if request.url.path.endswith("/actions/runs/1002/jobs"):
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 5002,
                            "name": "Lint and Test",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [{"name": "Run pytest", "conclusion": "failure"}],
                        }
                    ]
                },
            )
        if request.url.path.endswith("/actions/jobs/5002/logs"):
            return httpx.Response(
                302,
                headers={"Location": "https://logs.githubusercontent.example/job-5002.txt"},
            )
        return httpx.Response(404, json={"message": "not found"})

    settings = load_settings(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "WARNING",
            "DATABASE_URL": "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
            "AUTO_CREATE_TABLES": "false",
            "RAG_ENABLED": "false",
            "REQUIRE_WEBHOOK_SIGNATURE": "true",
            "WEBHOOK_SECRET": WEBHOOK_SECRET,
            "REQUIRE_APPROVAL_AUTH": "true",
            "APPROVAL_API_KEY": APPROVAL_KEY,
            "GITHUB_READ_TOKEN": "ghp_readTokenForDemoOnly1234567890",
            "OPENROUTER_API_KEY": "sk-or-v1-test-key-123456",
            "AUTO_INVESTIGATE_ON_WEBHOOK": "true",
        }
    )
    llm = _DemoScriptedLLM(
        _failure_cycle(
            "aaa1111",
            "calculate_total added discount instead of subtracting it",
            "Pytest failed with AssertionError: assert 110.0 == 90.0",
            target_file="src/demo_shop/service.py",
            log_quote="E   AssertionError: assert 110.0 == 90.0",
            diff_quote="+    return round(subtotal + discount, 2)",
        )
        + _failure_cycle(
            "bbb2222",
            "POST /items regressed from 201 to 200",
            "Pytest failed with AssertionError on status code",
            target_file="src/demo_shop/app.py",
            log_quote="E   AssertionError: assert 200 == 201",
            diff_quote="+    return JSONResponse(item, status_code=200)",
        )
    )
    gh_client = GitHubClient(
        read_token="ghp_readTokenForDemoOnly1234567890",
        transport=httpx.MockTransport(github_handler),
    )
    app = create_app(
        settings=settings,
        github_client=gh_client,
        publish_adapter=LocalAuditPublishAdapter(),
        llm_client=llm,
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )

    with TestClient(app) as client:
        # Test A: Healthy build creates NO investigation.
        healthy_raw = json.dumps(
            _workflow_payload(run_id=1000, sha="0001111", conclusion="success")
        ).encode("utf-8")
        r_a = client.post(
            "/api/v1/webhooks/github",
            content=healthy_raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-GitHub-Delivery": "deliv-a",
                "X-Hub-Signature-256": _hub_sig(healthy_raw),
            },
        )
        assert r_a.status_code == 200
        assert r_a.json()["status"] == "ignored"
        assert len(client.get("/api/v1/investigations").json()) == 0

        # Test B: Deliberate bug triggers auto-investigation with real job log retrieval.
        bug1_raw = json.dumps(
            _workflow_payload(run_id=1001, sha="aaa1111", conclusion="failure")
        ).encode("utf-8")
        r_b = client.post(
            "/api/v1/webhooks/github",
            content=bug1_raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-GitHub-Delivery": "deliv-b",
                "X-Hub-Signature-256": _hub_sig(bug1_raw),
            },
        )
        assert r_b.status_code == 202
        invs_b = client.get("/api/v1/investigations").json()
        assert len(invs_b) == 1
        assert invs_b[0]["outcome"] == "completed"
        assert invs_b[0]["status"] == "awaiting_approval"
        # Authorization header was stripped on 302 redirect and secret inside log was redacted.
        assert len(storage_auth_headers_seen) >= 1
        assert all(hdr is None for hdr in storage_auth_headers_seen)
        assert "ghp_secretTokenMustBeRedacted" not in json.dumps(invs_b[0]["evidence_log"])
        assert "AssertionError" in json.dumps(invs_b[0]["evidence_log"])

        # Test C: Duplicate webhook delivery creates NO duplicate investigation.
        r_c = client.post(
            "/api/v1/webhooks/github",
            content=bug1_raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-GitHub-Delivery": "deliv-b-retry",
                "X-Hub-Signature-256": _hub_sig(bug1_raw),
            },
        )
        assert r_c.status_code == 200
        assert r_c.json()["duplicate"] is True
        assert len(client.get("/api/v1/investigations").json()) == 1

        # Test D: Second failure on new commit/run creates a separate investigation.
        bug2_raw = json.dumps(
            _workflow_payload(run_id=1002, sha="bbb2222", conclusion="failure")
        ).encode("utf-8")
        r_d = client.post(
            "/api/v1/webhooks/github",
            content=bug2_raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-GitHub-Delivery": "deliv-d",
                "X-Hub-Signature-256": _hub_sig(bug2_raw),
            },
        )
        assert r_d.status_code == 202
        assert len(client.get("/api/v1/investigations").json()) == 2

        # Test E: Recovery push passes; previous investigations stay retained in demo-status.
        rec_raw = json.dumps(
            _workflow_payload(run_id=1003, sha="ccc3333", conclusion="success")
        ).encode("utf-8")
        r_e = client.post(
            "/api/v1/webhooks/github",
            content=rec_raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-GitHub-Delivery": "deliv-e",
                "X-Hub-Signature-256": _hub_sig(rec_raw),
            },
        )
        assert r_e.status_code == 200
        assert r_e.json()["status"] == "ignored"

        demo = client.get(f"/api/v1/integrations/demo-status?repo={DEMO_REPO}").json()
        assert demo["repo_accessible"] is True
        assert demo["latest_ci_conclusion"] == "success"
        assert demo["latest_ci_run_id"] == "1003"
        assert demo["failed_investigation_count"] == 2
        assert demo["event_count"] == 5
        assert demo["latest_event"]["summary"]["environment"] == "demo"

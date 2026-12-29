"""End-to-end tests covering automated webhooks, rules, events, duplicates, and integrations."""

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
from incidentiq.integrations.github.client import GitHubClient, _extract_failure_log_excerpt
from incidentiq.main import create_app
from incidentiq.services.publish_adapters import LocalAuditPublishAdapter

WEBHOOK_SECRET = "github-webhook-test-secret-12345"
APPROVAL_KEY = "approval-api-test-key-123456"


def _hub_sig(body: bytes, secret: str = WEBHOOK_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


class _ScriptedLLM:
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
            raise AssertionError("Scripted LLM ran out of responses.")
        return self._responses.pop(0), 25


def _happy_llm() -> _ScriptedLLM:
    return _ScriptedLLM(
        [
            HypothesizeOutput(
                hypotheses=[
                    ProposedHypothesis(
                        claim="Recent commit broke CI",
                        falsifier="Commit diff has no code edits",
                        target_file="app.py",
                        suggested_tool="github_commit_diff",
                        suggested_args={"sha": "abc1234"},
                    )
                ]
            ),
            EvidenceEvaluationOutput(
                falsifier_observed="no",
                direct_proof_observed=True,
                supporting_log_quote="E   AssertionError: bad config TIMEOUT=0",
                supporting_diff_quote="+TIMEOUT=0",
                summary="Commit diff introduced a breaking config change.",
            ),
            ReportDraftOutput(
                summary="CI failed due to breaking config change in abc1234.",
                proposed_root_cause="Breaking config change in abc1234",
                timeline=["CI failed on main"],
                suggested_next_step="Revert abc1234",
                limitations=[],
            ),
        ]
    )


def _mock_github(status_code: int = 200) -> GitHubClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if status_code >= 400:
            return httpx.Response(status_code, json={"message": "error"})
        if request.url.path.endswith("/actions/runs/99887766"):
            return httpx.Response(
                200,
                json={"id": 99887766, "name": "CI", "conclusion": "failure", "head_sha": "abc1234"},
            )
        if request.url.path.endswith("/actions/runs/99887766/jobs"):
            return httpx.Response(
                200,
                json={"jobs": [{"id": 7711, "name": "test", "conclusion": "failure"}]},
            )
        if request.url.path.endswith("/actions/jobs/7711/logs"):
            return httpx.Response(200, text="E   AssertionError: bad config TIMEOUT=0\n")
        if request.url.path.endswith("/commits/abc1234"):
            return httpx.Response(
                200,
                json={
                    "sha": "abc1234567890",
                    "commit": {"message": "bad change", "author": {"name": "dev"}},
                    "stats": {"additions": 1, "deletions": 1},
                    "files": [
                        {
                            "filename": "app.py",
                            "status": "modified",
                            "patch": "-TIMEOUT=5\n+TIMEOUT=0",
                        }
                    ],
                },
            )
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "abc1234567890",
                        "commit": {"message": "latest", "author": {"name": "dev"}},
                    }
                ],
            )
        return httpx.Response(404, json={"message": "not found"})

    return GitHubClient(transport=httpx.MockTransport(handler))


def _make_settings(*, require_webhook: bool = True, require_auth: bool = True) -> Any:
    return load_settings(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "WARNING",
            "DATABASE_URL": "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
            "AUTO_CREATE_TABLES": "false",
            "RAG_ENABLED": "false",
            "REQUIRE_WEBHOOK_SIGNATURE": "true" if require_webhook else "false",
            "WEBHOOK_SECRET": WEBHOOK_SECRET,
            "REQUIRE_APPROVAL_AUTH": "true" if require_auth else "false",
            "APPROVAL_API_KEY": APPROVAL_KEY,
            "OPENROUTER_API_KEY": "sk-or-v1-test-key-123456",
            "AUTO_INVESTIGATE_ON_WEBHOOK": "false",
        }
    )


def test_workflow1_and_3_github_webhook_rule_auto_investigate_and_dedupe() -> None:
    app = create_app(
        settings=_make_settings(),
        github_client=_mock_github(),
        publish_adapter=LocalAuditPublishAdapter(),
        llm_client=_happy_llm(),
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )
    auth = {"Authorization": f"Bearer {APPROVAL_KEY}"}

    payload = {
        "action": "completed",
        "repository": {"full_name": "acme/shop"},
        "workflow_run": {
            "id": 99887766,
            "name": "CI",
            "head_branch": "main",
            "head_sha": "abc1234",
            "conclusion": "failure",
            "html_url": "https://github.com/acme/shop/actions/runs/99887766",
        },
    }
    raw = json.dumps(payload).encode("utf-8")

    with TestClient(app) as client:
        # Unauthenticated rule creation must be rejected (401).
        unauth = client.post(
            "/api/v1/automation-rules",
            json={"name": "CI rule", "event_source": "github_actions"},
        )
        assert unauth.status_code == 401

        # Create active automation rule for acme/shop.
        rule = client.post(
            "/api/v1/automation-rules",
            headers=auth,
            json={
                "name": "Auto-investigate acme CI",
                "event_source": "github_actions",
                "repo_or_service": "acme/shop",
                "enabled": True,
            },
        )
        assert rule.status_code == 201
        rule_id = rule.json()["id"]

        # Bad HMAC signature must be rejected (401).
        bad_sig = client.post(
            "/api/v1/webhooks/github",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": "sha256=deadbeef",
            },
        )
        assert bad_sig.status_code == 401

        # Valid GitHub Actions failure webhook triggers automatic investigation via rule.
        first = client.post(
            "/api/v1/webhooks/github",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": _hub_sig(raw),
            },
        )
        assert first.status_code == 202
        body = first.json()
        assert body["status"] == "queued"
        assert body["duplicate"] is False
        assert body["rule_matched"] == "Auto-investigate acme CI"

        # Background task has run synchronously inside TestClient.
        invs = client.get("/api/v1/investigations").json()
        assert len(invs) == 1
        inv_id = invs[0]["investigation_id"]
        assert invs[0]["status"] == "awaiting_approval"
        assert invs[0]["outcome"] == "completed"

        # Approve & publish.
        approved = client.post(
            f"/api/v1/investigations/{inv_id}/decision",
            headers={**auth, "Idempotency-Key": "wf1-approve"},
            json={"action": "approve", "reviewer_id": "kush"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "published"

        # Workflow 3: same webhook sent twice -> duplicate, still only 1 incident/investigation.
        second = client.post(
            "/api/v1/webhooks/github",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Event": "workflow_run",
                "X-Hub-Signature-256": _hub_sig(raw),
            },
        )
        assert second.status_code == 200
        assert second.json()["duplicate"] is True
        assert len(client.get("/api/v1/investigations").json()) == 1

        events = client.get("/api/v1/events").json()
        statuses = {e["processing_status"] for e in events}
        assert "processed" in statuses
        assert "duplicate" in statuses

        # Rule execution metadata updated & toggle/delete work.
        rules_after = client.get("/api/v1/automation-rules").json()
        assert rules_after[0]["last_investigation_id"] == inv_id
        toggled = client.patch(
            f"/api/v1/automation-rules/{rule_id}",
            headers=auth,
            json={"enabled": False},
        )
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False
        assert client.delete(f"/api/v1/automation-rules/{rule_id}", headers=auth).status_code == 204


def test_extract_failure_log_excerpt_focuses_on_pytest_failure() -> None:
    noise_before = "Downloading packages...\n" * 40
    failure = "=== FAILURES ===\ntest_calc FAILED\nE AssertionError: assert 110.0 == 90.0\n"
    noise_after = "Cleaning up orphan processes...\nNode.js 20 is deprecated.\n" * 120
    excerpt = _extract_failure_log_excerpt(noise_before + failure + noise_after, max_chars=400)
    assert "=== FAILURES ===" in excerpt
    assert "AssertionError: assert 110.0 == 90.0" in excerpt


def test_workflow5_github_integration_failure_and_status_safety() -> None:
    app = create_app(
        settings=_make_settings(require_webhook=False),
        github_client=_mock_github(status_code=401),
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
        llm_client=_ScriptedLLM(
            [
                HypothesizeOutput(
                    hypotheses=[
                        ProposedHypothesis(
                            claim="Commit caused crash",
                            falsifier="Diff empty",
                            target_file="app.py",
                            suggested_tool="github_commit_diff",
                            suggested_args={"sha": "abc1234"},
                        )
                    ]
                ),
                ReportDraftOutput(
                    summary="GitHub was unavailable; investigation is inconclusive.",
                    proposed_root_cause=None,
                    timeline=[],
                    suggested_next_step="Verify GITHUB_READ_TOKEN",
                    limitations=["GitHub returned 401"],
                ),
            ]
        ),
    )

    with TestClient(app) as client:
        # Integrations status never leaks secrets.
        statuses = client.get("/api/v1/integrations/status")
        assert statuses.status_code == 200
        text_dump = statuses.text
        assert WEBHOOK_SECRET not in text_dump
        assert "sk-or-v1-test-key-123456" not in text_dump
        assert APPROVAL_KEY not in text_dump

        # Repo validation surfaces clear failure when GitHub denies access.
        check = client.post(
            "/api/v1/integrations/github/validate",
            json={"repo": "acme/private-repo"},
        )
        assert check.status_code == 200
        assert check.json()["accessible"] is False
        assert "authentication" in (check.json()["error"] or "").lower()

        # Investigation still finishes safely as inconclusive rather than crashing.
        inc = client.post(
            "/api/v1/incidents?auto_investigate=false",
            json={
                "source": "manual",
                "service": "acme/private-repo",
                "error_message": "Crash",
                "repo": "acme/private-repo",
                "commit_sha": "abc1234",
            },
        ).json()
        inv = client.post(f"/api/v1/investigations/{inc['incident_id']}").json()
        assert inv["outcome"] == "inconclusive"
        assert inv["status"] == "awaiting_approval"

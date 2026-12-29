"""Integration & security tests for Phase 7A durable checkpoints and human approval."""

from __future__ import annotations

from typing import Any, TypeVar
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from tests.conftest import make_test_db

from incidentiq.agents.nodes.approval import make_publish_node
from incidentiq.agents.state import (
    EvidenceEvaluationOutput,
    HypothesizeOutput,
    InvestigationReport,
    ProposedHypothesis,
    ReportDraftOutput,
)
from incidentiq.core.config import load_settings
from incidentiq.core.exceptions import AuthorizationError
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.main import create_app

TModel = TypeVar("TModel", bound=BaseModel)
APPROVAL_KEY = "test-approval-secret-key-99999"


class _ScriptedLLM:
    def __init__(self, responses: list[BaseModel]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> tuple[TModel, int]:
        self.prompts.append(user_prompt)
        if not self._responses:
            raise AssertionError(f"Unexpected LLM call for {response_model.__name__}")
        item = self._responses.pop(0)
        assert isinstance(item, response_model)
        return item, 100


class _SpyPublishAdapter:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def publish_report(
        self,
        *,
        investigation_id: UUID,
        incident_id: UUID,
        report: InvestigationReport,
        reviewer_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        receipt = {
            "target": "spy_adapter",
            "idempotency_key": idempotency_key,
            "approved_by": reviewer_id,
            "summary": report.summary,
        }
        self.calls.append(receipt)
        return receipt


def _mock_github() -> GitHubClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits/abc1234"):
            return httpx.Response(
                200,
                json={
                    "sha": "abc1234",
                    "commit": {"message": "Change URL"},
                    "files": [
                        {
                            "filename": "payment_client.py",
                            "status": "modified",
                            "additions": 1,
                            "deletions": 1,
                            "changes": 2,
                            "patch": "-URL='ok'\n+URL='bad'",
                        }
                    ],
                },
            )
        return httpx.Response(404)

    return GitHubClient(transport=httpx.MockTransport(handler))


def _make_settings(*, max_rejections: int = 2) -> Any:
    return load_settings(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "WARNING",
            "DATABASE_URL": "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
            "AUTO_CREATE_TABLES": "false",
            "RAG_ENABLED": "false",
            "REQUIRE_APPROVAL_AUTH": "true",
            "APPROVAL_API_KEY": APPROVAL_KEY,
            "MAX_HUMAN_REJECTIONS": str(max_rejections),
        }
    )


def _standard_cycle() -> list[BaseModel]:
    return [
        HypothesizeOutput(
            hypotheses=[
                ProposedHypothesis(
                    claim="Commit abc1234 broke payment URL",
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
            supporting_log_quote="+URL='bad'",
            summary="Diff changed URL to bad.",
        ),
        ReportDraftOutput(
            summary="Root cause is commit abc1234.",
            proposed_root_cause="Bad URL in payment_client.py",
            timeline=["14:00 commit abc1234"],
            suggested_next_step="Revert payment_client.py",
            limitations=[],
        ),
    ]


def test_pause_restart_recovery_auth_and_idempotent_publish() -> None:
    settings = _make_settings()
    shared_db = make_test_db()
    shared_ckpt = InMemorySaver()
    spy1 = _SpyPublishAdapter()
    app1 = create_app(
        settings=settings,
        github_client=_mock_github(),
        publish_adapter=spy1,
        llm_client=_ScriptedLLM(_standard_cycle()),
        db_manager_override=shared_db,
        checkpointer_provider=shared_ckpt,
    )

    with TestClient(app1) as client1:
        inc = client1.post(
            "/api/v1/incidents",
            json={
                "source": "github_actions",
                "service": "checkout",
                "error_message": "ConnectionTimeout",
                "raw_log": '  File "payment_client.py", line 42\nConnectionTimeout: bad',
                "repo": "acme/shop",
                "commit_sha": "abc1234",
            },
        )
        assert inc.status_code == 202
        incident_id = inc.json()["incident_id"]

        inv = client1.post(f"/api/v1/investigations/{incident_id}")
        assert inv.status_code == 201
        inv_data = inv.json()
        assert inv_data["status"] == "awaiting_approval"
        assert inv_data["approval_status"] == "pending"
        # MUST NOT publish before explicit human approval!
        assert len(spy1.calls) == 0
        investigation_id = inv_data["investigation_id"]

    # Simulate FULL server restart with a new FastAPI app sharing the same DB + checkpoint store.
    spy2 = _SpyPublishAdapter()
    app2 = create_app(
        settings=settings,
        github_client=_mock_github(),
        publish_adapter=spy2,
        llm_client=_ScriptedLLM([]),
        db_manager_override=shared_db,
        checkpointer_provider=shared_ckpt,
    )

    with TestClient(app2) as client2:
        # Unauthorized requests must fail with 401.
        assert client2.get("/api/v1/approvals/pending").status_code == 401
        assert (
            client2.post(
                f"/api/v1/investigations/{investigation_id}/decision",
                json={"action": "approve", "reviewer_id": "alice"},
            ).status_code
            == 401
        )

        auth_headers = {"Authorization": f"Bearer {APPROVAL_KEY}"}
        pending = client2.get("/api/v1/approvals/pending", headers=auth_headers)
        assert pending.status_code == 200
        assert len(pending.json()) == 1
        assert pending.json()[0]["investigation_id"] == investigation_id

        # Wrong optimistic lock version rejected with 409.
        stale = client2.post(
            f"/api/v1/investigations/{investigation_id}/decision",
            headers=auth_headers,
            json={"action": "approve", "reviewer_id": "alice", "expected_version": 99},
        )
        assert stale.status_code == 409

        # Authorized approval resumes from durable checkpoint and publishes ONCE.
        approved = client2.post(
            f"/api/v1/investigations/{investigation_id}/decision",
            headers={**auth_headers, "Idempotency-Key": "idem-approve-001"},
            json={"action": "approve", "reviewer_id": "alice", "expected_version": 1},
        )
        assert approved.status_code == 200
        app_data = approved.json()
        assert app_data["status"] == "published"
        assert app_data["publish_status"] == "published"
        assert app_data["duplicate_request"] is False
        assert len(spy2.calls) == 1

        # Duplicate retry with same idempotency key does NOT double-publish.
        retry = client2.post(
            f"/api/v1/investigations/{investigation_id}/decision",
            headers={**auth_headers, "Idempotency-Key": "idem-approve-001"},
            json={"action": "approve", "reviewer_id": "alice"},
        )
        assert retry.status_code == 200
        assert retry.json()["duplicate_request"] is True
        assert len(spy2.calls) == 1

        # Audit trail captures pause + publish events.
        audit = client2.get(f"/api/v1/investigations/{investigation_id}/audit")
        assert audit.status_code == 200
        event_types = [entry["event_type"] for entry in audit.json()]
        assert "investigation_paused_for_approval" in event_types
        assert "investigation_published" in event_types


def test_edit_redacts_secrets_and_reject_loops_then_caps() -> None:
    settings = _make_settings(max_rejections=2)
    spy = _SpyPublishAdapter()
    # Initial run + rejection #1 re-runs hypothesize/verify/eval/report.
    llm = _ScriptedLLM(_standard_cycle() + _standard_cycle())
    app = create_app(
        settings=settings,
        github_client=_mock_github(),
        publish_adapter=spy,
        llm_client=llm,
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )
    auth_headers = {"Authorization": f"Bearer {APPROVAL_KEY}"}

    with TestClient(app) as client:
        inc = client.post(
            "/api/v1/incidents",
            json={
                "source": "manual",
                "service": "checkout",
                "error_message": "Timeout",
                "repo": "acme/shop",
                "commit_sha": "abc1234",
            },
        )
        inv = client.post(f"/api/v1/investigations/{inc.json()['incident_id']}")
        inv_id = inv.json()["investigation_id"]

        # Reject #1 -> re-investigates with feedback, never publishes, pauses again.
        rej1 = client.post(
            f"/api/v1/investigations/{inv_id}/decision",
            headers=auth_headers,
            json={
                "action": "reject",
                "reviewer_id": "bob",
                "feedback": "Double check config diff in payment_client.py",
            },
        )
        assert rej1.status_code == 200
        assert rej1.json()["status"] == "awaiting_approval"
        assert rej1.json()["rejection_count"] == 1
        assert len(spy.calls) == 0
        assert any("Double check config diff" in p for p in llm.prompts)

        # Edit with secret inside summary -> secret is redacted before publish!
        edited_payload = inv.json()["report"]
        edited_payload["summary"] = "Updated summary with token=ghp_1234567890abcdefghijklmnop"
        edit_resp = client.post(
            f"/api/v1/investigations/{inv_id}/decision",
            headers=auth_headers,
            json={
                "action": "edit",
                "reviewer_id": "carol",
                "edited_report": edited_payload,
            },
        )
        assert edit_resp.status_code == 200
        assert edit_resp.json()["status"] == "published"
        assert edit_resp.json()["approval_status"] == "edited"
        assert len(spy.calls) == 1
        assert "ghp_1234567890" not in spy.calls[0]["summary"]
        assert "[REDACTED]" in spy.calls[0]["summary"]


def test_rejection_cap_stops_permanently_without_publishing() -> None:
    settings = _make_settings(max_rejections=1)
    spy = _SpyPublishAdapter()
    app = create_app(
        settings=settings,
        github_client=_mock_github(),
        publish_adapter=spy,
        llm_client=_ScriptedLLM(_standard_cycle()),
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )
    auth_headers = {"Authorization": f"Bearer {APPROVAL_KEY}"}

    with TestClient(app) as client:
        inc = client.post(
            "/api/v1/incidents",
            json={
                "source": "manual",
                "service": "checkout",
                "error_message": "Timeout",
                "repo": "acme/shop",
                "commit_sha": "abc1234",
            },
        )
        inv = client.post(f"/api/v1/investigations/{inc.json()['incident_id']}")
        inv_id = inv.json()["investigation_id"]

        rej = client.post(
            f"/api/v1/investigations/{inv_id}/decision",
            headers=auth_headers,
            json={"action": "reject", "reviewer_id": "bob", "feedback": "Not convincing"},
        )
        assert rej.status_code == 200
        assert rej.json()["status"] == "rejected"
        assert rej.json()["approval_status"] == "rejected"
        assert len(spy.calls) == 0


async def test_publish_node_defense_in_depth_refuses_unapproved() -> None:
    spy = _SpyPublishAdapter()
    node = make_publish_node(spy)
    with pytest.raises(AuthorizationError, match="Refusing to publish"):
        await node(
            {
                "investigation_id": str(uuid4()),
                "incident_id": str(uuid4()),
                "approval": "pending",
            }
        )
    assert len(spy.calls) == 0


def test_delete_investigation_removes_record_and_related_audit() -> None:
    app = create_app(
        settings=_make_settings(max_rejections=1),
        github_client=_mock_github(),
        publish_adapter=_SpyPublishAdapter(),
        llm_client=_ScriptedLLM(_standard_cycle()),
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )
    auth_headers = {"Authorization": f"Bearer {APPROVAL_KEY}"}

    with TestClient(app) as client:
        inc1 = client.post(
            "/api/v1/incidents",
            json={
                "source": "manual",
                "service": "checkout",
                "error_message": "Timeout one",
                "repo": "acme/shop",
                "commit_sha": "abc1234",
            },
        )
        inc2 = client.post(
            "/api/v1/incidents",
            json={
                "source": "manual",
                "service": "api",
                "error_message": "Timeout two",
                "repo": "acme/shop",
                "commit_sha": "def5678",
            },
        )
        inv1_id = client.post(f"/api/v1/investigations/{inc1.json()['incident_id']}").json()[
            "investigation_id"
        ]
        inv2_id = client.post(f"/api/v1/investigations/{inc2.json()['incident_id']}").json()[
            "investigation_id"
        ]

        # Confirm unauthenticated DELETE is blocked when REQUIRE_APPROVAL_AUTH=true.
        assert client.delete(f"/api/v1/investigations/{inv1_id}").status_code == 401

        # Confirm both have audit events before deletion.
        audit_before = client.get("/api/v1/audit").json()
        assert any(e["investigation_id"] == inv1_id for e in audit_before)
        assert any(e["investigation_id"] == inv2_id for e in audit_before)

        deleted = client.delete(f"/api/v1/investigations/{inv1_id}", headers=auth_headers)
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/investigations/{inv1_id}").status_code == 404
        assert (
            client.delete(f"/api/v1/investigations/{inv1_id}", headers=auth_headers).status_code
            == 404
        )

        # Related audit log entries for inv1 are deleted; inv2 stays intact.
        audit_after = client.get("/api/v1/audit").json()
        assert not any(e["investigation_id"] == inv1_id for e in audit_after)
        assert any(e["investigation_id"] == inv2_id for e in audit_after)

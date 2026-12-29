"""Integration tests for RAG upload/listing/post-mortem archival, auto-webhook, and audit API."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel
from tests.conftest import make_test_db

from incidentiq.agents.state import (
    HypothesizeOutput,
    ProposedHypothesis,
    ReportDraftOutput,
)
from incidentiq.core.config import load_settings
from incidentiq.main import create_app
from incidentiq.rag.retrieval import HybridKnowledgeBase

TModel = TypeVar("TModel", bound=BaseModel)


class _SimpleLLM:
    def __init__(self, responses: list[BaseModel]) -> None:
        self._responses = list(responses)

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> tuple[TModel, int]:
        item = self._responses.pop(0)
        assert isinstance(item, response_model)
        return item, 90


def test_rag_upload_list_startup_hydrate_and_reject_bad_extension(tmp_path: Path) -> None:
    docs_dir = tmp_path / "kb"
    docs_dir.mkdir()
    settings = load_settings(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "WARNING",
            "DATABASE_URL": "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
            "AUTO_CREATE_TABLES": "false",
            "RAG_ENABLED": "true",
            "RAG_DOCS_DIR": str(docs_dir),
            "RAG_AUTO_INGEST_ON_STARTUP": "true",
            "REQUIRE_APPROVAL_AUTH": "false",
        }
    )
    kb = HybridKnowledgeBase(docs_dir=docs_dir)
    app = create_app(
        settings=settings,
        knowledge_base=kb,
        db_manager_override=make_test_db(),
    )

    with TestClient(app) as client:
        # Bad extension rejected cleanly
        bad = client.post(
            "/api/v1/rag/upload",
            files={"file": ("script.exe", b"binary", "application/octet-stream")},
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "unsupported_file_type"

        # Valid markdown upload redacts secrets & auto-indexes
        content = b"# MongoDB Runbook\nCheck MONGO_URI token=ghp_1234567890abcdefghijklmnop.\n"
        uploaded = client.post(
            "/api/v1/rag/upload",
            files={"file": ("mongo_runbook.md", content, "text/markdown")},
            data={
                "title": "MongoDB Atlas Runbook",
                "service": "krishimitra-api",
                "doc_type": "runbook",
            },
        )
        assert uploaded.status_code == 201
        assert uploaded.json()["total_chunks"] == 1

        docs = client.get("/api/v1/rag/documents")
        assert docs.status_code == 200
        assert docs.json()[0]["source_path"] == "mongo_runbook.md"
        assert docs.json()[0]["service"] == "krishimitra-api"

        # Secret must never be persisted on disk
        saved_text = (docs_dir / "mongo_runbook.md").read_text(encoding="utf-8")
        assert "ghp_1234567890" not in saved_text
        assert "[REDACTED]" in saved_text

        # Search immediately finds uploaded document
        search = client.get("/api/v1/rag/search?q=MONGO_URI&service=krishimitra-api")
        assert search.status_code == 200
        assert search.json()[0]["source_path"] == "mongo_runbook.md"


def test_auto_investigate_webhook_archive_to_rag_and_global_audit(tmp_path: Path) -> None:
    docs_dir = tmp_path / "kb"
    docs_dir.mkdir()
    settings = load_settings(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "WARNING",
            "DATABASE_URL": "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
            "AUTO_CREATE_TABLES": "false",
            "RAG_ENABLED": "true",
            "RAG_DOCS_DIR": str(docs_dir),
            "RAG_USE_LLM_GRADER": "false",
            "AUTO_INVESTIGATE_ON_WEBHOOK": "true",
            "REQUIRE_APPROVAL_AUTH": "true",
            "APPROVAL_API_KEY": "approval-secret-key-123456",
        }
    )
    kb = HybridKnowledgeBase(docs_dir=docs_dir)
    llm = _SimpleLLM(
        [
            HypothesizeOutput(
                hypotheses=[
                    ProposedHypothesis(
                        claim="Atlas cluster paused",
                        falsifier="Cluster active",
                        target_file="none",
                        suggested_tool="none",
                    )
                ]
            ),
            ReportDraftOutput(
                summary="Atlas DNS lookup failed.",
                proposed_root_cause=None,
                timeline=["14:00 startup failed"],
                suggested_next_step="Unpause cluster in Atlas.",
                limitations=[],
            ),
        ]
    )
    app = create_app(
        settings=settings,
        knowledge_base=kb,
        llm_client=llm,
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )
    auth = {"Authorization": "Bearer approval-secret-key-123456"}

    with TestClient(app) as client:
        # Incoming webhook automatically queues & runs background investigation
        inc = client.post(
            "/api/v1/incidents",
            json={
                "source": "monitoring",
                "service": "krishimitra-api",
                "error_message": "MongoDB SRV NXDOMAIN",
            },
        )
        assert inc.status_code == 202
        assert inc.json()["status"] == "queued"

        pending = client.get("/api/v1/approvals/pending", headers=auth)
        assert pending.status_code == 200
        assert len(pending.json()) == 1
        inv_id = pending.json()[0]["investigation_id"]

        # Approve investigation
        dec = client.post(
            f"/api/v1/investigations/{inv_id}/decision",
            headers=auth,
            json={"action": "approve", "reviewer_id": "kush"},
        )
        assert dec.status_code == 200
        assert dec.json()["status"] == "published"

        # Save approved report back to RAG knowledge base
        archived = client.post(
            f"/api/v1/rag/from-investigation/{inv_id}?service=krishimitra-api",
            headers=auth,
        )
        assert archived.status_code == 201
        assert archived.json()["total_chunks"] >= 1

        # Global audit feed returns real events
        audit = client.get("/api/v1/audit")
        assert audit.status_code == 200
        event_types = {e["event_type"] for e in audit.json()}
        assert "investigation_paused_for_approval" in event_types
        assert "investigation_published" in event_types

"""Integration tests for corrective RAG inside LangGraph and the RAG FastAPI routes."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

from fastapi.testclient import TestClient
from pydantic import BaseModel
from tests.conftest import make_test_db

from incidentiq.agents.graph import build_investigation_graph
from incidentiq.agents.state import (
    EvidenceEvaluationOutput,
    HypothesizeOutput,
    ProposedHypothesis,
    ReportDraftOutput,
)
from incidentiq.agents.tools import ReadOnlyToolExecutor
from incidentiq.core.config import Settings
from incidentiq.main import create_app
from incidentiq.rag.grading import RAGGradeOutput, RAGRewriteOutput
from incidentiq.rag.retrieval import HybridKnowledgeBase

TModel = TypeVar("TModel", bound=BaseModel)
KB_DIR = Path(__file__).parents[1] / "fixtures" / "knowledge_base"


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
        item = self._responses.pop(0)
        assert isinstance(item, response_model)
        return item, 80


async def test_corrective_rag_rewrites_bounded_and_cites_real_docs() -> None:
    kb = HybridKnowledgeBase(docs_dir=KB_DIR)
    kb.ingest()

    # First grade returns 'low' -> triggers rewrite #1 -> second grade returns 'relevant'.
    llm = _ScriptedLLM(
        [
            RAGGradeOutput(grade="low", reason="Initial query too broad"),
            RAGRewriteOutput(rewritten_query="checkout ConnectionTimeout PAYMENT_API_URL"),
            RAGGradeOutput(grade="relevant", reason="Matched payment timeout runbook"),
            HypothesizeOutput(
                hypotheses=[
                    ProposedHypothesis(
                        claim="Misconfigured PAYMENT_API_URL",
                        falsifier="URL unchanged",
                        target_file="none",
                        suggested_tool="none",
                    )
                ]
            ),
            ReportDraftOutput(
                summary="Found relevant runbook after 1 rewrite.",
                proposed_root_cause=None,
                timeline=[],
                suggested_next_step="Verify PAYMENT_API_URL.",
                limitations=[],
            ),
        ]
    )
    graph = build_investigation_graph(
        llm=llm,
        tool_executor=ReadOnlyToolExecutor(),
        knowledge_base=kb,
        rag_top_k=2,
        rag_max_rewrites=2,
        rag_use_llm_grader=True,
    )

    state = await graph.ainvoke(
        {
            "incident_id": "inc-rag-1",
            "investigation_id": "inv-rag-1",
            "service": "checkout",
            "raw_log": "ConnectionTimeout: payment-api",
            "fallback_error_message": "ConnectionTimeout: payment-api",
        }
    )

    assert state["rewrite_count"] == 1
    assert state["retrieval_grade"] == "relevant"
    assert len(state["retrieved_docs"]) == 2
    assert "runbook_payment_timeout.md" in state["documentation_note"] or (
        "postmortem_2026_11_payment_url.md" in state["documentation_note"]
    )


async def test_corrective_rag_stops_after_max_rewrites_without_fabricating() -> None:
    kb = HybridKnowledgeBase(docs_dir=KB_DIR)
    kb.ingest()

    llm = _ScriptedLLM(
        [
            RAGGradeOutput(grade="low", reason="Unrelated"),
            RAGRewriteOutput(rewritten_query="unrelated rewrite 1"),
            RAGGradeOutput(grade="low", reason="Still unrelated"),
            RAGRewriteOutput(rewritten_query="unrelated rewrite 2"),
            RAGGradeOutput(grade="low", reason="Still unrelated"),
            HypothesizeOutput(
                hypotheses=[
                    ProposedHypothesis(
                        claim="Unknown cause",
                        falsifier="Check logs",
                        target_file="none",
                        suggested_tool="none",
                    )
                ]
            ),
            EvidenceEvaluationOutput(
                falsifier_observed="unclear",
                direct_proof_observed=False,
                supporting_log_quote=None,
                summary="unused",
            ),
        ]
    )
    # Replace trailing unused eval with report draft.
    llm._responses[-1] = ReportDraftOutput(
        summary="No relevant documentation found.",
        proposed_root_cause=None,
        timeline=[],
        suggested_next_step="Investigate logs manually.",
        limitations=[],
    )

    graph = build_investigation_graph(
        llm=llm,
        tool_executor=ReadOnlyToolExecutor(),
        knowledge_base=kb,
        rag_max_rewrites=2,
        rag_use_llm_grader=True,
    )

    state = await graph.ainvoke(
        {
            "incident_id": "inc-rag-2",
            "investigation_id": "inv-rag-2",
            "service": "checkout",
            "raw_log": "WeirdQuantumError: unknown",
            "fallback_error_message": "WeirdQuantumError",
        }
    )

    assert state["rewrite_count"] == 2
    assert state["retrieval_grade"] == "empty"
    assert state["retrieved_docs"] == []
    assert state["documentation_note"] == "No relevant prior documentation found."


def test_rag_api_ingest_and_search_routes(dev_settings: Settings) -> None:
    kb = HybridKnowledgeBase(docs_dir=KB_DIR)
    app = create_app(
        settings=dev_settings,
        knowledge_base=kb,
        db_manager_override=make_test_db(),
    )

    with TestClient(app) as client:
        ingest_resp = client.post("/api/v1/rag/ingest")
        assert ingest_resp.status_code == 200
        ingest_data = ingest_resp.json()
        assert ingest_data["total_chunks"] > 0

        search_resp = client.get(
            "/api/v1/rag/search?q=ModuleNotFoundError+pyproject.toml&top_k=2&service=api"
        )
        assert search_resp.status_code == 200
        hits = search_resp.json()
        assert len(hits) >= 1
        assert hits[0]["source_path"] == "runbook_dependency_missing.md"

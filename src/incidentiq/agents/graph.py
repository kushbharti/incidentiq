"""LangGraph StateGraph wiring with corrective RAG and durable human-approval gate."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, StateGraph

from incidentiq.agents.budgets import InvestigationBudget
from incidentiq.agents.nodes.approval import approval_gate_node, make_publish_node
from incidentiq.agents.nodes.ci_evidence import make_fetch_ci_evidence_node
from incidentiq.agents.nodes.hypothesize import make_followup_node, make_hypothesize_node
from incidentiq.agents.nodes.ledger import make_decide_node, make_update_ledger_node
from incidentiq.agents.nodes.report import make_draft_report_node
from incidentiq.agents.nodes.retrieve import (
    make_grade_docs_node,
    make_retrieve_node,
    make_rewrite_query_node,
)
from incidentiq.agents.nodes.triage import ingest_node, triage_node
from incidentiq.agents.nodes.verify import make_verify_node
from incidentiq.agents.routing import (
    route_after_approval_gate,
    route_after_ci_evidence,
    route_after_decide,
    route_after_followup,
    route_after_grade,
)
from incidentiq.agents.state import AgentState
from incidentiq.agents.tools import ReadOnlyToolExecutor
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.rag.retrieval import HybridKnowledgeBase
from incidentiq.services.publish_adapters import PublishAdapter


def build_investigation_graph(
    *,
    llm: StructuredLLMClient,
    tool_executor: ReadOnlyToolExecutor,
    budget: InvestigationBudget | None = None,
    knowledge_base: HybridKnowledgeBase | None = None,
    rag_top_k: int = 4,
    rag_max_rewrites: int = 2,
    rag_use_llm_grader: bool = True,
    checkpointer: Any | None = None,
    publish_adapter: PublishAdapter | None = None,
    enable_human_gate: bool = False,
    enable_followup: bool = False,
    max_rejections: int = 2,
) -> Any:
    """Compile the LangGraph investigation workflow.

    When `enable_human_gate=True` (with a durable `checkpointer`), execution pauses cleanly
    BEFORE `approval_gate`. Rejected runs never pass through `publish`.
    """
    active_budget = budget if budget is not None else InvestigationBudget()

    def _grade_router(state: AgentState) -> str:
        return route_after_grade(state, max_rewrites=rag_max_rewrites)

    def _approval_router(state: AgentState) -> str:
        return route_after_approval_gate(state, max_rejections=max_rejections)

    graph = StateGraph(AgentState)
    graph.add_node("ingest", ingest_node)
    graph.add_node("triage", triage_node)
    graph.add_node("retrieve", make_retrieve_node(knowledge_base, top_k=rag_top_k))
    graph.add_node(
        "grade_docs",
        make_grade_docs_node(
            llm,
            use_llm_grader=rag_use_llm_grader,
            max_rewrites=rag_max_rewrites,
        ),
    )
    graph.add_node(
        "rewrite_query",
        make_rewrite_query_node(llm, use_llm_rewriter=rag_use_llm_grader),
    )
    graph.add_node("fetch_ci_evidence", make_fetch_ci_evidence_node(tool_executor))
    graph.add_node("hypothesize", make_hypothesize_node(llm))
    graph.add_node("followup", make_followup_node(llm))
    graph.add_node("verify", make_verify_node(tool_executor, active_budget))
    graph.add_node("update_ledger", make_update_ledger_node(llm))
    graph.add_node(
        "decide",
        make_decide_node(active_budget, enable_followup=enable_followup, llm=llm),
    )
    graph.add_node("draft_report", make_draft_report_node(llm))

    graph.set_entry_point("ingest")
    graph.add_edge("ingest", "triage")
    graph.add_edge("triage", "retrieve")
    graph.add_edge("retrieve", "grade_docs")
    graph.add_conditional_edges(
        "grade_docs",
        _grade_router,
        {"rewrite_query": "rewrite_query", "fetch_ci_evidence": "fetch_ci_evidence"},
    )
    graph.add_edge("rewrite_query", "retrieve")
    graph.add_conditional_edges(
        "fetch_ci_evidence",
        route_after_ci_evidence,
        {"hypothesize": "hypothesize", "draft_report": "draft_report"},
    )
    graph.add_edge("hypothesize", "verify")
    graph.add_edge("verify", "update_ledger")
    graph.add_edge("update_ledger", "decide")
    graph.add_conditional_edges(
        "decide",
        route_after_decide,
        {"verify": "verify", "followup": "followup", "draft_report": "draft_report"},
    )
    graph.add_conditional_edges(
        "followup",
        route_after_followup,
        {"verify": "verify", "draft_report": "draft_report"},
    )

    if enable_human_gate:
        graph.add_node("approval_gate", approval_gate_node)
        graph.add_node("publish", make_publish_node(publish_adapter))
        graph.add_edge("draft_report", "approval_gate")
        graph.add_conditional_edges(
            "approval_gate",
            _approval_router,
            {
                "publish": "publish",
                "hypothesize": "hypothesize",
                "stop_rejected": END,
            },
        )
        graph.add_edge("publish", END)
        return graph.compile(
            checkpointer=checkpointer,
            interrupt_before=["approval_gate"],
        )

    graph.add_edge("draft_report", END)
    return graph.compile(checkpointer=checkpointer)

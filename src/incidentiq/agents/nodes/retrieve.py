"""Corrective RAG nodes: hybrid retrieve, relevance grade, and bounded query rewrite."""

from __future__ import annotations

import logging
from typing import Any

from incidentiq.agents.budgets import estimate_token_cost_usd
from incidentiq.agents.state import AgentState
from incidentiq.integrations.llm.factory import StructuredLLMClient
from incidentiq.prompts.rag import (
    RAG_GRADER_SYSTEM_PROMPT,
    RAG_REWRITE_SYSTEM_PROMPT,
    build_rag_grade_prompt,
    build_rag_rewrite_prompt,
)
from incidentiq.rag.grading import (
    RAGGradeOutput,
    RAGRewriteOutput,
    build_initial_rag_query,
    deterministic_grade_chunks,
    deterministic_rewrite_query,
)
from incidentiq.rag.retrieval import HybridKnowledgeBase

logger = logging.getLogger(__name__)


def make_retrieve_node(
    knowledge_base: HybridKnowledgeBase | None,
    *,
    top_k: int = 4,
) -> Any:
    """Create the hybrid retrieve node preserving exact source attribution."""

    async def retrieve_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        parsed = state.get("parsed")
        query = state.get("rag_query") or build_initial_rag_query(
            parsed,
            state.get("fallback_error_message", ""),
        )
        rewrite_count = state.get("rewrite_count", 0)

        if knowledge_base is None or knowledge_base.chunk_count == 0:
            trace.append("retrieve: knowledge base empty or disabled")
            return {
                "rag_query": query,
                "rewrite_count": rewrite_count,
                "retrieved_docs": [],
                "retrieval_grade": "empty",
                "documentation_note": "No relevant prior documentation found.",
                "trace_events": trace,
            }

        results = knowledge_base.search(
            query,
            top_k=top_k,
            service=state.get("service") or (parsed.service if parsed else None),
        )
        serialized = [
            {
                "chunk_id": item.chunk_id,
                "source": f"{item.source_path}#{item.section}",
                "source_path": item.source_path,
                "title": item.title,
                "section": item.section,
                "doc_type": item.doc_type,
                "service": item.service,
                "date": item.date or "",
                "score": str(item.score),
                "content": item.content,
            }
            for item in results
        ]
        trace.append(
            f"retrieve: query='{query[:80]}' returned {len(serialized)} chunk(s) "
            f"(rewrite={rewrite_count})"
        )
        return {
            "rag_query": query,
            "rewrite_count": rewrite_count,
            "retrieved_docs": serialized,
            "trace_events": trace,
        }

    return retrieve_node


def make_grade_docs_node(
    llm: StructuredLLMClient | None,
    *,
    use_llm_grader: bool = True,
    max_rewrites: int = 2,
) -> Any:
    """Create the relevance grader node deciding whether to accept, rewrite, or abstain."""

    async def grade_docs_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        docs = state.get("retrieved_docs", [])
        query = state.get("rag_query", "")
        rewrite_count = state.get("rewrite_count", 0)
        token_count = state.get("token_count", 0)
        cost = state.get("estimated_cost_usd", 0.0)

        if not docs:
            trace.append("grade_docs: empty (no documents retrieved)")
            return {
                "retrieval_grade": "empty",
                "documentation_note": "No relevant prior documentation found.",
                "trace_events": trace,
            }

        # Reconstruct RetrievedChunk objects only for deterministic fallback scoring.
        from incidentiq.rag.ingestion import RetrievedChunk

        chunks = [
            RetrievedChunk(
                chunk_id=d["chunk_id"],
                source_path=d["source_path"],
                title=d["title"],
                section=d["section"],
                service=d.get("service", "general"),
                doc_type=d.get("doc_type", "doc"),
                date=d.get("date") or None,
                content=d["content"],
                score=float(d.get("score", "0") or "0"),
            )
            for d in docs
        ]
        grade, reason = deterministic_grade_chunks(query, chunks)

        if use_llm_grader and llm is not None:
            docs_text = "\n\n".join(
                f"[{d['source']}] ({d.get('doc_type', 'doc')})\n{d['content'][:600]}" for d in docs
            )
            try:
                output, used_tokens = await llm.generate_structured(
                    system_prompt=RAG_GRADER_SYSTEM_PROMPT,
                    user_prompt=build_rag_grade_prompt(
                        incident_query=query,
                        docs_text=docs_text,
                    ),
                    response_model=RAGGradeOutput,
                )
                grade = output.grade
                reason = output.reason
                token_count += used_tokens
                cost += estimate_token_cost_usd(used_tokens)
            except Exception as exc:
                logger.warning(
                    "RAG grader LLM failed (%s); using lexical grade.", type(exc).__name__
                )

        if grade == "relevant":
            citations = ", ".join(dict.fromkeys(d["source"] for d in docs))
            doc_note = f"Found {len(docs)} relevant documentation excerpt(s): {citations}."
            trace.append(f"grade_docs: relevant ({reason})")
            return {
                "retrieval_grade": "relevant",
                "documentation_note": doc_note,
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
                "trace_events": trace,
            }

        # Still low after exhausting rewrite budget => drop irrelevant docs & state clearly.
        if rewrite_count >= max_rewrites:
            trace.append(
                f"grade_docs: low after {rewrite_count} rewrite(s); continuing without docs"
            )
            return {
                "retrieved_docs": [],
                "retrieval_grade": "empty",
                "documentation_note": "No relevant prior documentation found.",
                "token_count": token_count,
                "estimated_cost_usd": round(cost, 6),
                "trace_events": trace,
            }

        trace.append(f"grade_docs: low ({reason}); will rewrite query")
        return {
            "retrieval_grade": "low",
            "token_count": token_count,
            "estimated_cost_usd": round(cost, 6),
            "trace_events": trace,
        }

    return grade_docs_node


def make_rewrite_query_node(
    llm: StructuredLLMClient | None,
    *,
    use_llm_rewriter: bool = True,
) -> Any:
    """Create the bounded query rewrite node for corrective RAG."""

    async def rewrite_query_node(state: AgentState) -> dict[str, Any]:
        trace = list(state.get("trace_events", []))
        parsed = state.get("parsed")
        prev_query = state.get("rag_query", "")
        next_count = state.get("rewrite_count", 0) + 1
        token_count = state.get("token_count", 0)
        cost = state.get("estimated_cost_usd", 0.0)

        rewritten = deterministic_rewrite_query(
            parsed,
            previous_query=prev_query,
            attempt=next_count,
        )

        if use_llm_rewriter and llm is not None:
            try:
                output, used_tokens = await llm.generate_structured(
                    system_prompt=RAG_REWRITE_SYSTEM_PROMPT,
                    user_prompt=build_rag_rewrite_prompt(
                        previous_query=prev_query,
                        parsed_summary=parsed.model_dump_json() if parsed else "{}",
                    ),
                    response_model=RAGRewriteOutput,
                )
                rewritten = output.rewritten_query.strip()
                token_count += used_tokens
                cost += estimate_token_cost_usd(used_tokens)
            except Exception as exc:
                logger.warning(
                    "RAG rewrite LLM failed (%s); using deterministic rewrite.",
                    type(exc).__name__,
                )

        trace.append(f"rewrite_query: attempt {next_count} -> '{rewritten[:80]}'")
        return {
            "rag_query": rewritten,
            "rewrite_count": next_count,
            "token_count": token_count,
            "estimated_cost_usd": round(cost, 6),
            "trace_events": trace,
        }

    return rewrite_query_node

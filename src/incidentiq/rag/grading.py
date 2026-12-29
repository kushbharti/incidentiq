"""Corrective RAG relevance grading and deterministic/LLM query rewriting."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from incidentiq.rag.ingestion import RetrievedChunk, tokenize_for_bm25
from incidentiq.schemas.incidents import ParsedIncident

RetrievalGrade = Literal["relevant", "low", "empty"]

_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "after",
        "error",
        "failed",
        "failure",
        "not",
        "was",
        "are",
        "into",
        "have",
        "has",
        "been",
    }
)


class RAGGradeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grade: Literal["relevant", "low"]
    reason: str = Field(min_length=1, max_length=300)


class RAGRewriteOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rewritten_query: str = Field(min_length=2, max_length=200)


def build_initial_rag_query(parsed: ParsedIncident | None, fallback_message: str) -> str:
    """Build a concise initial retrieval query from structured incident facts."""
    if parsed is None:
        return fallback_message.strip()[:200]

    parts: list[str] = []
    if parsed.service and parsed.service != "unknown":
        parts.append(parsed.service)
    if parsed.error_type:
        parts.append(parsed.error_type)
    if parsed.missing_env_key:
        parts.append(parsed.missing_env_key)
    if parsed.missing_dependency:
        parts.append(parsed.missing_dependency)
    if parsed.primary_file:
        parts.append(parsed.primary_file)
    if parsed.error_message:
        parts.append(parsed.error_message[:120])

    query = " ".join(parts).strip()
    return query or fallback_message.strip()[:200]


def deterministic_grade_chunks(
    query: str,
    chunks: list[RetrievedChunk],
) -> tuple[RetrievalGrade, str]:
    """Fast lexical relevance check requiring meaningful overlap with query identifiers."""
    if not chunks:
        return "empty", "No documents returned from the knowledge base."

    query_tokens = {
        tok for tok in tokenize_for_bm25(query) if tok not in _STOP_WORDS and len(tok) >= 3
    }
    if not query_tokens:
        return "low", "Incident query lacked distinctive technical terms."

    best_overlap = 0
    best_ratio = 0.0
    for chunk in chunks:
        doc_tokens = set(tokenize_for_bm25(f"{chunk.title} {chunk.section} {chunk.content}"))
        overlap = len(query_tokens & doc_tokens)
        ratio = overlap / len(query_tokens)
        if overlap > best_overlap:
            best_overlap = overlap
            best_ratio = ratio

    if best_overlap >= 2 or (best_overlap >= 1 and best_ratio >= 0.5):
        return "relevant", f"Matched {best_overlap} distinctive incident term(s)."
    return "low", f"Weak lexical overlap ({best_overlap} matched term(s))."


def deterministic_rewrite_query(
    parsed: ParsedIncident | None,
    *,
    previous_query: str,
    attempt: int,
) -> str:
    """Fallback query rewriter emphasizing code symbols, env keys, and dependency names."""
    if parsed is None:
        return previous_query

    if attempt == 1:
        terms = [
            parsed.error_type or "",
            parsed.missing_env_key or "",
            parsed.missing_dependency or "",
            parsed.primary_file or "",
            parsed.service if parsed.service != "unknown" else "",
        ]
    else:
        category = parsed.error_category.replace("_", " ")
        terms = [category, parsed.service, "runbook", "post mortem"]

    rewritten = " ".join(term for term in terms if term).strip()
    return rewritten or previous_query

"""Unit tests for document ingestion, hybrid Chroma+BM25 retrieval, and grading."""

from __future__ import annotations

from pathlib import Path

from incidentiq.rag.grading import (
    build_initial_rag_query,
    deterministic_grade_chunks,
    deterministic_rewrite_query,
)
from incidentiq.rag.ingestion import load_and_chunk_documents
from incidentiq.rag.retrieval import HybridKnowledgeBase
from incidentiq.schemas.incidents import ParsedIncident

KB_DIR = Path(__file__).parents[1] / "fixtures" / "knowledge_base"


def test_load_and_chunk_preserves_frontmatter_and_citations(tmp_path: Path) -> None:
    doc = tmp_path / "runbook_secret.md"
    doc.write_text(
        "---\n"
        "title: Sample Runbook\n"
        "service: checkout\n"
        "doc_type: runbook\n"
        "date: 2026-12-01\n"
        "---\n\n"
        "# Sample Runbook\n\n"
        "## Symptoms\n"
        "ConnectionTimeout with api_key=sk-proj-secret1234567890\n",
        encoding="utf-8",
    )
    chunks = load_and_chunk_documents(tmp_path)
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.source_path == "runbook_secret.md"
    assert chunk.title == "Sample Runbook"
    assert chunk.section == "Symptoms"
    assert chunk.service == "checkout"
    assert chunk.doc_type == "runbook"
    assert "sk-proj-secret1234567890" not in chunk.content
    assert "[REDACTED]" in chunk.content


def test_hybrid_knowledge_base_ingests_dedupes_and_searches() -> None:
    kb = HybridKnowledgeBase(docs_dir=KB_DIR)
    first = kb.ingest()
    assert first.total_chunks > 0
    assert first.added_or_updated == first.total_chunks
    assert first.skipped_unchanged == 0

    # Re-ingesting unchanged files skips all chunks cleanly.
    second = kb.ingest()
    assert second.added_or_updated == 0
    assert second.skipped_unchanged == first.total_chunks
    assert second.removed_stale == 0

    hits = kb.search("ConnectionTimeout PAYMENT_API_URL checkout", top_k=3, service="checkout")
    assert len(hits) >= 1
    assert any("payment" in hit.source_path.lower() for hit in hits)
    assert all(hit.score > 0 for hit in hits)


def test_empty_corpus_returns_empty_gracefully(tmp_path: Path) -> None:
    kb = HybridKnowledgeBase(docs_dir=tmp_path)
    summary = kb.ingest()
    assert summary.total_chunks == 0
    assert kb.search("anything") == []


def test_deterministic_grading_and_rewriting() -> None:
    kb = HybridKnowledgeBase(docs_dir=KB_DIR)
    kb.ingest()

    relevant_hits = kb.search("ConnectionTimeout PAYMENT_API_URL checkout", top_k=2)
    grade, _ = deterministic_grade_chunks("ConnectionTimeout PAYMENT_API_URL", relevant_hits)
    assert grade == "relevant"

    empty_grade, _ = deterministic_grade_chunks("anything", [])
    assert empty_grade == "empty"

    low_grade, _ = deterministic_grade_chunks(
        "kubernetes ingress certificate rotation", relevant_hits
    )
    assert low_grade == "low"

    parsed = ParsedIncident(
        service="checkout",
        error_category="network_timeout",
        error_type="ConnectionTimeout",
        error_message="timed out calling payment-api",
        primary_file="src/payment_client.py",
        missing_env_key="PAYMENT_API_URL",
    )
    initial = build_initial_rag_query(parsed, "fallback")
    assert "PAYMENT_API_URL" in initial
    assert "ConnectionTimeout" in initial

    rewrite1 = deterministic_rewrite_query(parsed, previous_query="bad query", attempt=1)
    assert "src/payment_client.py" in rewrite1
    rewrite2 = deterministic_rewrite_query(parsed, previous_query=rewrite1, attempt=2)
    assert "network timeout" in rewrite2

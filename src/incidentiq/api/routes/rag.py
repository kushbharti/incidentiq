"""Knowledge-base ingestion, upload, listing, post-mortem archival, and hybrid search routes."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from incidentiq.api.dependencies import (
    get_app_settings,
    get_investigation_service,
    get_knowledge_base,
    require_approval_auth,
)
from incidentiq.core.config import Settings
from incidentiq.core.exceptions import ConflictError, IncidentIQError, PayloadTooLargeError
from incidentiq.core.security import redact_secrets
from incidentiq.rag.ingestion import SUPPORTED_EXTENSIONS, RetrievedChunk
from incidentiq.rag.retrieval import (
    HybridKnowledgeBase,
    IngestionSummary,
    KnowledgeDocumentSummary,
)
from incidentiq.services.investigation_service import InvestigationService

router = APIRouter(prefix="/rag", tags=["rag"])

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SAFE_META_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _sanitize_filename(raw_name: str) -> str:
    base = Path(raw_name).name.strip()
    suffix = Path(base).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise IncidentIQError(
            f"Unsupported file type '{suffix or 'none'}'. Allowed: .md, .txt.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="unsupported_file_type",
        )
    stem = _SAFE_NAME_RE.sub("_", Path(base).stem).strip("._-") or "document"
    return f"{stem[:80]}{suffix}"


def _sanitize_meta(value: str, fallback: str) -> str:
    cleaned = _SAFE_META_RE.sub("-", value.strip().lower()).strip("-")
    return cleaned[:64] or fallback


@router.post("/ingest", response_model=IngestionSummary)
async def ingest_documents(
    kb: Annotated[HybridKnowledgeBase, Depends(get_knowledge_base)],
) -> IngestionSummary:
    """Incrementally index runbooks, ADRs, and post-mortems into PostgreSQL pgvector + BM25."""
    return kb.ingest()


@router.get("/documents", response_model=list[KnowledgeDocumentSummary])
async def list_documents(
    kb: Annotated[HybridKnowledgeBase, Depends(get_knowledge_base)],
) -> list[KnowledgeDocumentSummary]:
    """List all indexed source documents and their chunk counts."""
    return kb.list_documents()


@router.post("/upload", response_model=IngestionSummary, status_code=status.HTTP_201_CREATED)
async def upload_document(
    kb: Annotated[HybridKnowledgeBase, Depends(get_knowledge_base)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    file: Annotated[UploadFile, File(description="Markdown (.md) or plain text (.txt) document")],
    title: Annotated[str | None, Form(max_length=160)] = None,
    service: Annotated[str, Form(max_length=80)] = "general",
    doc_type: Annotated[str, Form(max_length=40)] = "runbook",
) -> IngestionSummary:
    """Upload a runbook, ADR, or post-mortem, redact secrets, and re-index immediately."""
    safe_name = _sanitize_filename(file.filename or "document.md")
    raw_bytes = await file.read()
    if not raw_bytes:
        raise IncidentIQError(
            "Uploaded document is empty.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="empty_file",
        )
    if len(raw_bytes) > settings.rag_max_upload_bytes:
        raise PayloadTooLargeError(
            f"Document exceeds max upload size of {settings.rag_max_upload_bytes} bytes."
        )

    text = redact_secrets(raw_bytes.decode("utf-8", errors="replace")).strip()
    if not text:
        raise IncidentIQError(
            "Uploaded document contains no readable text.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="empty_file",
        )

    safe_service = _sanitize_meta(service, "general")
    safe_type = _sanitize_meta(doc_type, "runbook")
    today = datetime.now(tz=UTC).date().isoformat()
    doc_title = (title or Path(safe_name).stem.replace("_", " ").title()).replace("\n", " ").strip()

    # Prepend normalized frontmatter if the uploaded file does not already provide it.
    if text.startswith("---\n"):
        final_content = f"{text}\n"
    else:
        final_content = (
            f"---\n"
            f"title: {doc_title}\n"
            f"service: {safe_service}\n"
            f"doc_type: {safe_type}\n"
            f"date: {today}\n"
            f"---\n\n"
            f"{text}\n"
        )

    target_dir = kb.docs_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = (target_dir / safe_name).resolve()
    if target_dir not in target_path.parents:
        raise IncidentIQError(
            "Invalid destination path.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="invalid_path",
        )
    target_path.write_text(final_content, encoding="utf-8")
    return kb.ingest()


@router.post(
    "/from-investigation/{investigation_id}",
    response_model=IngestionSummary,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_approval_auth)],
)
async def archive_investigation_to_rag(
    investigation_id: UUID,
    kb: Annotated[HybridKnowledgeBase, Depends(get_knowledge_base)],
    inv_service: Annotated[InvestigationService, Depends(get_investigation_service)],
    service: Annotated[str, Query(max_length=80)] = "general",
) -> IngestionSummary:
    """Save an approved/published investigation report as a searchable post-mortem."""
    inv = inv_service.get_investigation(investigation_id)
    if inv.approval_status not in {"approved", "edited"} or inv.final_report is None:
        raise ConflictError(
            "Only approved or edited investigations with a final report may be archived to RAG."
        )

    report = inv.final_report
    today = datetime.now(tz=UTC).date().isoformat()
    safe_service = _sanitize_meta(service, "general")
    filename = f"postmortem_{today}_{str(investigation_id)[:8]}.md"

    evidence_lines = (
        "\n".join(
            f"- **{item.id}** (`{item.source}` · `{item.artifact}`): {item.summary}"
            for item in report.evidence_items
        )
        or "- No tool evidence recorded."
    )
    timeline_lines = "\n".join(f"- {entry}" for entry in report.timeline) or "- No timeline events."

    root_cause_text = redact_secrets(
        report.proposed_root_cause or "Inconclusive — no root cause asserted."
    )
    markdown = (
        f"---\n"
        f"title: Post-Mortem {str(investigation_id)[:8]}\n"
        f"service: {safe_service}\n"
        f"doc_type: post_mortem\n"
        f"date: {today}\n"
        f"---\n\n"
        f"# Post-Mortem: Investigation {str(investigation_id)[:8]}\n\n"
        f"## Summary\n{redact_secrets(report.summary)}\n\n"
        f"## Root Cause\n{root_cause_text}\n\n"
        f"## Timeline\n{timeline_lines}\n\n"
        f"## Evidence\n{evidence_lines}\n\n"
        f"## Suggested Next Step\n{redact_secrets(report.suggested_next_step)}\n"
    )

    target_dir = kb.docs_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / filename).write_text(markdown, encoding="utf-8")
    return kb.ingest()


@router.get("/search", response_model=list[RetrievedChunk])
async def search_documents(
    kb: Annotated[HybridKnowledgeBase, Depends(get_knowledge_base)],
    q: Annotated[str, Query(min_length=1, max_length=300, description="Search query")],
    top_k: Annotated[int, Query(ge=1, le=10)] = 4,
    service: Annotated[str | None, Query(description="Optional service name boost")] = None,
) -> list[RetrievedChunk]:
    """Run hybrid vector + BM25 search and return attributed document chunks."""
    if kb.chunk_count == 0:
        kb.ingest()
    return kb.search(q, top_k=top_k, service=service)

"""SQLAlchemy 2.x ORM models for incidents, investigations, approvals, and audit trails."""

from __future__ import annotations

from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 256


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base."""


class IncidentORM(Base):
    """Stored incident records with unique deduplication key."""

    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(32), default="received")
    service: Mapped[str] = mapped_column(String(120), index=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str] = mapped_column(Text)
    raw_log: Mapped[str | None] = mapped_column(Text, nullable=True)
    repo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    parsed_json: Mapped[str] = mapped_column(Text)


class InvestigationORM(Base):
    """Persisted LangGraph investigation state, evidence ledger, and approval status."""

    __tablename__ = "investigations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    incident_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), index=True, default="running")
    outcome: Mapped[str] = mapped_column(String(32), default="inconclusive")
    confidence: Mapped[str] = mapped_column(String(16), default="none")
    approval_status: Mapped[str] = mapped_column(String(24), index=True, default="pending")
    reviewer_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reviewer_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_count: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)

    iteration_count: Mapped[int] = mapped_column(Integer, default=0)
    tool_call_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_call_count: Mapped[int] = mapped_column(Integer, default=0)
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    budget_exhausted_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    hypotheses_json: Mapped[str] = mapped_column(Text, default="[]")
    evidence_log_json: Mapped[str] = mapped_column(Text, default="[]")
    tool_history_json: Mapped[str] = mapped_column(Text, default="[]")
    report_draft_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    final_report_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace_events_json: Mapped[str] = mapped_column(Text, default="[]")

    publish_receipt_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )


class ApprovalORM(Base):
    """Immutable record of each human review decision and publication attempt."""

    __tablename__ = "approvals"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_approvals_idempotency_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    investigation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("investigations.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(16))  # approve | edit | reject
    reviewer_id: Mapped[str] = mapped_column(String(120))
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    edited_report_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    publish_status: Mapped[str] = mapped_column(String(24), default="not_applicable")
    publish_receipt_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class AuditLogORM(Base):
    """Append-only audit trail covering lifecycle, tool calls, decisions, and publishes."""

    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    investigation_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    incident_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(120), default="system")
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class KnowledgeChunkORM(Base):
    """RAG knowledge-base chunks and pgvector embeddings stored inside PostgreSQL."""

    __tablename__ = "knowledge_chunks"

    chunk_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(16), index=True)
    source_path: Mapped[str] = mapped_column(String(500), index=True)
    title: Mapped[str] = mapped_column(String(300))
    section: Mapped[str] = mapped_column(String(300))
    service: Mapped[str] = mapped_column(String(120), index=True, default="general")
    doc_type: Mapped[str] = mapped_column(String(64), default="doc")
    date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(32))
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )


class AutomationRuleORM(Base):
    """Configurable automation rules controlling event-triggered investigations."""

    __tablename__ = "automation_rules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    enabled: Mapped[int] = mapped_column(Integer, default=1)  # 1=true, 0=false (portable SQL)
    event_source: Mapped[str] = mapped_column(String(40), index=True)  # github_actions | monitoring
    repo_or_service: Mapped[str | None] = mapped_column(String(200), nullable=True)
    action: Mapped[str] = mapped_column(String(40), default="auto_investigate")
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_investigation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )


class IncomingEventORM(Base):
    """Observed webhook and alert events, tracked separately from investigations."""

    __tablename__ = "incoming_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source: Mapped[str] = mapped_column(String(40), index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    repo_or_service: Mapped[str] = mapped_column(String(200), index=True)
    processing_status: Mapped[str] = mapped_column(String(32), index=True, default="received")
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    incident_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    investigation_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    rule_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    summary_json: Mapped[str] = mapped_column(Text, default="{}")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

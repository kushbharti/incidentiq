"""Initial schema for incidents, investigations, approvals, and audit logs.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "incidents",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("dedupe_key", sa.String(length=64), nullable=False, unique=True),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("service", sa.String(length=120), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("raw_log", sa.Text(), nullable=True),
        sa.Column("repo", sa.String(length=200), nullable=True),
        sa.Column("commit_sha", sa.String(length=40), nullable=True),
        sa.Column("run_id", sa.String(length=100), nullable=True),
        sa.Column("external_id", sa.String(length=160), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("parsed_json", sa.Text(), nullable=False),
    )
    op.create_index("ix_incidents_dedupe_key", "incidents", ["dedupe_key"])
    op.create_index("ix_incidents_source", "incidents", ["source"])
    op.create_index("ix_incidents_service", "incidents", ["service"])

    op.create_table(
        "investigations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "incident_id",
            sa.String(length=36),
            sa.ForeignKey("incidents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("approval_status", sa.String(length=24), nullable=False),
        sa.Column("reviewer_id", sa.String(length=120), nullable=True),
        sa.Column("reviewer_feedback", sa.Text(), nullable=True),
        sa.Column("rejection_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("iteration_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tool_call_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicate_call_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("budget_exhausted_reason", sa.Text(), nullable=True),
        sa.Column("hypotheses_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("evidence_log_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("tool_history_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("report_draft_json", sa.Text(), nullable=True),
        sa.Column("final_report_json", sa.Text(), nullable=True),
        sa.Column("trace_events_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("publish_receipt_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_investigations_incident_id", "investigations", ["incident_id"])
    op.create_index("ix_investigations_status", "investigations", ["status"])
    op.create_index("ix_investigations_approval_status", "investigations", ["approval_status"])

    op.create_table(
        "approvals",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "investigation_id",
            sa.String(length=36),
            sa.ForeignKey("investigations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("reviewer_id", sa.String(length=120), nullable=False),
        sa.Column("feedback", sa.Text(), nullable=True),
        sa.Column("edited_report_json", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("publish_status", sa.String(length=24), nullable=False),
        sa.Column("publish_receipt_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_approvals_idempotency_key"),
    )
    op.create_index("ix_approvals_investigation_id", "approvals", ["investigation_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("investigation_id", sa.String(length=36), nullable=True),
        sa.Column("incident_id", sa.String(length=36), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_logs_investigation_id", "audit_logs", ["investigation_id"])
    op.create_index("ix_audit_logs_incident_id", "audit_logs", ["incident_id"])
    op.create_index("ix_audit_logs_event_type", "audit_logs", ["event_type"])

    op.create_table(
        "knowledge_chunks",
        sa.Column("chunk_id", sa.String(length=32), primary_key=True),
        sa.Column("doc_id", sa.String(length=16), nullable=False),
        sa.Column("source_path", sa.String(length=500), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("section", sa.String(length=300), nullable=False),
        sa.Column("service", sa.String(length=120), nullable=False),
        sa.Column("doc_type", sa.String(length=64), nullable=False),
        sa.Column("date", sa.String(length=32), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=32), nullable=False),
        sa.Column("embedding", Vector(256), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_knowledge_chunks_doc_id", "knowledge_chunks", ["doc_id"])
    op.create_index("ix_knowledge_chunks_source_path", "knowledge_chunks", ["source_path"])
    op.create_index("ix_knowledge_chunks_service", "knowledge_chunks", ["service"])


def downgrade() -> None:
    op.drop_table("knowledge_chunks")
    op.drop_table("audit_logs")
    op.drop_table("approvals")
    op.drop_table("investigations")
    op.drop_table("incidents")

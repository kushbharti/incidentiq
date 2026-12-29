"""Add incoming_events and automation_rules tables.

Revision ID: 0002_events_and_rules
Revises: 0001_initial_schema
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_events_and_rules"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automation_rules",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("enabled", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("event_source", sa.String(length=40), nullable=False),
        sa.Column("repo_or_service", sa.String(length=200), nullable=True),
        sa.Column(
            "action",
            sa.String(length=40),
            nullable=False,
            server_default="auto_investigate",
        ),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_investigation_id", sa.String(length=36), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_automation_rules_event_source", "automation_rules", ["event_source"])

    op.create_table(
        "incoming_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("repo_or_service", sa.String(length=200), nullable=False),
        sa.Column("processing_status", sa.String(length=32), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("incident_id", sa.String(length=36), nullable=True),
        sa.Column("investigation_id", sa.String(length=36), nullable=True),
        sa.Column("rule_id", sa.String(length=36), nullable=True),
        sa.Column("summary_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_incoming_events_source", "incoming_events", ["source"])
    op.create_index("ix_incoming_events_event_type", "incoming_events", ["event_type"])
    op.create_index("ix_incoming_events_repo_or_service", "incoming_events", ["repo_or_service"])
    op.create_index(
        "ix_incoming_events_processing_status", "incoming_events", ["processing_status"]
    )
    op.create_index("ix_incoming_events_incident_id", "incoming_events", ["incident_id"])
    op.create_index("ix_incoming_events_investigation_id", "incoming_events", ["investigation_id"])


def downgrade() -> None:
    op.drop_table("incoming_events")
    op.drop_table("automation_rules")

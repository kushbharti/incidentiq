"""Shared pytest fixtures for IncidentIQ (PostgreSQL-only production architecture)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from incidentiq.core.config import Settings, load_settings
from incidentiq.db.models import (
    ApprovalORM,
    AuditLogORM,
    AutomationRuleORM,
    IncidentORM,
    IncomingEventORM,
    InvestigationORM,
)
from incidentiq.db.session import DatabaseManager
from incidentiq.main import create_app


class _UnitTestDBManager(DatabaseManager):
    """Lightweight test double for relational tables when no Postgres daemon is running."""

    def __init__(self) -> None:
        self.database_url = "postgresql+psycopg://test:test@localhost:5433/test"
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )
        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            future=True,
        )
        self.create_all()

    def ensure_pgvector(self) -> None:
        return None

    def create_all(self) -> None:
        # Create relational domain tables (knowledge_chunks uses pgvector in live PostgreSQL).
        for orm in (
            IncidentORM,
            InvestigationORM,
            ApprovalORM,
            AuditLogORM,
            AutomationRuleORM,
            IncomingEventORM,
        ):
            orm.__table__.create(bind=self.engine, checkfirst=True)  # type: ignore[attr-defined]

    def dispose(self) -> None:
        # Keep in-memory StaticPool alive across simulated app restarts in unit tests.
        return None


def make_test_db() -> Any:
    return _UnitTestDBManager()


@pytest.fixture
def dev_settings() -> Settings:
    return load_settings(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "WARNING",
            "LOG_JSON": "true",
            "REQUIRE_WEBHOOK_SIGNATURE": "false",
            "WEBHOOK_SECRET": "",
            "DATABASE_URL": "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
            "AUTO_CREATE_TABLES": "false",
            "REQUIRE_APPROVAL_AUTH": "false",
            "APPROVAL_API_KEY": "",
            "RAG_ENABLED": "false",
        }
    )


@pytest.fixture
def signed_settings() -> Settings:
    return load_settings(
        {
            "APP_ENV": "test",
            "LOG_LEVEL": "WARNING",
            "LOG_JSON": "true",
            "REQUIRE_WEBHOOK_SIGNATURE": "true",
            "WEBHOOK_SECRET": "super-secret-webhook-key-123456",
            "WEBHOOK_MAX_AGE_SECONDS": "300",
            "DATABASE_URL": "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
            "AUTO_CREATE_TABLES": "false",
            "REQUIRE_APPROVAL_AUTH": "true",
            "APPROVAL_API_KEY": "test-approval-api-key-123456",
            "RAG_ENABLED": "false",
        }
    )


@pytest.fixture
def client(dev_settings: Settings) -> Iterator[TestClient]:
    app = create_app(
        settings=dev_settings,
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def signed_client(signed_settings: Settings) -> Iterator[TestClient]:
    app = create_app(
        settings=signed_settings,
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )
    with TestClient(app) as test_client:
        yield test_client

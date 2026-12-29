"""PostgreSQL SQLAlchemy engine, pgvector bootstrap, and session management."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from incidentiq.db.models import Base

DOMAIN_TABLES = (
    "audit_logs",
    "approvals",
    "investigations",
    "incoming_events",
    "automation_rules",
    "incidents",
    "knowledge_chunks",
)
CHECKPOINT_TABLES = (
    "checkpoint_writes",
    "checkpoint_blobs",
    "checkpoints",
    "checkpoint_migrations",
)


def build_engine(database_url: str) -> Engine:
    """Create a PostgreSQL SQLAlchemy engine with connection liveness probing."""
    return create_engine(database_url, pool_pre_ping=True, future=True)


class DatabaseManager:
    """Owns the PostgreSQL SQLAlchemy Engine and Session factory for an app instance."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.engine = build_engine(database_url)
        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            future=True,
        )

    def ensure_pgvector(self) -> None:
        """Enable pgvector extension inside PostgreSQL when missing."""
        with self.engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))

    def create_all(self) -> None:
        """Ensure pgvector extension exists and create domain tables."""
        self.ensure_pgvector()
        Base.metadata.create_all(bind=self.engine)

    def truncate_all(self, *, include_checkpoints: bool = True) -> list[str]:
        """Truncate all IncidentIQ tables (and optionally LangGraph checkpoints)."""
        truncated: list[str] = []
        with self.engine.begin() as conn:
            existing = {
                row[0]
                for row in conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).fetchall()
            }
            targets = list(DOMAIN_TABLES)
            if include_checkpoints:
                targets.extend(CHECKPOINT_TABLES)
            present = [name for name in targets if name in existing]
            if present:
                joined = ", ".join(f'"{name}"' for name in present)
                conn.execute(text(f"TRUNCATE TABLE {joined} RESTART IDENTITY CASCADE"))
                truncated = present
        return truncated

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Yield a transactional SQLAlchemy session."""
        db_session = self._session_factory()
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise
        finally:
            db_session.close()

    def health_check(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.exec_driver_sql("SELECT 1")
            return True
        except Exception:
            return False

    def dispose(self) -> None:
        self.engine.dispose()

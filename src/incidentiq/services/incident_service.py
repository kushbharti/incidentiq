"""Incident ingestion, deduplication, and storage interface (in-memory for Phase 1)."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from incidentiq.core.exceptions import NotFoundError
from incidentiq.core.security import redact_secrets
from incidentiq.parsing.log_parser import parse_incident_log
from incidentiq.schemas.incidents import (
    IncidentCreateRequest,
    IncidentParseRequest,
    IncidentRecord,
    ParsedIncident,
)


def compute_dedupe_key(payload: IncidentCreateRequest) -> str:
    """Compute a deterministic deduplication key for an incoming incident."""
    if payload.external_id:
        basis = f"{payload.source}:external:{payload.external_id}"
    elif payload.repo and payload.run_id:
        basis = f"{payload.source}:run:{payload.repo}:{payload.run_id}"
    else:
        canonical = json.dumps(
            {
                "source": payload.source,
                "service": payload.service,
                "repo": payload.repo,
                "commit_sha": payload.commit_sha,
                "error_message": payload.error_message,
                "raw_log": payload.raw_log,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        basis = f"{payload.source}:hash:{canonical}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


class IncidentStore(Protocol):
    """Persistence contract swapped for SQLAlchemy/PostgreSQL in Phase 7."""

    def create_or_get(self, record: IncidentRecord) -> tuple[IncidentRecord, bool]:
        """Store record if its dedupe_key is new; return (record, is_duplicate)."""
        ...

    def get(self, incident_id: UUID) -> IncidentRecord | None:
        """Fetch an incident by UUID."""
        ...

    def list_recent(self, *, limit: int = 20) -> list[IncidentRecord]:
        """Return most recent incidents up to limit."""
        ...

    def health_check(self) -> bool:
        """Return True when the store is operational."""
        ...


class InMemoryIncidentStore:
    """Thread-safe in-memory incident store used for Phase 1 development and tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_id: dict[UUID, IncidentRecord] = {}
        self._by_dedupe_key: dict[str, UUID] = {}

    def create_or_get(self, record: IncidentRecord) -> tuple[IncidentRecord, bool]:
        with self._lock:
            existing_id = self._by_dedupe_key.get(record.dedupe_key)
            if existing_id is not None:
                return self._by_id[existing_id], True
            self._by_id[record.incident_id] = record
            self._by_dedupe_key[record.dedupe_key] = record.incident_id
            return record, False

    def get(self, incident_id: UUID) -> IncidentRecord | None:
        with self._lock:
            return self._by_id.get(incident_id)

    def list_recent(self, *, limit: int = 20) -> list[IncidentRecord]:
        with self._lock:
            records = sorted(self._by_id.values(), key=lambda r: r.received_at, reverse=True)
            return records[:limit]

    def health_check(self) -> bool:
        return True


class IncidentService:
    """Coordinates incident validation, redaction, deduplication, and persistence."""

    def __init__(self, store: IncidentStore) -> None:
        self._store = store

    def parse_preview(self, payload: IncidentParseRequest) -> ParsedIncident:
        """Parse a raw log without persisting an incident."""
        return parse_incident_log(
            raw_log=payload.raw_log,
            service=payload.service,
            fallback_error_message=payload.error_message,
            repo=payload.repo,
            commit_sha=payload.commit_sha,
            run_id=payload.run_id,
        )

    def submit_incident(self, payload: IncidentCreateRequest) -> tuple[IncidentRecord, bool]:
        """Accept a validated incident, redact secrets, parse logs, and deduplicate."""
        dedupe_key = compute_dedupe_key(payload)
        sanitized_summary = redact_secrets(payload.summary) if payload.summary else None
        sanitized_error = redact_secrets(payload.error_message)
        sanitized_log = redact_secrets(payload.raw_log) if payload.raw_log else None
        parsed = parse_incident_log(
            raw_log=sanitized_log,
            service=payload.service,
            fallback_error_message=sanitized_error,
            repo=payload.repo,
            commit_sha=payload.commit_sha,
            run_id=payload.run_id,
        )

        candidate = IncidentRecord(
            incident_id=uuid4(),
            dedupe_key=dedupe_key,
            source=payload.source,
            status="received",
            service=payload.service,
            summary=sanitized_summary,
            error_message=sanitized_error,
            raw_log=sanitized_log,
            repo=payload.repo,
            commit_sha=payload.commit_sha,
            run_id=payload.run_id,
            external_id=payload.external_id,
            occurred_at=payload.occurred_at,
            received_at=datetime.now(tz=UTC),
            parsed=parsed,
        )
        return self._store.create_or_get(candidate)

    def get_incident(self, incident_id: UUID) -> IncidentRecord:
        """Retrieve a stored incident or raise NotFoundError."""
        record = self._store.get(incident_id)
        if record is None:
            raise NotFoundError(f"Incident '{incident_id}' was not found.")
        return record

    def list_incidents(self, *, limit: int = 20) -> list[IncidentRecord]:
        """List recent incidents."""
        return self._store.list_recent(limit=limit)

    def is_store_healthy(self) -> bool:
        """Check whether the backing incident store is ready."""
        return self._store.health_check()

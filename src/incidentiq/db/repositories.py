"""Repository classes isolating SQLAlchemy access from services and routes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from incidentiq.agents.state import (
    EvidenceItem,
    HypothesisItem,
    InvestigationReport,
    ToolCallRecord,
)
from incidentiq.core.security import redact_mapping
from incidentiq.db.models import (
    ApprovalORM,
    AuditLogORM,
    AutomationRuleORM,
    IncidentORM,
    IncomingEventORM,
    InvestigationORM,
)
from incidentiq.db.session import DatabaseManager
from incidentiq.schemas.automation import (
    AutomationRuleCreate,
    AutomationRuleRecord,
    AutomationRuleUpdate,
    EventProcessingStatus,
    IncomingEventRecord,
)
from incidentiq.schemas.incidents import IncidentRecord, ParsedIncident
from incidentiq.schemas.investigations import InvestigationResult


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _incident_from_orm(row: IncidentORM) -> IncidentRecord:
    parsed = ParsedIncident.model_validate_json(row.parsed_json)
    return IncidentRecord(
        incident_id=UUID(row.id),
        dedupe_key=row.dedupe_key,
        source=row.source,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        service=row.service,
        summary=row.summary,
        error_message=row.error_message,
        raw_log=row.raw_log,
        repo=row.repo,
        commit_sha=row.commit_sha,
        run_id=row.run_id,
        external_id=row.external_id,
        occurred_at=_ensure_utc(row.occurred_at),
        received_at=_ensure_utc(row.received_at) or datetime.now(tz=UTC),
        parsed=parsed,
    )


class SQLAlchemyIncidentStore:
    """Persistent IncidentStore backed by SQLAlchemy (PostgreSQL or SQLite)."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def create_or_get(self, record: IncidentRecord) -> tuple[IncidentRecord, bool]:
        with self._db.session() as session:
            existing = session.scalar(
                select(IncidentORM).where(IncidentORM.dedupe_key == record.dedupe_key)
            )
            if existing is not None:
                return _incident_from_orm(existing), True

            row = IncidentORM(
                id=str(record.incident_id),
                dedupe_key=record.dedupe_key,
                source=record.source,
                status=record.status,
                service=record.service,
                summary=record.summary,
                error_message=record.error_message,
                raw_log=record.raw_log,
                repo=record.repo,
                commit_sha=record.commit_sha,
                run_id=record.run_id,
                external_id=record.external_id,
                occurred_at=record.occurred_at,
                received_at=record.received_at,
                parsed_json=record.parsed.model_dump_json(),
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                duplicate = session.scalar(
                    select(IncidentORM).where(IncidentORM.dedupe_key == record.dedupe_key)
                )
                if duplicate is not None:
                    return _incident_from_orm(duplicate), True
                raise
            return _incident_from_orm(row), False

    def get(self, incident_id: UUID) -> IncidentRecord | None:
        with self._db.session() as session:
            row = session.get(IncidentORM, str(incident_id))
            return _incident_from_orm(row) if row is not None else None

    def list_recent(self, *, limit: int = 20) -> list[IncidentRecord]:
        with self._db.session() as session:
            rows = session.scalars(
                select(IncidentORM).order_by(IncidentORM.received_at.desc()).limit(limit)
            ).all()
            return [_incident_from_orm(r) for r in rows]

    def health_check(self) -> bool:
        return self._db.health_check()


def investigation_from_orm(row: InvestigationORM) -> InvestigationResult:
    """Convert an InvestigationORM row into a validated InvestigationResult DTO."""
    hypotheses = [HypothesisItem.model_validate(h) for h in json.loads(row.hypotheses_json)]
    evidence_log = [EvidenceItem.model_validate(e) for e in json.loads(row.evidence_log_json)]
    tool_history = [ToolCallRecord.model_validate(t) for t in json.loads(row.tool_history_json)]
    report = (
        InvestigationReport.model_validate_json(row.report_draft_json)
        if row.report_draft_json
        else None
    )
    final_report = (
        InvestigationReport.model_validate_json(row.final_report_json)
        if row.final_report_json
        else None
    )
    publish_receipt = json.loads(row.publish_receipt_json) if row.publish_receipt_json else None
    trace_events = [str(item) for item in json.loads(row.trace_events_json)]

    return InvestigationResult(
        investigation_id=UUID(row.id),
        incident_id=UUID(row.incident_id),
        status=row.status,  # type: ignore[arg-type]
        outcome=row.outcome,  # type: ignore[arg-type]
        confidence=row.confidence,  # type: ignore[arg-type]
        approval_status=row.approval_status,  # type: ignore[arg-type]
        reviewer_id=row.reviewer_id,
        reviewer_feedback=row.reviewer_feedback,
        rejection_count=row.rejection_count,
        version=row.version,
        iteration_count=row.iteration_count,
        tool_call_count=row.tool_call_count,
        duplicate_call_count=row.duplicate_call_count,
        token_count=row.token_count,
        estimated_cost_usd=row.estimated_cost_usd,
        budget_exhausted_reason=row.budget_exhausted_reason,
        hypotheses=hypotheses,
        evidence_log=evidence_log,
        tool_history=tool_history,
        report=report,
        final_report=final_report,
        publish_receipt=publish_receipt,
        trace_events=trace_events,
        created_at=_ensure_utc(row.created_at) or datetime.now(tz=UTC),
        updated_at=_ensure_utc(row.updated_at) or datetime.now(tz=UTC),
    )


class InvestigationRepository:
    """Data access layer for persisted investigations."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def save(self, result: InvestigationResult) -> InvestigationResult:
        with self._db.session() as session:
            existing = session.get(InvestigationORM, str(result.investigation_id))
            payload_fields = {
                "status": result.status,
                "outcome": result.outcome,
                "confidence": result.confidence,
                "approval_status": result.approval_status,
                "reviewer_id": result.reviewer_id,
                "reviewer_feedback": result.reviewer_feedback,
                "rejection_count": result.rejection_count,
                "version": result.version,
                "iteration_count": result.iteration_count,
                "tool_call_count": result.tool_call_count,
                "duplicate_call_count": result.duplicate_call_count,
                "token_count": result.token_count,
                "estimated_cost_usd": result.estimated_cost_usd,
                "budget_exhausted_reason": result.budget_exhausted_reason,
                "hypotheses_json": json.dumps(
                    [h.model_dump(mode="json") for h in result.hypotheses]
                ),
                "evidence_log_json": json.dumps(
                    [e.model_dump(mode="json") for e in result.evidence_log]
                ),
                "tool_history_json": json.dumps(
                    [t.model_dump(mode="json") for t in result.tool_history]
                ),
                "report_draft_json": result.report.model_dump_json() if result.report else None,
                "final_report_json": (
                    result.final_report.model_dump_json() if result.final_report else None
                ),
                "publish_receipt_json": (
                    json.dumps(result.publish_receipt) if result.publish_receipt else None
                ),
                "trace_events_json": json.dumps(result.trace_events),
                "updated_at": datetime.now(tz=UTC),
            }
            if existing is None:
                row = InvestigationORM(
                    id=str(result.investigation_id),
                    incident_id=str(result.incident_id),
                    created_at=result.created_at,
                    **payload_fields,
                )
                session.add(row)
                session.flush()
                return investigation_from_orm(row)

            for key, value in payload_fields.items():
                setattr(existing, key, value)
            session.flush()
            return investigation_from_orm(existing)

    def get(self, investigation_id: UUID) -> InvestigationResult | None:
        with self._db.session() as session:
            row = session.get(InvestigationORM, str(investigation_id))
            return investigation_from_orm(row) if row is not None else None

    def list_by_status(
        self,
        *,
        status: str | None = None,
        limit: int = 50,
    ) -> list[InvestigationResult]:
        with self._db.session() as session:
            stmt = (
                select(InvestigationORM).order_by(InvestigationORM.updated_at.desc()).limit(limit)
            )
            if status:
                stmt = (
                    select(InvestigationORM)
                    .where(InvestigationORM.status == status)
                    .order_by(InvestigationORM.updated_at.desc())
                    .limit(limit)
                )
            rows = session.scalars(stmt).all()
            return [investigation_from_orm(r) for r in rows]

    def delete(self, investigation_id: UUID) -> bool:
        """Delete an investigation along with its approvals and related audit log entries."""
        inv_id = str(investigation_id)
        with self._db.session() as session:
            existing = session.get(InvestigationORM, inv_id)
            if existing is None:
                return False
            session.execute(delete(AuditLogORM).where(AuditLogORM.investigation_id == inv_id))
            session.execute(delete(ApprovalORM).where(ApprovalORM.investigation_id == inv_id))
            session.delete(existing)
            return True


class ApprovalRepository:
    """Data access layer for immutable human review decisions and publish idempotency."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get_by_idempotency_key(self, key: str) -> ApprovalORM | None:
        with self._db.session() as session:
            return session.scalar(select(ApprovalORM).where(ApprovalORM.idempotency_key == key))

    def create(
        self,
        *,
        investigation_id: UUID,
        action: str,
        reviewer_id: str,
        feedback: str | None,
        edited_report_json: str | None,
        idempotency_key: str | None,
        publish_status: str,
        publish_receipt: dict[str, Any] | None,
    ) -> ApprovalORM:
        with self._db.session() as session:
            row = ApprovalORM(
                id=str(uuid4()),
                investigation_id=str(investigation_id),
                action=action,
                reviewer_id=reviewer_id,
                feedback=feedback,
                edited_report_json=edited_report_json,
                idempotency_key=idempotency_key,
                publish_status=publish_status,
                publish_receipt_json=json.dumps(publish_receipt) if publish_receipt else None,
            )
            session.add(row)
            session.flush()
            return row

    def list_for_investigation(self, investigation_id: UUID) -> list[ApprovalORM]:
        with self._db.session() as session:
            return list(
                session.scalars(
                    select(ApprovalORM)
                    .where(ApprovalORM.investigation_id == str(investigation_id))
                    .order_by(ApprovalORM.created_at.asc())
                ).all()
            )


class AuditRepository:
    """Append-only audit log repository."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def record(
        self,
        *,
        event_type: str,
        actor: str = "system",
        investigation_id: UUID | None = None,
        incident_id: UUID | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        safe_details = redact_mapping(details or {})
        with self._db.session() as session:
            session.add(
                AuditLogORM(
                    id=str(uuid4()),
                    investigation_id=str(investigation_id) if investigation_id else None,
                    incident_id=str(incident_id) if incident_id else None,
                    event_type=event_type,
                    actor=actor,
                    details_json=json.dumps(safe_details, default=str),
                )
            )

    def list_for_investigation(self, investigation_id: UUID) -> list[dict[str, Any]]:
        with self._db.session() as session:
            rows = session.scalars(
                select(AuditLogORM)
                .where(AuditLogORM.investigation_id == str(investigation_id))
                .order_by(AuditLogORM.created_at.asc())
            ).all()
            return [self._serialize(row) for row in rows]

    def list_recent(self, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._db.session() as session:
            rows = session.scalars(
                select(AuditLogORM).order_by(AuditLogORM.created_at.desc()).limit(limit)
            ).all()
            return [self._serialize(row) for row in rows]

    @staticmethod
    def _serialize(row: AuditLogORM) -> dict[str, Any]:
        return {
            "id": row.id,
            "event_type": row.event_type,
            "actor": row.actor,
            "details": json.loads(row.details_json),
            "investigation_id": row.investigation_id,
            "incident_id": row.incident_id,
            "created_at": (_ensure_utc(row.created_at) or datetime.now(tz=UTC)).isoformat(),
        }

    def ping(self) -> bool:
        with self._db.session() as session:
            session.execute(text("SELECT 1"))
            return True


def _rule_from_orm(row: AutomationRuleORM) -> AutomationRuleRecord:
    return AutomationRuleRecord(
        id=UUID(row.id),
        name=row.name,
        enabled=bool(row.enabled),
        event_source=row.event_source,  # type: ignore[arg-type]
        repo_or_service=row.repo_or_service,
        action=row.action,  # type: ignore[arg-type]
        last_status=row.last_status,
        last_investigation_id=UUID(row.last_investigation_id)
        if row.last_investigation_id
        else None,
        last_run_at=_ensure_utc(row.last_run_at),
        created_at=_ensure_utc(row.created_at) or datetime.now(tz=UTC),
        updated_at=_ensure_utc(row.updated_at) or datetime.now(tz=UTC),
    )


class AutomationRuleRepository:
    """Data access layer for configurable event automation rules."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def list_all(self) -> list[AutomationRuleRecord]:
        with self._db.session() as session:
            rows = session.scalars(
                select(AutomationRuleORM).order_by(AutomationRuleORM.created_at.desc())
            ).all()
            return [_rule_from_orm(r) for r in rows]

    def get(self, rule_id: UUID) -> AutomationRuleRecord | None:
        with self._db.session() as session:
            row = session.get(AutomationRuleORM, str(rule_id))
            return _rule_from_orm(row) if row is not None else None

    def create(self, payload: AutomationRuleCreate) -> AutomationRuleRecord:
        now = datetime.now(tz=UTC)
        with self._db.session() as session:
            row = AutomationRuleORM(
                id=str(uuid4()),
                name=payload.name.strip(),
                enabled=1 if payload.enabled else 0,
                event_source=payload.event_source,
                repo_or_service=(payload.repo_or_service or "").strip() or None,
                action=payload.action,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            return _rule_from_orm(row)

    def update(self, rule_id: UUID, payload: AutomationRuleUpdate) -> AutomationRuleRecord | None:
        with self._db.session() as session:
            row = session.get(AutomationRuleORM, str(rule_id))
            if row is None:
                return None
            if payload.name is not None:
                row.name = payload.name.strip()
            if payload.enabled is not None:
                row.enabled = 1 if payload.enabled else 0
            if payload.event_source is not None:
                row.event_source = payload.event_source
            if payload.repo_or_service is not None:
                row.repo_or_service = payload.repo_or_service.strip() or None
            row.updated_at = datetime.now(tz=UTC)
            session.flush()
            return _rule_from_orm(row)

    def delete(self, rule_id: UUID) -> bool:
        with self._db.session() as session:
            row = session.get(AutomationRuleORM, str(rule_id))
            if row is None:
                return False
            session.delete(row)
            return True

    def record_execution(
        self,
        rule_id: UUID,
        *,
        status: str,
        investigation_id: UUID | None = None,
    ) -> None:
        with self._db.session() as session:
            row = session.get(AutomationRuleORM, str(rule_id))
            if row is None:
                return
            row.last_status = status
            row.last_investigation_id = str(investigation_id) if investigation_id else None
            row.last_run_at = datetime.now(tz=UTC)
            row.updated_at = datetime.now(tz=UTC)

    def find_matching_rule(
        self,
        *,
        event_source: str,
        repo_or_service: str,
    ) -> AutomationRuleRecord | None:
        """Return the highest-priority enabled rule matching source and repo/service, if any."""
        target = repo_or_service.strip().lower()
        rules = self.list_all()
        exact_match: AutomationRuleRecord | None = None
        wildcard_match: AutomationRuleRecord | None = None
        for rule in rules:
            if not rule.enabled:
                continue
            if rule.event_source not in {event_source, "all"}:
                continue
            scope = (rule.repo_or_service or "").strip().lower()
            if scope:
                if scope == target or target.startswith(f"{scope}/") or scope in target:
                    exact_match = rule
                    break
            elif wildcard_match is None:
                wildcard_match = rule
        return exact_match or wildcard_match


def _event_from_orm(row: IncomingEventORM) -> IncomingEventRecord:
    return IncomingEventRecord(
        event_id=UUID(row.id),
        source=row.source,
        event_type=row.event_type,
        repo_or_service=row.repo_or_service,
        processing_status=row.processing_status,  # type: ignore[arg-type]
        failure_reason=row.failure_reason,
        incident_id=UUID(row.incident_id) if row.incident_id else None,
        investigation_id=UUID(row.investigation_id) if row.investigation_id else None,
        rule_id=UUID(row.rule_id) if row.rule_id else None,
        summary=json.loads(row.summary_json or "{}"),
        received_at=_ensure_utc(row.received_at) or datetime.now(tz=UTC),
    )


class EventRepository:
    """Data access layer for observed incoming webhook/alert events."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def create(
        self,
        *,
        source: str,
        event_type: str,
        repo_or_service: str,
        processing_status: EventProcessingStatus,
        failure_reason: str | None = None,
        incident_id: UUID | None = None,
        investigation_id: UUID | None = None,
        rule_id: UUID | None = None,
        summary: dict[str, Any] | None = None,
    ) -> IncomingEventRecord:
        safe_summary = redact_mapping(summary or {})
        with self._db.session() as session:
            row = IncomingEventORM(
                id=str(uuid4()),
                source=source,
                event_type=event_type,
                repo_or_service=repo_or_service,
                processing_status=processing_status,
                failure_reason=failure_reason,
                incident_id=str(incident_id) if incident_id else None,
                investigation_id=str(investigation_id) if investigation_id else None,
                rule_id=str(rule_id) if rule_id else None,
                summary_json=json.dumps(safe_summary, default=str),
                received_at=datetime.now(tz=UTC),
            )
            session.add(row)
            session.flush()
            return _event_from_orm(row)

    def update_status(
        self,
        event_id: UUID,
        *,
        processing_status: EventProcessingStatus,
        failure_reason: str | None = None,
        incident_id: UUID | None = None,
        investigation_id: UUID | None = None,
        rule_id: UUID | None = None,
    ) -> IncomingEventRecord | None:
        with self._db.session() as session:
            row = session.get(IncomingEventORM, str(event_id))
            if row is None:
                return None
            row.processing_status = processing_status
            if failure_reason is not None:
                row.failure_reason = failure_reason
            if incident_id is not None:
                row.incident_id = str(incident_id)
            if investigation_id is not None:
                row.investigation_id = str(investigation_id)
            if rule_id is not None:
                row.rule_id = str(rule_id)
            session.flush()
            return _event_from_orm(row)

    def get(self, event_id: UUID) -> IncomingEventRecord | None:
        with self._db.session() as session:
            row = session.get(IncomingEventORM, str(event_id))
            return _event_from_orm(row) if row is not None else None

    def list_recent(
        self,
        *,
        status: str | None = None,
        source: str | None = None,
        limit: int = 100,
    ) -> list[IncomingEventRecord]:
        with self._db.session() as session:
            stmt = select(IncomingEventORM)
            if status:
                stmt = stmt.where(IncomingEventORM.processing_status == status)
            if source:
                stmt = stmt.where(IncomingEventORM.source == source)
            stmt = stmt.order_by(IncomingEventORM.received_at.desc()).limit(limit)
            rows = session.scalars(stmt).all()
            return [_event_from_orm(r) for r in rows]

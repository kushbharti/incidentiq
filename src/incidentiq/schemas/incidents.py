"""Incident submission and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from incidentiq.core.security import validate_commit_sha, validate_repo_identifier

IncidentSource = Literal["github_actions", "monitoring", "github_issue", "manual"]
IncidentStatus = Literal["received", "queued"]
ErrorCategory = Literal[
    "python_exception",
    "dependency_error",
    "configuration_error",
    "syntax_error",
    "test_failure",
    "network_timeout",
    "ci_error",
    "unknown",
]
ParseStatus = Literal["parsed", "partial", "empty"]


class StackFrame(BaseModel):
    """Normalized stack frame extracted from a failure log."""

    model_config = ConfigDict(extra="forbid")

    file_path: str = Field(min_length=1, max_length=500)
    line_number: int = Field(ge=1)
    function_name: str | None = Field(default=None, max_length=200)
    code_line: str | None = Field(default=None, max_length=500)


class ParsedIncident(BaseModel):
    """Structured, normalized representation of an incident extracted from raw logs."""

    model_config = ConfigDict(extra="forbid")

    parser_version: str = "1.0"
    service: str = Field(min_length=1, max_length=120)
    repo: str | None = None
    commit_sha: str | None = None
    run_id: str | None = None
    error_category: ErrorCategory = "unknown"
    error_type: str | None = Field(default=None, max_length=120)
    error_message: str = Field(min_length=1, max_length=4000)
    primary_file: str | None = Field(default=None, max_length=500)
    primary_line: int | None = Field(default=None, ge=1)
    stack_frames: list[StackFrame] = Field(default_factory=list)
    missing_dependency: str | None = Field(default=None, max_length=200)
    missing_env_key: str | None = Field(default=None, max_length=200)
    first_timestamp: datetime | None = None
    last_timestamp: datetime | None = None
    ci_error_lines: list[str] = Field(default_factory=list)
    parse_status: ParseStatus = "empty"
    truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
    raw_log_line_count: int = Field(default=0, ge=0)
    raw_log_sha256: str | None = Field(default=None, max_length=64)


class IncidentParseRequest(BaseModel):
    """Stateless request payload for previewing log parsing without storing an incident."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    service: str = Field(default="unknown", min_length=1, max_length=120)
    error_message: str | None = Field(default=None, max_length=4000)
    raw_log: str = Field(max_length=100_000)
    repo: str | None = Field(default=None, max_length=200)
    commit_sha: str | None = Field(default=None, max_length=40)
    run_id: str | None = Field(default=None, max_length=100)

    @field_validator("repo")
    @classmethod
    def check_repo(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_repo_identifier(value)

    @field_validator("commit_sha")
    @classmethod
    def check_commit_sha(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_commit_sha(value)

    @field_validator("run_id")
    @classmethod
    def check_run_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.isdigit():
            raise ValueError("run_id must contain digits only.")
        return value


class IncidentCreateRequest(BaseModel):
    """Validated payload for creating/reporting a new software incident."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source: IncidentSource = "manual"
    service: str = Field(min_length=1, max_length=120)
    summary: str | None = Field(default=None, max_length=500)
    error_message: str = Field(min_length=1, max_length=4000)
    raw_log: str | None = Field(default=None, max_length=100_000)
    repo: str | None = Field(default=None, max_length=200)
    commit_sha: str | None = Field(default=None, max_length=40)
    run_id: str | None = Field(default=None, max_length=100)
    external_id: str | None = Field(default=None, max_length=160)
    occurred_at: datetime | None = None

    @field_validator("repo")
    @classmethod
    def check_repo(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_repo_identifier(value)

    @field_validator("commit_sha")
    @classmethod
    def check_commit_sha(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_commit_sha(value)

    @field_validator("run_id")
    @classmethod
    def check_run_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.isdigit():
            raise ValueError("run_id must contain digits only.")
        return value


class IncidentRecord(BaseModel):
    """Stored representation of a validated incident (Phase 1 in-memory record)."""

    model_config = ConfigDict(extra="forbid")

    incident_id: UUID
    dedupe_key: str
    source: IncidentSource
    status: IncidentStatus
    service: str
    summary: str | None = None
    error_message: str
    raw_log: str | None = None
    repo: str | None = None
    commit_sha: str | None = None
    run_id: str | None = None
    external_id: str | None = None
    occurred_at: datetime | None = None
    received_at: datetime
    parsed: ParsedIncident


class IncidentSubmitResponse(BaseModel):
    """Response returned when an incident is accepted or deduplicated."""

    model_config = ConfigDict(extra="forbid")

    incident_id: UUID
    status: IncidentStatus
    duplicate: bool
    source: IncidentSource
    service: str
    error_category: ErrorCategory
    parse_status: ParseStatus
    received_at: datetime


class IncidentListResponse(BaseModel):
    """Bounded list of recently received incidents."""

    model_config = ConfigDict(extra="forbid")

    items: list[IncidentRecord]
    count: int


class HealthResponse(BaseModel):
    """Liveness probe payload."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    service: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    """Readiness probe payload."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready"]
    checks: dict[str, str]

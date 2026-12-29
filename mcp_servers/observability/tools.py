"""Read-only observability tool implementations with strict filtering and secret masking.

Designed to run inside the standalone FastMCP server with zero imports from the agent layer.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

REDACTED = "[REDACTED]"
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "observability"

ALLOWED_SERVICES = frozenset({"checkout", "payments-db", "api"})
ALLOWED_CONFIG_KEYS = frozenset(
    {
        "PAYMENT_API_URL",
        "TIMEOUT_SECONDS",
        "REQUEST_TIMEOUT_SECONDS",
        "LOG_LEVEL",
        "DEBUG",
        "ENVIRONMENT",
        "SERVICE_VERSION",
    }
)
ALLOWED_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})

MAX_LOG_LIMIT = 50
MAX_LOG_MESSAGE_CHARS = 500
MAX_RESULT_BYTES = 24_000
MAX_PATTERN_CHARS = 120

_SERVICE_NAME_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
_CONFIG_KEY_RE = re.compile(r"^[A-Z0-9_]{1,80}$")
_SENSITIVE_KEY_PARTS = (
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "KEY",
    "CREDENTIAL",
    "DSN",
    "PRIVATE",
    "AUTH",
)
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-(?:proj-|or-v1-)?[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{12,}\b"),
    re.compile(
        r"(?i)\b((?:api[_-]?key|secret|token|password|passwd)\s*[:=]\s*[\"']?)([^\s\"',;}]+)"
    ),
)


def _redact(text: str) -> str:
    result = text
    for idx, pat in enumerate(_SECRET_PATTERNS):
        if idx == 3:
            result = pat.sub(rf"\1{REDACTED}", result)
        elif idx == 2:
            result = pat.sub(f"Bearer {REDACTED}", result)
        else:
            result = pat.sub(REDACTED, result)
    return result


def _validate_service(service: str) -> str:
    cleaned = service.strip().lower()
    if not _SERVICE_NAME_RE.match(cleaned) or ".." in cleaned:
        raise ValueError("Invalid service identifier.")
    if cleaned not in ALLOWED_SERVICES:
        raise ValueError(
            f"Service '{cleaned}' is not allowlisted. Allowed: {sorted(ALLOWED_SERVICES)}."
        )
    return cleaned


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _is_sensitive_key(key: str) -> bool:
    upper = key.upper()
    return any(part in upper for part in _SENSITIVE_KEY_PARTS)


def _safe_resolve_file(data_dir: Path, filename: str) -> Path:
    base = data_dir.resolve()
    target = (base / filename).resolve()
    if base not in target.parents:
        raise ValueError("Resolved path escapes the observability data directory.")
    return target


class LogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: str
    service: str
    level: str
    message: str
    request_id: str | None = None


class LogQueryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str
    matched_count: int = Field(ge=0)
    returned_count: int = Field(ge=0)
    truncated: bool = False
    entries: list[LogEntry] = Field(default_factory=list)


class ServiceHealthResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str
    status: Literal["healthy", "degraded", "down", "unknown"]
    error_rate_pct: float = Field(ge=0.0)
    p95_latency_ms: float = Field(ge=0.0)
    uptime_pct: float = Field(ge=0.0, le=100.0)
    checked_at: str
    notes: str = ""


class ConfigKeyComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    status: Literal["allowed", "denied_sensitive", "denied_not_allowlisted"]
    current_value: str | None = None
    previous_value: str | None = None
    changed: bool = False


class EnvConfigResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str
    comparisons: list[ConfigKeyComparison] = Field(default_factory=list)


def query_app_logs_impl(
    *,
    service: str,
    start_time: str | None = None,
    end_time: str | None = None,
    level: str | None = None,
    pattern: str | None = None,
    limit: int = 20,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> LogQueryResult:
    """Filter, bound, and redact application logs on the server side."""
    checked_service = _validate_service(service)
    bounded_limit = max(1, min(int(limit), MAX_LOG_LIMIT))

    start_dt = _parse_iso_dt(start_time)
    end_dt = _parse_iso_dt(end_time)
    if start_dt and end_dt and start_dt > end_dt:
        raise ValueError("start_time must be earlier than or equal to end_time.")

    normalized_level: str | None = None
    if level is not None and level.strip():
        candidate = level.strip().upper()
        if candidate not in ALLOWED_LOG_LEVELS:
            raise ValueError(f"Unsupported log level '{candidate}'.")
        normalized_level = candidate

    compiled_pattern: re.Pattern[str] | None = None
    if pattern is not None and pattern.strip():
        raw_pat = pattern.strip()
        if len(raw_pat) > MAX_PATTERN_CHARS:
            raise ValueError(f"pattern exceeds max length of {MAX_PATTERN_CHARS} characters.")
        # Plain escaped substring search avoids ReDoS from untrusted regex input.
        compiled_pattern = re.compile(re.escape(raw_pat), re.IGNORECASE)

    log_file = _safe_resolve_file(data_dir, "app_logs.jsonl")
    if not log_file.exists():
        return LogQueryResult(
            service=checked_service,
            matched_count=0,
            returned_count=0,
            truncated=False,
            entries=[],
        )

    matched: list[LogEntry] = []
    with log_file.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                raw = json.loads(stripped)
            except ValueError:
                continue
            if not isinstance(raw, dict):
                continue
            if str(raw.get("service", "")).lower() != checked_service:
                continue

            entry_level = str(raw.get("level", "")).upper()
            if normalized_level and entry_level != normalized_level:
                continue

            entry_ts_raw = str(raw.get("timestamp", ""))
            entry_dt = _parse_iso_dt(entry_ts_raw) if entry_ts_raw else None
            if start_dt and (entry_dt is None or entry_dt < start_dt):
                continue
            if end_dt and (entry_dt is None or entry_dt > end_dt):
                continue

            redacted_msg = _redact(str(raw.get("message", "")))[:MAX_LOG_MESSAGE_CHARS]
            if compiled_pattern and not compiled_pattern.search(redacted_msg):
                continue

            matched.append(
                LogEntry(
                    timestamp=entry_ts_raw,
                    service=checked_service,
                    level=entry_level,
                    message=redacted_msg,
                    request_id=str(raw["request_id"]) if raw.get("request_id") else None,
                )
            )

    returned: list[LogEntry] = []
    total_bytes = 0
    truncated = len(matched) > bounded_limit
    for entry in matched[:bounded_limit]:
        size = len(entry.model_dump_json().encode("utf-8"))
        if total_bytes + size > MAX_RESULT_BYTES:
            truncated = True
            break
        returned.append(entry)
        total_bytes += size

    return LogQueryResult(
        service=checked_service,
        matched_count=len(matched),
        returned_count=len(returned),
        truncated=truncated,
        entries=returned,
    )


def get_service_health_impl(
    *,
    service: str,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> ServiceHealthResult:
    """Return read-only health metrics for an allowlisted service."""
    checked_service = _validate_service(service)
    health_file = _safe_resolve_file(data_dir, "service_health.json")
    if not health_file.exists():
        return ServiceHealthResult(
            service=checked_service,
            status="unknown",
            error_rate_pct=0.0,
            p95_latency_ms=0.0,
            uptime_pct=0.0,
            checked_at=datetime.now(tz=UTC).isoformat(),
            notes="Health snapshot file not found.",
        )

    data = json.loads(health_file.read_text(encoding="utf-8"))
    record: dict[str, Any] = data.get(checked_service, {}) if isinstance(data, dict) else {}
    if not record:
        return ServiceHealthResult(
            service=checked_service,
            status="unknown",
            error_rate_pct=0.0,
            p95_latency_ms=0.0,
            uptime_pct=0.0,
            checked_at=datetime.now(tz=UTC).isoformat(),
            notes="No health data recorded for this service.",
        )

    status_raw = str(record.get("status", "unknown")).lower()
    valid_status: Literal["healthy", "degraded", "down", "unknown"]
    if status_raw in {"healthy", "degraded", "down", "unknown"}:
        valid_status = status_raw  # type: ignore[assignment]
    else:
        valid_status = "unknown"

    return ServiceHealthResult(
        service=checked_service,
        status=valid_status,
        error_rate_pct=max(0.0, float(record.get("error_rate_pct", 0.0))),
        p95_latency_ms=max(0.0, float(record.get("p95_latency_ms", 0.0))),
        uptime_pct=max(0.0, min(100.0, float(record.get("uptime_pct", 0.0)))),
        checked_at=str(record.get("checked_at", datetime.now(tz=UTC).isoformat())),
        notes=_redact(str(record.get("notes", "")))[:300],
    )


def check_env_config_impl(
    *,
    service: str,
    keys: list[str],
    data_dir: Path = DEFAULT_DATA_DIR,
) -> EnvConfigResult:
    """Compare current vs previous values strictly for allowlisted non-secret config keys."""
    checked_service = _validate_service(service)
    if not keys:
        raise ValueError("At least one configuration key must be requested.")
    if len(keys) > 20:
        raise ValueError("At most 20 configuration keys may be inspected per call.")

    config_file = _safe_resolve_file(data_dir, "env_config.json")
    all_data = json.loads(config_file.read_text(encoding="utf-8")) if config_file.exists() else {}
    svc_data = all_data.get(checked_service, {}) if isinstance(all_data, dict) else {}
    current_map: dict[str, Any] = svc_data.get("current", {}) if isinstance(svc_data, dict) else {}
    previous_map: dict[str, Any] = (
        svc_data.get("previous", {}) if isinstance(svc_data, dict) else {}
    )

    comparisons: list[ConfigKeyComparison] = []
    for raw_key in keys:
        key = raw_key.strip().upper()
        if not _CONFIG_KEY_RE.match(key):
            comparisons.append(
                ConfigKeyComparison(
                    key=key[:80] or "INVALID",
                    status="denied_not_allowlisted",
                    current_value=None,
                    previous_value=None,
                    changed=False,
                )
            )
            continue

        if _is_sensitive_key(key):
            comparisons.append(
                ConfigKeyComparison(
                    key=key,
                    status="denied_sensitive",
                    current_value=REDACTED,
                    previous_value=REDACTED,
                    changed=current_map.get(key) != previous_map.get(key),
                )
            )
            continue

        if key not in ALLOWED_CONFIG_KEYS:
            comparisons.append(
                ConfigKeyComparison(
                    key=key,
                    status="denied_not_allowlisted",
                    current_value=None,
                    previous_value=None,
                    changed=False,
                )
            )
            continue

        cur_raw = current_map.get(key)
        prev_raw = previous_map.get(key)
        cur_val = _redact(str(cur_raw))[:200] if cur_raw is not None else None
        prev_val = _redact(str(prev_raw))[:200] if prev_raw is not None else None
        comparisons.append(
            ConfigKeyComparison(
                key=key,
                status="allowed",
                current_value=cur_val,
                previous_value=prev_val,
                changed=cur_val != prev_val,
            )
        )

    return EnvConfigResult(service=checked_service, comparisons=comparisons)

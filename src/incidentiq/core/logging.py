"""Structured JSON logging with request correlation and secret redaction."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from incidentiq.core.security import redact_mapping, redact_secrets

_request_id_var: ContextVar[str | None] = ContextVar("incidentiq_request_id", default=None)

_STANDARD_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def set_request_id(request_id: str | None) -> None:
    """Bind the current request correlation ID to logging context."""
    _request_id_var.set(request_id)


def get_request_id() -> str | None:
    """Return the current request correlation ID if set."""
    return _request_id_var.get()


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line JSON with redacted messages and metadata."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(record.getMessage()),
            "request_id": get_request_id(),
        }

        extra = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_RECORD_ATTRS and not key.startswith("_")
        }
        if extra:
            payload["context"] = redact_mapping(extra)

        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))

        return json.dumps(payload, default=str, ensure_ascii=False)


class RedactingTextFormatter(logging.Formatter):
    """Human-readable formatter that still masks secrets and includes request IDs."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        req_id = get_request_id() or "-"
        message = redact_secrets(record.getMessage())
        line = f"{timestamp} {record.levelname:<8} [{req_id}] {record.name}: {message}"
        if record.exc_info:
            line = f"{line}\n{redact_secrets(self.formatException(record.exc_info))}"
        return line


def configure_logging(*, level: str = "INFO", json_output: bool = True) -> None:
    """Configure root logging cleanly without duplicating stream handlers."""
    root = logging.getLogger()
    root.setLevel(level.upper())

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter() if json_output else RedactingTextFormatter())

    # Replace existing handlers to keep configuration idempotent across reloads/tests.
    root.handlers.clear()
    root.addHandler(handler)

    for noisy_logger in ("uvicorn.access",):
        logging.getLogger(noisy_logger).setLevel(level.upper())

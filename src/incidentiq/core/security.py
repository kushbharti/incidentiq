"""Security utilities: secret redaction, input validation, and webhook HMAC verification."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections.abc import Mapping
from typing import Any

from incidentiq.core.exceptions import AuthenticationError

REDACTED_VALUE = "[REDACTED]"

_REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{7,40}$")

_SENSITIVE_KEY_FRAGMENTS = (
    "secret",
    "token",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "authorization",
    "signature",
    "credential",
    "private_key",
    "cookie",
    "dsn",
)

_SECRET_TEXT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{12,}\b"),
    re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^:/\s]+:)[^@\s]+(@)"),
    re.compile(
        r"(?i)\b((?:api[_-]?key|secret|token|password|passwd|webhook[_-]?secret)"
        r"\s*[:=]\s*[\"']?)([^\s\"',;}]+)"
    ),
)


_SAFE_METRIC_KEYS = frozenset({"token_count", "tokens_used", "max_tokens", "token_budget"})


def is_sensitive_key(key: str) -> bool:
    """Return True if a mapping/header key likely contains a secret."""
    normalized = key.lower().replace("-", "_")
    if normalized in _SAFE_METRIC_KEYS:
        return False
    return any(fragment in normalized for fragment in _SENSITIVE_KEY_FRAGMENTS)


def redact_secrets(text: str) -> str:
    """Mask common credential formats in free-form text."""
    redacted = text
    for index, pattern in enumerate(_SECRET_TEXT_PATTERNS):
        if index == 5:
            redacted = pattern.sub(rf"\1{REDACTED_VALUE}\2", redacted)
        elif index == 6:
            redacted = pattern.sub(rf"\1{REDACTED_VALUE}", redacted)
        elif index == 3:
            redacted = pattern.sub(REDACTED_VALUE, redacted)
        elif "Bearer" in pattern.pattern:
            redacted = pattern.sub(f"Bearer {REDACTED_VALUE}", redacted)
        else:
            redacted = pattern.sub(REDACTED_VALUE, redacted)
    return redacted


def redact_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively mask sensitive keys and secret-like string values in a mapping."""
    result: dict[str, Any] = {}
    for key, item in value.items():
        if is_sensitive_key(key):
            result[key] = REDACTED_VALUE
        else:
            result[key] = _redact_any(item)
    return result


def _redact_any(value: Any) -> Any:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, Mapping):
        return redact_mapping(value)
    if isinstance(value, list):
        return [_redact_any(entry) for entry in value]
    if isinstance(value, tuple):
        return [_redact_any(entry) for entry in value]
    return value


def validate_repo_identifier(repo: str) -> str:
    """Validate GitHub `owner/repo` format and reject traversal segments."""
    cleaned = repo.strip()
    if not _REPO_PATTERN.match(cleaned) or ".." in cleaned:
        raise ValueError("Repository must match 'owner/repo' format without traversal segments.")
    return cleaned


def validate_commit_sha(sha: str) -> str:
    """Validate a short or full hexadecimal Git commit SHA."""
    cleaned = sha.strip().lower()
    if not _SHA_PATTERN.match(cleaned):
        raise ValueError("Commit SHA must be 7 to 40 hexadecimal characters.")
    return cleaned


def compute_webhook_signature(secret: str, timestamp: int, raw_body: bytes) -> str:
    """Compute HMAC-SHA256 webhook signature over `<timestamp>.<raw_body>`."""
    signed_payload = f"{timestamp}.".encode() + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    *,
    secret: str,
    raw_body: bytes,
    signature_header: str | None,
    timestamp_header: str | None,
    max_age_seconds: int = 300,
    now: int | None = None,
) -> None:
    """Verify HMAC-SHA256 signature and timestamp freshness for incoming webhooks."""
    if not signature_header or not timestamp_header:
        raise AuthenticationError("Missing webhook signature or timestamp header.")

    try:
        timestamp = int(timestamp_header.strip())
    except ValueError as exc:
        raise AuthenticationError("Invalid webhook timestamp header.") from exc

    current_ts = int(time.time()) if now is None else now
    if abs(current_ts - timestamp) > max_age_seconds:
        raise AuthenticationError("Webhook timestamp is outside the allowed replay window.")

    provided = signature_header.strip()
    if not provided.startswith("sha256="):
        raise AuthenticationError("Webhook signature must use the 'sha256=' prefix.")

    expected = compute_webhook_signature(secret=secret, timestamp=timestamp, raw_body=raw_body)
    if not hmac.compare_digest(expected, provided):
        raise AuthenticationError("Invalid webhook signature.")


def verify_github_webhook_signature(
    *,
    secret: str,
    raw_body: bytes,
    hub_signature_256: str | None,
) -> None:
    """Verify native GitHub webhook `X-Hub-Signature-256` HMAC-SHA256 header."""
    if not hub_signature_256:
        raise AuthenticationError("Missing X-Hub-Signature-256 header.")
    provided = hub_signature_256.strip()
    if not provided.startswith("sha256="):
        raise AuthenticationError("X-Hub-Signature-256 must use the 'sha256=' prefix.")
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    expected = f"sha256={digest}"
    if not hmac.compare_digest(expected, provided):
        raise AuthenticationError("Invalid GitHub webhook signature.")

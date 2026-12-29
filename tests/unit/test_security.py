"""Unit tests for secret redaction, identifier validation, and HMAC verification."""

from __future__ import annotations

import logging

import pytest

from incidentiq.core.exceptions import AuthenticationError
from incidentiq.core.logging import JsonLogFormatter
from incidentiq.core.security import (
    REDACTED_VALUE,
    compute_webhook_signature,
    redact_mapping,
    redact_secrets,
    validate_commit_sha,
    validate_repo_identifier,
    verify_webhook_signature,
)


def test_redact_secrets_masks_tokens_and_credentials() -> None:
    sample = (
        "ghp_1234567890abcdefghijklmnop "
        "sk-proj-abcdef1234567890xyz "
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload "
        "postgres://admin:superpass@db.internal:5432/app "
        "api_key=my_secret_value_123"
    )
    redacted = redact_secrets(sample)
    assert "ghp_1234567890" not in redacted
    assert "sk-proj-abcdef1234567890xyz" not in redacted
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    assert "superpass" not in redacted
    assert "my_secret_value_123" not in redacted
    assert REDACTED_VALUE in redacted


def test_redact_mapping_masks_sensitive_keys_recursively() -> None:
    result = redact_mapping(
        {
            "service": "checkout",
            "token_count": 4526,
            "webhook_secret": "top-secret",
            "headers": {"Authorization": "Bearer abcdefghijklmnop", "Accept": "application/json"},
        }
    )
    assert result["service"] == "checkout"
    assert result["token_count"] == 4526
    assert result["webhook_secret"] == REDACTED_VALUE
    assert result["headers"]["Authorization"] == REDACTED_VALUE
    assert result["headers"]["Accept"] == "application/json"


def test_json_log_formatter_redacts_secrets_in_message_and_extra() -> None:
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="incidentiq.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Received token ghp_1234567890abcdefghijklmnop",
        args=(),
        exc_info=None,
    )
    record.api_key = "should-not-leak"
    formatted = formatter.format(record)
    assert "ghp_1234567890" not in formatted
    assert "should-not-leak" not in formatted
    assert REDACTED_VALUE in formatted


@pytest.mark.parametrize("valid_repo", ["acme/shop", "org-1/my_service.api"])
def test_validate_repo_identifier_accepts_valid(valid_repo: str) -> None:
    assert validate_repo_identifier(valid_repo) == valid_repo


@pytest.mark.parametrize(
    "bad_repo",
    ["", "acme", "acme/shop/extra", "../etc/passwd", "acme/..secret", "acme/shop;rm"],
)
def test_validate_repo_identifier_rejects_invalid(bad_repo: str) -> None:
    with pytest.raises(ValueError):
        validate_repo_identifier(bad_repo)


def test_validate_commit_sha() -> None:
    assert validate_commit_sha("ABC1234") == "abc1234"
    with pytest.raises(ValueError):
        validate_commit_sha("xyz")
    with pytest.raises(ValueError):
        validate_commit_sha("12345")


def test_webhook_hmac_verification_success_and_failures() -> None:
    secret = "test-webhook-secret-123456"
    body = b'{"service":"checkout"}'
    now = 1_700_000_000
    sig = compute_webhook_signature(secret=secret, timestamp=now, raw_body=body)

    verify_webhook_signature(
        secret=secret,
        raw_body=body,
        signature_header=sig,
        timestamp_header=str(now),
        max_age_seconds=300,
        now=now + 60,
    )

    with pytest.raises(AuthenticationError, match="Missing"):
        verify_webhook_signature(
            secret=secret,
            raw_body=body,
            signature_header=None,
            timestamp_header=str(now),
            now=now,
        )

    with pytest.raises(AuthenticationError, match="replay window"):
        verify_webhook_signature(
            secret=secret,
            raw_body=body,
            signature_header=sig,
            timestamp_header=str(now),
            max_age_seconds=300,
            now=now + 301,
        )

    with pytest.raises(AuthenticationError, match="prefix"):
        verify_webhook_signature(
            secret=secret,
            raw_body=body,
            signature_header=sig.removeprefix("sha256="),
            timestamp_header=str(now),
            now=now,
        )

    with pytest.raises(AuthenticationError, match="Invalid webhook signature"):
        verify_webhook_signature(
            secret=secret,
            raw_body=b'{"service":"tampered"}',
            signature_header=sig,
            timestamp_header=str(now),
            now=now,
        )

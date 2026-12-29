"""Unit tests for the standalone read-only Observability MCP tool implementations."""

from __future__ import annotations

import pytest

from mcp_servers.observability.tools import (
    REDACTED,
    check_env_config_impl,
    get_service_health_impl,
    query_app_logs_impl,
)


def test_query_app_logs_filters_and_redacts_secrets() -> None:
    result = query_app_logs_impl(
        service="checkout",
        start_time="2026-12-05T14:04:00Z",
        end_time="2026-12-05T14:06:00Z",
        level="ERROR",
        pattern="ConnectionTimeout",
        limit=10,
    )
    assert result.service == "checkout"
    assert result.matched_count == 2
    assert result.returned_count == 2
    assert result.truncated is False
    # Secret embedded in the log line must be masked.
    combined = " ".join(entry.message for entry in result.entries)
    assert "sk-proj-secret1234567890" not in combined
    assert REDACTED in combined


def test_query_app_logs_validates_inputs_and_service_allowlist() -> None:
    with pytest.raises(ValueError, match="not allowlisted"):
        query_app_logs_impl(service="unknown-svc")

    with pytest.raises(ValueError, match="Invalid service"):
        query_app_logs_impl(service="../etc")

    with pytest.raises(ValueError, match="Unsupported log level"):
        query_app_logs_impl(service="checkout", level="TRACE")

    with pytest.raises(ValueError, match="start_time"):
        query_app_logs_impl(
            service="checkout",
            start_time="2026-12-05T15:00:00Z",
            end_time="2026-12-05T14:00:00Z",
        )


def test_query_app_logs_caps_limit() -> None:
    result = query_app_logs_impl(service="checkout", limit=1)
    assert result.returned_count == 1
    assert result.truncated is True
    assert result.matched_count > 1


def test_get_service_health_returns_expected_status() -> None:
    db_health = get_service_health_impl(service="payments-db")
    assert db_health.status == "healthy"
    assert db_health.error_rate_pct == 0.0

    checkout_health = get_service_health_impl(service="checkout")
    assert checkout_health.status == "degraded"
    assert checkout_health.error_rate_pct > 0

    with pytest.raises(ValueError, match="not allowlisted"):
        get_service_health_impl(service="prod-secrets")


def test_check_env_config_enforces_allowlist_and_masks_sensitive_keys() -> None:
    res = check_env_config_impl(
        service="checkout",
        keys=["PAYMENT_API_URL", "PAYMENT_API_KEY", "DATABASE_PASSWORD", "ARBITRARY_FLAG"],
    )
    by_key = {item.key: item for item in res.comparisons}

    url_item = by_key["PAYMENT_API_URL"]
    assert url_item.status == "allowed"
    assert url_item.previous_value == "https://payments.example.com/charge"
    assert url_item.current_value == "https://bad.invalid/charge"
    assert url_item.changed is True

    key_item = by_key["PAYMENT_API_KEY"]
    assert key_item.status == "denied_sensitive"
    assert key_item.current_value == REDACTED
    assert key_item.previous_value == REDACTED
    assert "sk-proj-" not in key_item.model_dump_json()

    pwd_item = by_key["DATABASE_PASSWORD"]
    assert pwd_item.status == "denied_sensitive"
    assert "must-never-be-exposed" not in pwd_item.model_dump_json()

    extra_item = by_key["ARBITRARY_FLAG"]
    assert extra_item.status == "denied_not_allowlisted"
    assert extra_item.current_value is None

    with pytest.raises(ValueError, match="At least one"):
        check_env_config_impl(service="checkout", keys=[])

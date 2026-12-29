"""Unit tests for configuration loading and validation."""

from __future__ import annotations

import pytest

from incidentiq.core.config import load_settings
from incidentiq.core.exceptions import ConfigurationError


def test_load_default_development_settings() -> None:
    settings = load_settings({})
    assert settings.app_name == "IncidentIQ"
    assert settings.app_env == "development"
    assert settings.port == 8000
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.require_webhook_signature is False


def test_production_requires_webhook_secret_and_signature() -> None:
    with pytest.raises(ConfigurationError, match="REQUIRE_WEBHOOK_SIGNATURE"):
        load_settings({"APP_ENV": "production", "REQUIRE_WEBHOOK_SIGNATURE": "false"})

    with pytest.raises(ConfigurationError, match="WEBHOOK_SECRET is required"):
        load_settings(
            {
                "APP_ENV": "production",
                "REQUIRE_WEBHOOK_SIGNATURE": "true",
                "WEBHOOK_SECRET": "",
            }
        )


def test_production_rejects_debug_and_placeholder_secret() -> None:
    with pytest.raises(ConfigurationError, match="DEBUG"):
        load_settings(
            {
                "APP_ENV": "staging",
                "DEBUG": "true",
                "REQUIRE_WEBHOOK_SIGNATURE": "true",
                "WEBHOOK_SECRET": "a-real-random-secret-key-99999",
            }
        )

    with pytest.raises(ConfigurationError, match="placeholder"):
        load_settings(
            {
                "APP_ENV": "production",
                "REQUIRE_WEBHOOK_SIGNATURE": "true",
                "WEBHOOK_SECRET": "change-me-in-env-min-16-chars",
                "REQUIRE_APPROVAL_AUTH": "true",
                "APPROVAL_API_KEY": "real-approval-key-999999",
            }
        )

    with pytest.raises(ConfigurationError, match="REQUIRE_APPROVAL_AUTH"):
        load_settings(
            {
                "APP_ENV": "production",
                "REQUIRE_WEBHOOK_SIGNATURE": "true",
                "WEBHOOK_SECRET": "real-webhook-secret-999999",
                "REQUIRE_APPROVAL_AUTH": "false",
            }
        )


def test_invalid_port_and_boolean_raise_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="Invalid integer"):
        load_settings({"PORT": "not-a-number"})

    with pytest.raises(ConfigurationError, match="port"):
        load_settings({"PORT": "70000"})

    with pytest.raises(ConfigurationError, match="Invalid boolean"):
        load_settings({"LOG_JSON": "maybe"})


def test_prefix_must_start_with_slash_and_strips_trailing_slash() -> None:
    settings = load_settings({"API_V1_PREFIX": "/api/v2/"})
    assert settings.api_v1_prefix == "/api/v2"

    with pytest.raises(ConfigurationError, match="API_V1_PREFIX"):
        load_settings({"API_V1_PREFIX": "api/v1"})


def test_secret_value_not_exposed_in_repr() -> None:
    raw_secret = "ultra-secret-value-abcdef123456"
    settings = load_settings(
        {
            "REQUIRE_WEBHOOK_SIGNATURE": "true",
            "WEBHOOK_SECRET": raw_secret,
        }
    )
    assert raw_secret not in repr(settings)


def test_sqlite_database_url_rejected() -> None:
    with pytest.raises(ConfigurationError, match="PostgreSQL URL"):
        load_settings({"DATABASE_URL": "sqlite:///./incidentiq.db"})

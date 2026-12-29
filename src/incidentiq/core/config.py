"""Centralized environment configuration using python-decouple and Pydantic validation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import Any, Literal

from decouple import config as decouple_config
from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator, model_validator

from incidentiq.core.exceptions import ConfigurationError

_PLACEHOLDER_SECRETS = frozenset({"change-me-in-env-min-16-chars", "changeme", "secret"})
AppEnv = Literal["development", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _parse_csv(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _parse_bool(raw: Any, *, key: str) -> bool:
    if isinstance(raw, bool):
        return raw
    value = str(raw).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"Invalid boolean value for '{key}'.")


def _parse_int(raw: Any, *, key: str) -> int:
    try:
        return int(str(raw).strip())
    except ValueError as exc:
        raise ConfigurationError(f"Invalid integer value for '{key}'.") from exc


def _parse_float(raw: Any, *, key: str) -> float:
    try:
        return float(str(raw).strip())
    except ValueError as exc:
        raise ConfigurationError(f"Invalid float value for '{key}'.") from exc


class Settings(BaseModel):
    """Validated application configuration loaded from environment variables / `.env`."""

    app_name: str = Field(default="IncidentIQ", min_length=1)
    app_env: AppEnv = "development"
    app_version: str = Field(default="0.1.0", min_length=1)
    api_v1_prefix: str = "/api/v1"
    log_level: LogLevel = "INFO"
    log_json: bool = True
    debug: bool = False

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)

    webhook_secret: SecretStr | None = None
    require_webhook_signature: bool = False
    webhook_max_age_seconds: int = Field(default=300, ge=10, le=3600)
    max_incident_payload_bytes: int = Field(default=262_144, ge=1024, le=5_242_880)

    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8501",
            "http://127.0.0.1:8501",
        ]
    )

    github_api_base_url: str = "https://api.github.com"
    github_read_token: SecretStr | None = None
    github_timeout_seconds: float = Field(default=10.0, ge=1.0, le=60.0)
    github_max_response_bytes: int = Field(default=262_144, ge=1024, le=2_097_152)
    github_max_commits: int = Field(default=20, ge=1, le=100)
    github_max_diff_chars: int = Field(default=20_000, ge=1000, le=100_000)
    github_allowed_repos: list[str] = Field(default_factory=list)

    # OpenRouter unified LLM configuration (access any model/provider via one API)
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = Field(default="google/gemini-3.8-flash", min_length=1)
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_site_url: str = "https://github.com/incidentiq/incidentiq"
    openrouter_app_name: str = "IncidentIQ"
    llm_timeout_seconds: float = Field(default=30.0, ge=1.0, le=120.0)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_max_tokens: int = Field(default=2048, ge=128, le=16_384)
    llm_temperature: float = Field(default=0.0, ge=0.0, le=1.0)

    # Investigation safety budgets
    agent_max_iterations: int = Field(default=6, ge=1, le=20)
    agent_max_tool_calls: int = Field(default=10, ge=1, le=50)
    agent_max_repeated_tool_calls: int = Field(default=1, ge=0, le=5)
    agent_max_token_budget: int = Field(default=50_000, ge=1000, le=500_000)
    agent_max_cost_usd: float = Field(default=0.50, ge=0.01, le=20.0)
    agent_max_duration_seconds: int = Field(default=120, ge=5, le=900)

    # Observability FastMCP integration (Phase 5)
    mcp_observability_enabled: bool = False
    mcp_observability_url: str = "http://127.0.0.1:8001/mcp"
    mcp_timeout_seconds: float = Field(default=10.0, ge=1.0, le=60.0)
    mcp_max_response_chars: int = Field(default=24_000, ge=1000, le=100_000)

    # Agentic RAG configuration (pgvector inside PostgreSQL + BM25)
    rag_enabled: bool = True
    rag_docs_dir: str = "data/knowledge_base"
    rag_top_k: int = Field(default=4, ge=1, le=10)
    rag_max_rewrites: int = Field(default=2, ge=0, le=5)
    rag_use_llm_grader: bool = True
    rag_auto_ingest_on_startup: bool = True
    rag_max_upload_bytes: int = Field(default=524_288, ge=1024, le=5_242_880)

    # Automation
    auto_investigate_on_webhook: bool = False

    # PostgreSQL persistence & durable checkpoints (single database; host port 5433 in Docker)
    database_url: str = "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq"
    auto_create_tables: bool = True

    # Human approval & publication safeguards (Phase 7A)
    approval_api_key: SecretStr | None = None
    require_approval_auth: bool = False
    max_human_rejections: int = Field(default=2, ge=0, le=10)
    enable_live_publish: bool = False

    @field_validator("api_v1_prefix")
    @classmethod
    def validate_prefix(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith("/"):
            raise ValueError("API_V1_PREFIX must start with '/'.")
        return cleaned

    @field_validator(
        "webhook_secret",
        "github_read_token",
        "openrouter_api_key",
        "approval_api_key",
        mode="before",
    )
    @classmethod
    def empty_secret_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("openrouter_base_url")
    @classmethod
    def validate_openrouter_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith(("https://", "http://")):
            raise ValueError("OPENROUTER_BASE_URL must start with 'https://' or 'http://'.")
        return cleaned

    @field_validator("database_url")
    @classmethod
    def validate_postgres_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError(
                "DATABASE_URL must be a PostgreSQL URL "
                "(starting with 'postgresql+psycopg://' or 'postgresql://')."
            )
        return cleaned

    @property
    def psycopg_dsn(self) -> str:
        """Return a libpq/psycopg DSN suitable for LangGraph AsyncPostgresSaver."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    @field_validator("mcp_observability_url")
    @classmethod
    def validate_mcp_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith(("https://", "http://")):
            raise ValueError("MCP_OBSERVABILITY_URL must start with 'https://' or 'http://'.")
        return cleaned

    @field_validator("github_api_base_url")
    @classmethod
    def validate_github_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith(("https://", "http://")):
            raise ValueError("GITHUB_API_BASE_URL must start with 'https://' or 'http://'.")
        return cleaned

    @model_validator(mode="after")
    def validate_security_rules(self) -> Settings:
        is_deployed = self.app_env in {"staging", "production"}
        secret_value = self.webhook_secret.get_secret_value() if self.webhook_secret else ""

        if is_deployed:
            if self.debug:
                raise ValueError("DEBUG must be false in staging/production.")
            if not self.require_webhook_signature:
                raise ValueError("REQUIRE_WEBHOOK_SIGNATURE must be true in staging/production.")
            if not secret_value:
                raise ValueError("WEBHOOK_SECRET is required in staging/production.")
            if not self.github_api_base_url.startswith("https://"):
                raise ValueError("GITHUB_API_BASE_URL must use HTTPS in staging/production.")
            if not self.openrouter_base_url.startswith("https://"):
                raise ValueError("OPENROUTER_BASE_URL must use HTTPS in staging/production.")
            if not self.require_approval_auth:
                raise ValueError("REQUIRE_APPROVAL_AUTH must be true in staging/production.")
            approval_key = self.approval_api_key.get_secret_value() if self.approval_api_key else ""
            if len(approval_key) < 16:
                raise ValueError(
                    "APPROVAL_API_KEY (min 16 chars) is required in staging/production."
                )

        if self.require_approval_auth:
            approval_key = self.approval_api_key.get_secret_value() if self.approval_api_key else ""
            if len(approval_key) < 16:
                raise ValueError(
                    "APPROVAL_API_KEY must be at least 16 characters when "
                    "REQUIRE_APPROVAL_AUTH is enabled."
                )

        if self.require_webhook_signature:
            if len(secret_value) < 16:
                raise ValueError(
                    "WEBHOOK_SECRET must be at least 16 characters when "
                    "REQUIRE_WEBHOOK_SIGNATURE is enabled."
                )
            if is_deployed and secret_value.lower() in _PLACEHOLDER_SECRETS:
                raise ValueError("WEBHOOK_SECRET must not use a placeholder value in deployment.")

        return self


def load_settings(env_override: Mapping[str, str] | None = None) -> Settings:
    """Load and validate Settings via python-decouple (or an explicit mapping in tests)."""
    getter: Callable[[str, str], str]
    if env_override is not None:
        getter = lambda key, default: env_override.get(key, default)  # noqa: E731
    else:
        getter = lambda key, default: str(decouple_config(key, default=default))  # noqa: E731

    raw_env: dict[str, Any] = {
        "app_name": getter("APP_NAME", "IncidentIQ"),
        "app_env": getter("APP_ENV", "development").strip().lower(),
        "app_version": getter("APP_VERSION", "0.1.0"),
        "api_v1_prefix": getter("API_V1_PREFIX", "/api/v1"),
        "log_level": getter("LOG_LEVEL", "INFO").strip().upper(),
        "log_json": _parse_bool(getter("LOG_JSON", "true"), key="LOG_JSON"),
        "debug": _parse_bool(getter("DEBUG", "false"), key="DEBUG"),
        "host": getter("HOST", "127.0.0.1"),
        "port": _parse_int(getter("PORT", "8000"), key="PORT"),
        "webhook_secret": getter("WEBHOOK_SECRET", ""),
        "require_webhook_signature": _parse_bool(
            getter("REQUIRE_WEBHOOK_SIGNATURE", "false"),
            key="REQUIRE_WEBHOOK_SIGNATURE",
        ),
        "webhook_max_age_seconds": _parse_int(
            getter("WEBHOOK_MAX_AGE_SECONDS", "300"),
            key="WEBHOOK_MAX_AGE_SECONDS",
        ),
        "max_incident_payload_bytes": _parse_int(
            getter("MAX_INCIDENT_PAYLOAD_BYTES", "262144"),
            key="MAX_INCIDENT_PAYLOAD_BYTES",
        ),
        "cors_origins": _parse_csv(
            getter(
                "CORS_ORIGINS",
                "http://localhost:5173,http://127.0.0.1:5173,"
                "http://localhost:8501,http://127.0.0.1:8501",
            )
        ),
        "github_api_base_url": getter("GITHUB_API_BASE_URL", "https://api.github.com"),
        "github_read_token": getter("GITHUB_READ_TOKEN", ""),
        "github_timeout_seconds": _parse_float(
            getter("GITHUB_TIMEOUT_SECONDS", "10"),
            key="GITHUB_TIMEOUT_SECONDS",
        ),
        "github_max_response_bytes": _parse_int(
            getter("GITHUB_MAX_RESPONSE_BYTES", "262144"),
            key="GITHUB_MAX_RESPONSE_BYTES",
        ),
        "github_max_commits": _parse_int(
            getter("GITHUB_MAX_COMMITS", "20"),
            key="GITHUB_MAX_COMMITS",
        ),
        "github_max_diff_chars": _parse_int(
            getter("GITHUB_MAX_DIFF_CHARS", "20000"),
            key="GITHUB_MAX_DIFF_CHARS",
        ),
        "github_allowed_repos": _parse_csv(getter("GITHUB_ALLOWED_REPOS", "")),
        "openrouter_api_key": getter("OPENROUTER_API_KEY", ""),
        "openrouter_model": getter("OPENROUTER_MODEL", "google/gemini-3.8-flash"),
        "openrouter_base_url": getter("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        "openrouter_site_url": getter(
            "OPENROUTER_SITE_URL", "https://github.com/incidentiq/incidentiq"
        ),
        "openrouter_app_name": getter("OPENROUTER_APP_NAME", "IncidentIQ"),
        "llm_timeout_seconds": _parse_float(
            getter("LLM_TIMEOUT_SECONDS", "30"),
            key="LLM_TIMEOUT_SECONDS",
        ),
        "llm_max_retries": _parse_int(getter("LLM_MAX_RETRIES", "2"), key="LLM_MAX_RETRIES"),
        "llm_max_tokens": _parse_int(getter("LLM_MAX_TOKENS", "2048"), key="LLM_MAX_TOKENS"),
        "llm_temperature": _parse_float(getter("LLM_TEMPERATURE", "0.0"), key="LLM_TEMPERATURE"),
        "agent_max_iterations": _parse_int(
            getter("AGENT_MAX_ITERATIONS", "6"),
            key="AGENT_MAX_ITERATIONS",
        ),
        "agent_max_tool_calls": _parse_int(
            getter("AGENT_MAX_TOOL_CALLS", "10"),
            key="AGENT_MAX_TOOL_CALLS",
        ),
        "agent_max_repeated_tool_calls": _parse_int(
            getter("AGENT_MAX_REPEATED_TOOL_CALLS", "1"),
            key="AGENT_MAX_REPEATED_TOOL_CALLS",
        ),
        "agent_max_token_budget": _parse_int(
            getter("AGENT_MAX_TOKEN_BUDGET", "50000"),
            key="AGENT_MAX_TOKEN_BUDGET",
        ),
        "agent_max_cost_usd": _parse_float(
            getter("AGENT_MAX_COST_USD", "0.50"),
            key="AGENT_MAX_COST_USD",
        ),
        "agent_max_duration_seconds": _parse_int(
            getter("AGENT_MAX_DURATION_SECONDS", "120"),
            key="AGENT_MAX_DURATION_SECONDS",
        ),
        "mcp_observability_enabled": _parse_bool(
            getter("MCP_OBSERVABILITY_ENABLED", "false"),
            key="MCP_OBSERVABILITY_ENABLED",
        ),
        "mcp_observability_url": getter("MCP_OBSERVABILITY_URL", "http://127.0.0.1:8001/mcp"),
        "mcp_timeout_seconds": _parse_float(
            getter("MCP_TIMEOUT_SECONDS", "10"),
            key="MCP_TIMEOUT_SECONDS",
        ),
        "mcp_max_response_chars": _parse_int(
            getter("MCP_MAX_RESPONSE_CHARS", "24000"),
            key="MCP_MAX_RESPONSE_CHARS",
        ),
        "rag_enabled": _parse_bool(getter("RAG_ENABLED", "true"), key="RAG_ENABLED"),
        "rag_docs_dir": getter("RAG_DOCS_DIR", "data/knowledge_base"),
        "rag_top_k": _parse_int(getter("RAG_TOP_K", "4"), key="RAG_TOP_K"),
        "rag_max_rewrites": _parse_int(getter("RAG_MAX_REWRITES", "2"), key="RAG_MAX_REWRITES"),
        "rag_use_llm_grader": _parse_bool(
            getter("RAG_USE_LLM_GRADER", "true"),
            key="RAG_USE_LLM_GRADER",
        ),
        "rag_auto_ingest_on_startup": _parse_bool(
            getter("RAG_AUTO_INGEST_ON_STARTUP", "true"),
            key="RAG_AUTO_INGEST_ON_STARTUP",
        ),
        "rag_max_upload_bytes": _parse_int(
            getter("RAG_MAX_UPLOAD_BYTES", "524288"),
            key="RAG_MAX_UPLOAD_BYTES",
        ),
        "auto_investigate_on_webhook": _parse_bool(
            getter("AUTO_INVESTIGATE_ON_WEBHOOK", "false"),
            key="AUTO_INVESTIGATE_ON_WEBHOOK",
        ),
        "database_url": getter(
            "DATABASE_URL",
            "postgresql+psycopg://incidentiq:incidentiq@localhost:5433/incidentiq",
        ),
        "auto_create_tables": _parse_bool(
            getter("AUTO_CREATE_TABLES", "true"),
            key="AUTO_CREATE_TABLES",
        ),
        "approval_api_key": getter("APPROVAL_API_KEY", ""),
        "require_approval_auth": _parse_bool(
            getter("REQUIRE_APPROVAL_AUTH", "false"),
            key="REQUIRE_APPROVAL_AUTH",
        ),
        "max_human_rejections": _parse_int(
            getter("MAX_HUMAN_REJECTIONS", "2"),
            key="MAX_HUMAN_REJECTIONS",
        ),
        "enable_live_publish": _parse_bool(
            getter("ENABLE_LIVE_PUBLISH", "false"),
            key="ENABLE_LIVE_PUBLISH",
        ),
    }

    try:
        return Settings.model_validate(raw_env)
    except ValidationError as exc:
        messages = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']) or 'config'}: {err['msg']}"
            for err in exc.errors()
        )
        raise ConfigurationError(f"Invalid application configuration: {messages}") from exc


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings loaded from the environment."""
    return load_settings()


def clear_settings_cache() -> None:
    """Clear cached settings (intended for tests)."""
    get_settings.cache_clear()

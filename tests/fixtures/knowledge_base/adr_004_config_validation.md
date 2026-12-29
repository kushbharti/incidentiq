---
title: ADR-004 Environment Configuration Validation
service: platform
doc_type: adr
date: 2026-09-02
---

# ADR-004: Centralized Environment Configuration Validation

## Decision
All services load environment variables via `python-decouple` into a validated Pydantic `Settings` model and fail fast on startup when required values are missing or malformed.

## Consequences
- Missing required variables raise `UndefinedValueError` or `ConfigurationError` at boot time instead of failing mid-request.
- Non-secret keys (e.g., `PAYMENT_API_URL`, `TIMEOUT_SECONDS`, `LOG_LEVEL`) are allowlisted for read-only incident inspection.
- Secret keys (`*_KEY`, `*_SECRET`, `*_TOKEN`, `*_PASSWORD`) are strictly masked in logs and observability responses.

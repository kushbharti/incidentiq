---
title: Payment Gateway Timeout Runbook
service: checkout
doc_type: runbook
date: 2026-10-12
---

# Payment Gateway Timeout Runbook

## Symptoms
- `ConnectionTimeout` or HTTP `502` responses on `POST /checkout/pay`.
- `checkout` service health reports `degraded` with p95 latency above `4000ms`.
- Repeated `payment-api timed out after 5.0s` log lines.

## Common Root Causes
1. **Misconfigured `PAYMENT_API_URL`**: Verify the current value against the previous release using `check_env_config`. Any `.invalid`, staging, or malformed endpoint causes immediate outbound timeouts.
2. **Recent deployment regression**: Inspect recent commits touching `payment_client.py` or config loaders via `github_commit_diff`.
3. **Database degradation**: Check `payments-db` health. If `error_rate_pct` is `0.0` and latency is under `50ms`, rule out database saturation.

## Remediation
- Restore `PAYMENT_API_URL` to the last known-good production host (`https://payments.example.com/charge`).
- Roll back or revert the offending commit after human approval.
- Verify checkout error rate returns below `0.5%`.

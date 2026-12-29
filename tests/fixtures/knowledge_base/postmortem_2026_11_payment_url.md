---
title: Post-Mortem - Checkout Outage from Bad Payment URL
service: checkout
doc_type: post_mortem
date: 2026-11-18
---

# Post-Mortem: Checkout Outage (2026-11-18)

## Summary
A configuration change replaced `PAYMENT_API_URL` with an unreachable placeholder domain during a routine rollout, triggering `ConnectionTimeout` errors on `100%` of payment requests for 14 minutes.

## Detection & Timeline
- `14:00Z`: Rollout updated `PAYMENT_API_URL` in environment config.
- `14:05Z`: First `ConnectionTimeout` logged in `checkout`.
- `14:19Z`: `PAYMENT_API_URL` reverted; service recovered immediately.

## Lessons Learned
- Always compare current vs previous allowlisted environment keys before blaming upstream infrastructure.
- Check `payments-db` health early to avoid chasing false database hypotheses.
- Add startup URL validation checks for outbound service endpoints.

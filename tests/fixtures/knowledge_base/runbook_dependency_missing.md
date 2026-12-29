---
title: Python Dependency and Import Failure Runbook
service: api
doc_type: runbook
date: 2026-08-21
---

# Dependency Failure Runbook

## Symptoms
- `ModuleNotFoundError: No module named '<package>'` during startup or pytest collection.
- CI failures immediately after updating `pyproject.toml` or `uv.lock`.

## Investigation Steps
1. Inspect the most recent commit diff touching `pyproject.toml` or `uv.lock`.
2. Confirm the missing package is declared in `[project.dependencies]` rather than only `[dependency-groups.dev]`.
3. Verify the container image or CI runner installed from the locked dependency file (`uv sync --frozen`).

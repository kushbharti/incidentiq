# Contributing to IncidentIQ

Thank you for contributing to IncidentIQ!

## Development Setup

Prerequisites:
- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Git

```powershell
uv sync
Copy-Item .env.example .env
```

## Branch Naming

Use `main` as the default branch and create short-lived feature branches:
- `feat/<scope>` (e.g., `feat/fastapi-foundation`)
- `fix/<scope>` (e.g., `fix/hmac-replay-check`)
- `test/<scope>` (e.g., `test/reliability-evaluation`)
- `docs/<scope>` (e.g., `docs/manual-testing`)
- `chore/<scope>` (e.g., `chore/docker-setup`)

## Commit Conventions

Use [Conventional Commits](https://www.conventionalcommits.org/):
- `chore: initialize repository and tooling`
- `feat(api): add incident submission endpoint`
- `fix(security): reject stale webhook timestamps`
- `test(api): add incident validation tests`

## Quality Checks Before Opening a PR

Run all checks locally:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest
```

Rules:
- Never commit secrets, `.env` files, or local database/vector-store artifacts.
- Add automated tests for new behavior and regression tests for bug fixes.
- Update `docs/manual-testing.md` when adding user-facing endpoints or workflows.
- Keep pull requests focused on a single phase or logical change.

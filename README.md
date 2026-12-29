# IncidentIQ

**Autonomous, evidence-driven AI incident investigation and triage platform.**

IncidentIQ receives software failure alerts from CI/CD pipelines, monitoring tools, or manual submissions; extracts structured error details; retrieves relevant runbooks and post-mortems through hybrid Agentic RAG; investigates live repositories and observability signals with read-only tools; tests competing root-cause hypotheses with falsifiers; and pauses at a durable checkpoint for authorized human approval before publishing any report.

---

## Core Capabilities

- **Deterministic Incident Triage**: Regex-based traceback, Pytest, GitHub Actions, dependency, and configuration error extraction with SHA-256 evidence hashing and secret redaction.
- **Autonomous LangGraph Workflow**: Cyclic state machine (`ingest → triage → retrieve → grade_docs → rewrite_query → hypothesize → verify → update_ledger → decide → draft_report → approval_gate → publish`) with hard iteration, tool-call, duplicate-call, token, cost, and duration budgets.
- **Evidence-Grounded Confidence**: Confidence levels (`high`, `medium`, `low`, `none`) are computed deterministically from linked artifacts, independent sources, contradictions, and refuted alternatives — never from LLM self-reported certainty. Supports an explicit `inconclusive` outcome.
- **Unified OpenRouter LLM Integration**: Configure any supported model (`OPENROUTER_MODEL`) through a single `OPENROUTER_API_KEY`.
- **Read-Only GitHub & FastMCP Observability**: Strictly read-only GitHub REST client (`GET` only) and standalone FastMCP observability server (`query_app_logs`, `get_service_health`, `check_env_config`) with allowlists, timeouts, response-size caps, and secret masking.
- **Corrective Hybrid RAG**: PostgreSQL `pgvector` semantic store + BM25 keyword retrieval fused with Reciprocal Rank Fusion (RRF), startup hydration, document upload (`.md` / `.txt`), relevance grading, bounded query rewriting, and post-mortem archival.
- **Durable Human-in-the-Loop Gate**: Single PostgreSQL database powered by SQLAlchemy 2.x + Alembic, durable `AsyncPostgresSaver` LangGraph checkpointing, Bearer-authenticated approve/edit/reject API, optimistic locking, idempotent publishing, and an append-only audit trail.
- **Automatic Webhook Investigations**: Optional background auto-investigation (`AUTO_INVESTIGATE_ON_WEBHOOK=true`) for HMAC-SHA256-verified incoming alerts.
- **React Investigation Dashboard**: White-first TypeScript workspace built with React, Vite, Tailwind CSS, TanStack Query, React Router, React Hook Form, Zod, and Motion for React.

---

## Architecture

```text
Alert Sources (GitHub Actions / Monitoring / Issues / React UI)
                         │
                         ▼
         FastAPI Gateway (HMAC + Dedupe + Parsing)
                         │
                         ▼
       LangGraph Agent (OpenRouter + Budgets + Checkpointer)
          │                    │                     │
          ▼                    ▼                     ▼
   Hybrid RAG            Read-Only GitHub      FastMCP Server
 (pgvector + BM25)     (commits/diffs/CI)    (logs/health/config)
                         │
                         ▼
       Durable Human Approval Gate (Approve / Edit / Reject)
                         │
                         ▼
        Deterministic Publish Adapter + Immutable Audit Log
```

---

## Repository Structure

```text
incidentiq/
├── src/incidentiq/
│   ├── main.py                     # FastAPI app factory & lifespan
│   ├── core/                       # Config, structured logging, security, exceptions
│   ├── api/                        # HTTP routes & dependencies
│   ├── schemas/                    # Pydantic request/response contracts
│   ├── parsing/                    # Deterministic traceback & CI log parser
│   ├── agents/                     # LangGraph state, budgets, confidence, routing, nodes
│   ├── prompts/                    # Versioned prompts & untrusted-data framing
│   ├── integrations/               # OpenRouter LLM, read-only GitHub, FastMCP client
│   ├── rag/                        # Ingestion, hybrid Chroma+BM25 retrieval, grading
│   ├── db/                         # SQLAlchemy models, sessions, repositories
│   └── services/                   # Incident, investigation, and publish services
├── mcp_servers/observability/      # Standalone read-only FastMCP server
├── frontend/                       # React + TypeScript + Vite dashboard
├── migrations/                     # Alembic schema migrations
├── data/
│   ├── knowledge_base/             # Runbooks, ADRs, and post-mortems (.md / .txt)
│   └── observability/              # Local sample logs, health, and config data
├── tests/                          # Unit and integration test suites
├── docker/postgres/init.sql        # Enables pgvector extension
├── scripts/reset_db.py             # Truncates all PostgreSQL tables cleanly
├── docker-compose.yml              # pgvector/pg16 (host port 5433)
├── alembic.ini
├── pyproject.toml
├── uv.lock
└── .env.example
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend API | Python 3.12, FastAPI, Pydantic v2, `python-decouple`, HTTPX |
| Orchestration & LLM | LangGraph, LangChain Core, OpenRouter (`langchain-openai`) |
| Tool Protocol | FastMCP |
| Retrieval (RAG) | PostgreSQL `pgvector`, BM25 (`rank-bm25`), Reciprocal Rank Fusion |
| Persistence | PostgreSQL 16 (`pgvector/pgvector:pg16`), SQLAlchemy 2.x, Alembic, `psycopg`, `langgraph-checkpoint-postgres` |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS v4, TanStack Query, React Router, React Hook Form, Zod, Motion, Lucide |
| Tooling | `uv`, Ruff, `mypy` (strict), Pytest |

---

## Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Node.js 20+ and `npm`
- Docker (optional — for PostgreSQL)
- An [OpenRouter](https://openrouter.ai/keys) API key (for live investigations)

---

## Quick Start (Windows PowerShell)

### 1. Install Dependencies & Configure Environment

```powershell
uv sync
Copy-Item .env.example .env
```

Edit `.env` and set your `OPENROUTER_API_KEY` (and optional `OPENROUTER_MODEL`, `GITHUB_READ_TOKEN`, `APPROVAL_API_KEY`).

### 2. PostgreSQL + pgvector Setup (Docker on Host Port `5433`)

Start PostgreSQL with `pgvector` enabled (mapped to host port `5433` so it does not conflict with a local PostgreSQL on `5432`):

```powershell
docker compose up -d postgres
```

Apply Alembic migrations:

```powershell
uv run alembic upgrade head
```

To truncate all tables (including LangGraph checkpoints) and start clean:

```powershell
uv run python scripts/reset_db.py
```

### 3. Run the Services

Open three PowerShell terminals:

```powershell
# Terminal 1 — FastAPI backend (http://127.0.0.1:8000)
uv run uvicorn incidentiq.main:app --reload --host 127.0.0.1 --port 8000
```

```powershell
# Terminal 2 — Standalone Observability FastMCP server (http://127.0.0.1:8001/mcp)
uv run python -m mcp_servers.observability.server
```

```powershell
# Terminal 3 — React dashboard (http://127.0.0.1:5173)
cd frontend
npm install
npm run dev
```

Interactive OpenAPI docs (non-production): `http://127.0.0.1:8000/docs`

---

## Key Environment Variables

See [.env.example](.env.example) for the full configuration reference.

| Variable | Description |
|---|---|
| `APP_ENV` | `development`, `test`, `staging`, or `production` |
| `DATABASE_URL` | PostgreSQL connection URL (`postgresql+psycopg://...`) |
| `AUTO_CREATE_TABLES` | Automatically ensure `pgvector` extension and tables exist on startup |
| `OPENROUTER_API_KEY` | API key for OpenRouter |
| `OPENROUTER_MODEL` | Active OpenRouter model slug |
| `LLM_MAX_TOKENS` | Output token cap per structured LLM call |
| `GITHUB_READ_TOKEN` | Optional fine-grained read-only GitHub token (`Contents: Read`, `Actions: Read`) |
| `GITHUB_ALLOWED_REPOS` | Optional comma-separated `owner/repo` allowlist |
| `MCP_OBSERVABILITY_ENABLED` | Enable/disable FastMCP observability tools |
| `MCP_OBSERVABILITY_URL` | HTTP endpoint of the Observability FastMCP server |
| `RAG_ENABLED` | Enable/disable hybrid RAG retrieval |
| `RAG_AUTO_INGEST_ON_STARTUP` | Automatically index `RAG_DOCS_DIR` on server boot |
| `AUTO_INVESTIGATE_ON_WEBHOOK` | Automatically queue background investigations for new `POST /api/v1/incidents` calls |
| `REQUIRE_WEBHOOK_SIGNATURE` | Enforce HMAC-SHA256 verification on incoming webhooks (required in `staging`/`production`) |
| `WEBHOOK_SECRET` | Shared secret for webhook HMAC-SHA256 signatures |
| `REQUIRE_APPROVAL_AUTH` | Enforce Bearer token authentication on approval endpoints (required in `staging`/`production`) |
| `APPROVAL_API_KEY` | Bearer key used by human reviewers to approve, edit, or reject reports |

---

## Automated Webhook Integration (GitHub Actions)

Add this step to a repository's workflow to automatically trigger IncidentIQ on CI failure:

```yaml
- name: Notify IncidentIQ on failure
  if: failure()
  env:
    INCIDENTIQ_URL: ${{ secrets.INCIDENTIQ_URL }}
    WEBHOOK_SECRET: ${{ secrets.INCIDENTIQ_WEBHOOK_SECRET }}
  run: |
    TS=$(date +%s)
    BODY=$(jq -nc \
      --arg repo "${{ github.repository }}" \
      --arg run_id "${{ github.run_id }}" \
      --arg sha "${{ github.sha }}" \
      '{source:"github_actions",service:$repo,error_message:"GitHub Actions workflow failed",repo:$repo,commit_sha:$sha,run_id:$run_id}')
    SIG="sha256=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$WEBHOOK_SECRET" -hex | awk '{print $2}')"
    curl -fsS -X POST "$INCIDENTIQ_URL" \
      -H "Content-Type: application/json" \
      -H "X-Timestamp: $TS" \
      -H "X-Signature-256: $SIG" \
      -d "$BODY"
```

---

## API Overview

| Group | Endpoints |
|---|---|
| Health | `GET /health`, `GET /ready` |
| Incidents | `POST /api/v1/incidents`, `POST /api/v1/incidents/parse`, `GET /api/v1/incidents`, `GET /api/v1/incidents/{id}` |
| GitHub (read-only) | `GET /api/v1/github/commits`, `GET /api/v1/github/commits/{sha}`, `GET /api/v1/github/workflows/failed`, `GET /api/v1/github/workflows/{run_id}` |
| Observability (FastMCP) | `GET /api/v1/observability/logs`, `GET /api/v1/observability/health`, `GET /api/v1/observability/config` |
| Knowledge Base (RAG) | `POST /api/v1/rag/ingest`, `GET /api/v1/rag/documents`, `POST /api/v1/rag/upload`, `POST /api/v1/rag/from-investigation/{id}`, `GET /api/v1/rag/search` |
| Investigations | `POST /api/v1/investigations/{incident_id}`, `GET /api/v1/investigations`, `GET /api/v1/investigations/{id}` |
| Approvals & Audit | `GET /api/v1/approvals/pending`, `POST /api/v1/investigations/{id}/decision`, `GET /api/v1/investigations/{id}/audit`, `GET /api/v1/audit` |

---

## Quality Checks & Testing

**Backend**

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy --explicit-package-bases src mcp_servers
uv run pytest
```

**Frontend**

```powershell
cd frontend
npm run typecheck
npm run build
```

All automated backend tests run offline with deterministic mocks — no external API keys are required.

---

## Security Considerations

- Never commit `.env`, API keys, tokens, or local database/vector files.
- All secrets matching common credential formats are redacted across logs, stored excerpts, RAG uploads, edited reports, and MCP responses.
- Webhook verification uses HMAC-SHA256 over `"<timestamp>.<raw_body>"` with constant-time comparison and replay-window enforcement.
- External repository, log, and document content is framed inside `<untrusted_*>` delimiters and treated strictly as passive data.
- Approval routes enforce Bearer authentication, optimistic version locking, rejection caps, and idempotency keys; publication adapters are never exposed as LLM tools.

---

## Contributing & License

See [CONTRIBUTING.md](CONTRIBUTING.md) for branching, commit conventions, and pull-request checks.
Released under the [MIT License](LICENSE).

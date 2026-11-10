# Project: BrowserPilot

BrowserPilot is an autonomous, browser-based business administration assistant: deterministic browser automation for back-office tasks (customers, jobs, invoices) in apps without APIs, with database-enforced human approvals and an independent verifier — the model proposes, deterministic code validates, humans approve, PostgreSQL verifies.

## Tech Stack

**Frontend:** Next.js 15 (App Router) + TypeScript strict, React 19, zod; same-origin `/api/*` rewrite; Playwright Test + vitest + axe-core.
**Backend:** Python 3.12 (uv workspace), FastAPI + uvicorn, SQLAlchemy 2.0 async + asyncpg, Alembic, Playwright (Chromium only), argon2-cffi, structlog; model providers behind one abstraction (Anthropic / OpenAI-compatible; scripted fake provider in CI).
**Database:** PostgreSQL 16 is the integrity layer — state machine, guards, SECURITY DEFINER functions, per-role grants, append-only audit hash chain. No Redis: polling is the correctness path, LISTEN/NOTIFY only a latency hint.

## Commands

```bash
make lint            # ruff + mypy + lint-imports (import-boundary contracts C1-C13)
make up-test         # test compose stack; needs COMPOSE_PROJECT_NAME; Docker-assigned host ports
make down            # stack + volumes down, scoped to COMPOSE_PROJECT_NAME (refuses without it)
make tracer          # walking-skeleton e2e: uv run pytest -m e2e tests/e2e/test_tracer_customer_scope.py -x
make test-fast       # regression subset: pytest -m "unit or con or db" tests (+ INT_DIRS="..." for int/e2e)
make test-<marker>   # pytest -m <marker> — markers: unit db con int e2e ui sec flt allows_decoy tc
make release-run     # T3 release candidate: brings the stack up, runs tests/nfr/release, writes reports/release-run.json
uv run python scripts/check_tc_coverage.py <slice-id> --junit reports/junit-<slice-id-lowercase>.xml
```

Every stack-scoped run starts with `export COMPOSE_PROJECT_NAME=bp-<slice>-$(date +%s); trap 'make down' EXIT` (plan decision D-4).

## Project Structure

```
backend/src/browserpilot/
  contracts/        pydantic models crossing process boundaries (pure leaf)
  domain/           deterministic logic: state machine, validation, allowlist, policy, payload hash
  db/               SQLAlchemy models, repos/ (parameterized SQL), audit client, queue
  api/              FastAPI: auth/sessions/CSRF, tasks, approvals, health
  orchestrator/     intake, scheduler, agent loop, approvals, recovery; llm/ (context_builder, gateway)
  providers/        model adapters + scripted fake (only llm.gateway may import them)
  worker/           browser worker: Playwright contexts, SecretStore, network guard, sanitizer
  verifier/         independent verification; calls verifier_complete()
  observability/    log redaction (leaf)
  admin/            bp-admin CLI (create-user, sync-profiles, verify-audit-chain)
mock_app/           synthetic target app (ui / verify / testing) with its own DB and migrations
frontend/           Next.js operator/auditor UI
config/             profiles.yaml — browser profiles (origin, allowlist, detectors, policy)
infra/              postgres/mock-db init role SQL; backend/ and mock_app/ hold the Alembic migrations
tests/              unit/ integration/ e2e/ db/ safety/ nfr/ worker/ + fixtures/plugins/ (pytest plugins)
docs/               PRD.md, design/, qa/ (585 TCs), use-cases/, plans/ (TC assignment)
```

## Architecture Overview

**Compose processes:** `postgres`, `migrate`, `api`, `orchestrator`, `browser-worker`, `verifier`, `mock-db`, `mock-migrate`, `mock-app`, `mock-verify` (frontend added in S8). One process per trust zone; each imports exactly one settings class.

**DB roles:** `bp_owner` (migrations/DDL), `bp_api`, `bp_orch`, `bp_verifier` (least privilege), and NOLOGIN `bp_verify_definer` (owns `verifier_complete`; the only role allowed to set SUCCEEDED).

**Trust boundaries:**
- TB0 untrusted — mock-app page content, model output, operator input.
- TB1 policy/control — api, orchestrator's deterministic code, PostgreSQL constraints/triggers.
- TB2 secret-bearing — browser-worker only (credentials, cookies, raw DOM).
- TB3 verification — verifier + mock-verify, sharing no credential/network/code path with TB2.

**Crossing rules:** (1) nothing enters TB1 without schema validation (closed pydantic, action registry); (2) TB2→TB1 carries only sanitized snapshots/results — never cookies, credential values or raw DOM; (3) TB1→model carries only `SanitizedContext` (built solely by ContextBuilder); (4) TB3 re-reads worker-observed record ids through the independent mock-verify path with a created-window freshness check. A task reaches SUCCEEDED only via a passing verification report.

## Environment Variables

Per-process prefixes, never shared across processes (contract C10): `BP_API_*`, `BP_ORCH_*`, `BP_WORKER_*`, `BP_VERIFIER_*`, `BP_MIGRATE_*`. DB URLs are `BP_<PROCESS>_DATABASE_URL`. See `.env.example` for names; secret values are `*_REF` indirections, never literals.

## Design Guidelines

Dense operator console; the project's design declaration lives in `.claude/rules/design.md` (populated in Slice 8) and `docs/design/`.

## Git Commit Rules (MANDATORY)

- NEVER add "Co-Authored-By" lines to commit messages
- NEVER mention Claude, AI, or any AI assistant in commits
- Commit messages should only contain the change description
- No AI attribution in any form

## Working Rules

- Explore code before making changes
- Prefer minimal diffs; no broad refactors unless requested
- Always commit after completing implementation — do NOT push unless explicitly requested

# BrowserPilot

**A browser copilot as a benchmark for autonomous AI-SDLC workflows.**

[![CI](https://github.com/ukrsite/browserpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/ukrsite/browserpilot/actions/workflows/ci.yml)
[![Nightly](https://github.com/ukrsite/browserpilot/actions/workflows/nightly.yml/badge.svg)](https://github.com/ukrsite/browserpilot/actions/workflows/nightly.yml)

## Contents

- [Description](#description)
- [Architecture](#architecture)
- [Stack](#stack)
- [Quick start](#quick-start)
- [Development](#development)
- [Project structure](#project-structure)
- [Security model](#security-model)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [License](#license)

## Description

BrowserPilot is an autonomous browser assistant for back-office administration (customers, jobs, invoices) in web applications that have no API. The model only proposes browser actions. Deterministic code validates them, humans approve sensitive steps, and PostgreSQL plus an independent verifier confirm that the records were actually saved.

The repository was also built through an AI-driven SDLC pipeline: PRD and use cases, architecture review, QA test cases, a TDD slice plan, and quality gates (lint, code review, security audit, E2E, goal-backward verification, UI review). Gate outcomes are recorded in `docs/verification/` and `CHANGELOG.md`, so the workflow can be scored against its evidence.

Everything runs against a synthetic mock business app with made-up data. No real customer systems or credentials are involved.

## Architecture

```
task → agent loop (model proposes typed actions)
     → validation + approval gate (human approves sensitive steps)
     → browser worker (executes with injected credentials)
     → independent verifier (re-reads records)
     → SUCCEEDED only on a passing verification
```

- **Trust zones:** TB0 untrusted (model output, mock-app pages, operator input), TB1 policy (API, orchestrator, DB constraints), TB2 secret-bearing (browser worker only), TB3 verification (verifier, separate read path).
- **Crossing rules:** the model sees only sanitized context. Credentials, cookies, and raw DOM never leave the browser worker.
- **Processes (Docker Compose):** `postgres`, `api`, `orchestrator`, `browser-worker`, `verifier`, `mock-app`, `mock-verify`, `frontend`. One process per trust zone.

The database is the integrity layer: task state transitions, approval decisions, verification results and the append-only audit hash chain are enforced by PostgreSQL guards and `SECURITY DEFINER` functions, never written directly by application code.

## Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 15 (App Router), React 19, TypeScript (strict), zod |
| Backend | Python 3.12 (uv workspace), FastAPI, SQLAlchemy 2.0 async, asyncpg, Alembic |
| Browser automation | Playwright (Chromium only) |
| Database | PostgreSQL 16 (state machine, guards, audit hash chain) |
| Model providers | Anthropic, OpenAI-compatible; scripted fake provider in CI |
| Testing | pytest, Playwright Test, vitest, axe-core |
| Infra | Docker Compose, Makefile |

No Redis. Polling is the correctness path, and PostgreSQL `LISTEN/NOTIFY` is only a latency hint.

## Quick start

### Prerequisites

- Docker with Compose v2
- [uv](https://docs.astral.sh/uv/) and Python 3.12
- Node.js and npm (for the frontend)

### Run the stack

Every stack command is scoped to a Compose project name, and the Makefile refuses to run without one.

```bash
uv sync                                         # backend dependencies
npm --prefix frontend ci                        # frontend dependencies

export COMPOSE_PROJECT_NAME=bp-dev-$(date +%s)
make up-test                                    # builds and starts the full stack

# Host ports are assigned by Docker; look up the operator console:
docker compose -p "$COMPOSE_PROJECT_NAME" port frontend 3000

make down                                       # stops the stack and removes its volumes
```

The stack uses the scripted fake model provider, so no API keys are needed. Test accounts and their passwords are defined in `tests/fixtures/compose-test.env`; these are synthetic fixtures, not real credentials.

### Smoke test

```bash
make tracer    # end-to-end walking skeleton against the running stack
```

## Development

```bash
make lint            # ruff, mypy and import-boundary contracts (import-linter)
make test-fast       # regression subset: unit, contract and database tests
make test-<marker>   # one marker: unit db con int e2e ui sec flt
make release-run     # release-candidate suite (brings its own stack up)

npm --prefix frontend run typecheck
npm --prefix frontend run test        # vitest
npm --prefix frontend run test:ui     # Playwright, against a running stack
```

Tests are tiered: T0 on commit (lint and unit tests), T1 on pull requests (adds database, contract, integration and security), T2 nightly (full integration, E2E, UI, fault injection), and T3 for release candidates. CI runs in `.github/workflows/`. No real LLM is used in CI.

Every automated test declares the QA case it implements with `@pytest.mark.tc("TC-x.y")`; case ids come from `docs/qa/`.

### Configuration

Each process reads its own prefixed environment variables and never shares them with another: `BP_API_*`, `BP_ORCH_*`, `BP_WORKER_*`, `BP_VERIFIER_*`, `BP_MIGRATE_*`. Secret values are always `*_REF` indirections, never literals. See `.env.example` for the variable names. Browser profiles (origin, allowlist, policy) live in `config/profiles.yaml`.

### Admin CLI

`bp-admin` provides `create-user`, `sync-profiles` and `verify-audit-chain`:

```bash
uv run bp-admin --help
```

## Project structure

```
backend/src/browserpilot/
  contracts/        pydantic models crossing process boundaries
  domain/           deterministic logic: state machine, validation, allowlist, policy
  db/               SQLAlchemy models, repositories, audit client, queue
  api/              FastAPI: auth, sessions, CSRF, tasks, approvals, health
  orchestrator/     intake, scheduler, agent loop, approvals, recovery
  providers/        model adapters and the scripted fake
  worker/           browser worker: Playwright, secret store, network guard
  verifier/         independent verification
  observability/    log redaction
  admin/            bp-admin CLI
mock_app/           synthetic target app with its own database and migrations
frontend/           Next.js operator and auditor console
config/             browser profiles
infra/              database role and init SQL
tests/              unit, integration, e2e, db, safety, nfr, worker suites
docs/               PRD, use cases, QA cases, plans, design, verification
```

Module boundaries are enforced by import-linter contracts in `make lint`.

## Security model

- Model output is untrusted: every action is validated against a typed registry before anything executes.
- Sensitive actions require a human approval, decided only through a database function.
- Only the verifier path can mark a task `SUCCEEDED`, after re-reading the records independently.
- Credentials exist only in the browser worker; logs, the model context and the client never contain them.
- API requests use closed pydantic models, server-side sessions and CSRF protection; SQL is ORM or parameterized only.

The full rules are in `.claude/rules/security.md` and `.claude/rules/architecture.md`.

## Documentation

- `docs/PRD.md`: product requirements
- `docs/use-cases/`: use cases
- `docs/qa/`: QA test cases
- `docs/plans/`: implementation plans
- `docs/design/`: design evidence and baselines
- `docs/verification/`: gate verification records
- `CHANGELOG.md`: release history

## Contributing

- Work on a feature branch (`feat/<slug>` or `fix/<slug>`), never directly on `main`.
- Use conventional commits: `type(scope): message`, with type `feat`, `fix`, `test` or `chore` and scope `api`, `ui`, `db`, `auth`, `core` or `infra`.
- Keep commits atomic and merge the base branch in rather than rebasing.
- Run `make lint` and the relevant tests before opening a pull request.
- New endpoints and domain behavior need tests for the happy path, errors, edge cases and auth boundaries.

## License

No license has been declared for this repository yet. Until one is added, all rights are reserved by the authors.

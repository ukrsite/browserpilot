# BrowserPilot

**A browser copilot as a benchmark for autonomous AI-SDLC workflows.**

## Description

BrowserPilot is an autonomous browser assistant for back-office administration (customers, jobs, invoices) in web applications that have no API. The model only proposes browser actions. Deterministic code validates them, humans approve sensitive steps, and PostgreSQL plus an independent verifier confirm that the records were actually saved.

The repository was also built through an AI-driven SDLC pipeline: PRD and use cases, architecture review, QA test cases, a TDD slice plan, and quality gates (lint, code review, security audit, E2E, goal-backward verification, UI review). Gate outcomes are recorded in `docs/verification/` and `CHANGELOG.md`, so the workflow can be scored against its evidence.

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
- **Processes (Docker Compose):** `postgres`, `api`, `orchestrator`, `browser-worker`, `verifier`, `mock-app`, `mock-verify`, `frontend`.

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

## Documentation

- `docs/PRD.md`: product requirements
- `docs/use-cases/`: use cases
- `docs/qa/`: QA test cases
- `docs/plans/`: implementation plans
- `docs/verification/`: gate verification records
- `CHANGELOG.md`: release history

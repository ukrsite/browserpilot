# Architecture Rules

## Module Boundaries (`backend/src/browserpilot/`, architecture §3)

- `contracts/` — pydantic models for everything crossing a process boundary (typed actions, sanitized snapshot, worker RPC, provider messages, params, failure reasons). Pure; shared by both sides.
- `domain/` — deterministic logic only: state machine, action validation, origin/path allowlist, sensitive-action policy, canonical approval payload, limits, param rules, verification rules, redaction patterns. stdlib + pydantic only (NFR-12).
- `observability/` — shared leaf for log redaction; imports only stdlib, structlog, `domain.redaction_patterns`.
- `db/` — SQLAlchemy 2 async models, `repos/` (repository functions, parameterized SQL), `audit.py` (the only audit write path), `queue.py` (Postgres queue: claim/lease/notify).
- `api/` — FastAPI app: auth, sessions, CSRF, tasks, approvals, health. No browser, no model calls.
- `orchestrator/` — all loops (intake, scheduler, agent, approvals, recovery, janitor, retention); `llm/context_builder.py` is the sanitizer, `llm/gateway.py` the only caller of providers.
- `providers/` — Anthropic / OpenAI-compatible adapters + scripted fake; SDK imports live only in the adapters.
- `worker/` — browser worker: Playwright contexts, `secrets.py` (only reader of credential settings), network guard, sanitizer (single response choke point). No DB access.
- `verifier/` — independent verification; owns its own code path from poll to `verifier_complete()`.
- `profiles/`, `admin/` — YAML profile loader with SSRF guard; `bp-admin` CLI.
- `mock_app/` — separate uv workspace member (synthetic target): `ui/`, `verify/` (read-only API), `testing/`, own DB/migrations.
- `frontend/` — Next.js App Router; only ever talks to `/api/*` through the same-origin rewrite.

## Import-Boundary Contracts (C1–C13, enforced by import-linter in `make lint`; tested TC-C.1..C.13)

- C1: `contracts`, `domain` and `observability.redaction` are leaves (stdlib/pydantic/structlog only).
- C2/C3: providers import nothing outside themselves; only `llm.gateway` may import `providers`; `anthropic`/`openai` SDKs only inside their adapters; only `context_builder` may construct `SanitizedContext` (capability token).
- C4: worker credentials readable only by `worker.main` and `worker.secrets` (SecretStr everywhere else).
- C5: `worker` imports no `db`, `orchestrator`, `providers`, `verifier`, `api`.
- C6: `verifier` imports no `worker`, `providers`, `orchestrator`, `api`.
- C7: `orchestrator` reaches the worker only via `contracts.worker_rpc` (network, not import).
- C8: `api` imports no `worker`, `providers`, `verifier`, `orchestrator`.
- C9: only `db.audit` may execute `audit_append`; no module writes `audit_events` directly.
- C10: one settings class per process, one env prefix each, no variable shared across prefixes.
- C11: no string-built SQL — `text()` allowed only with bind parameters, only in `db/` and migrations.
- C12: no `dangerouslySetInnerHTML`; `NEXT_PUBLIC_*` carries only the public origin.
- C13: `api` and `orchestrator` never import `verifier` (and vice versa) — the success decision stays in its own path.

## Hard Constraints

- The database is the integrity layer: the task state machine, per-edge guards, and SECURITY DEFINER functions (`approval_decide`, `approval_expire`, `verifier_complete`, `audit_append`/`audit_write`) enforce all state transitions; application code never writes terminal states, approval decisions, or audit rows directly.
- Application code never runs DDL. Schema changes go through Alembic migrations only.
- SQL only via ORM or parameterized `text()` (C11); a static check flags string-built SQL at T0.
- Every SECURITY DEFINER function sets `search_path = pg_catalog, pg_temp` and schema-qualifies all relations; owned by a NOLOGIN role (`bp_verify_definer` for `verifier_complete`).
- Settings separation (C10): one settings class per process, its own env prefix, no variable shared.
- New endpoints: closed pydantic request models (`extra=forbid`), auth dependency + CSRF check, structured error envelope; extend existing routers before adding new ones.

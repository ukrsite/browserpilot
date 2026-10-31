# Security Rules

- **Input validation:** every API request body is a closed pydantic model from `contracts` (`extra="forbid"`, explicit field length caps); a 64 KiB body cap is enforced before parsing (413), unknown fields give 422. Model output is validated against the typed action registry before anything executes.
- **SQL:** SQLAlchemy ORM or parameterized `text()` only (contract C11) — never string-built SQL.
- **Auth:** server-side sessions in the `sessions` table; only the SHA-256 hash of a session token is stored — raw tokens are never persisted or logged; user passwords hash with argon2id. Route guards in `api/deps.py`.
- **CSRF:** double-submit checked against the session's `csrf_hash` on every mutating request; missing/wrong token gives 403.
- **DB grants are the last line of defense:** no application role (`bp_api`, `bp_orch`, `bp_verifier`) may UPDATE `approvals.status` or write task terminal states / guard-owned columns directly — state transitions happen only through the DB guards and SECURITY DEFINER functions (`tasks_guard`, `approval_decide`, `verifier_complete`, `audit_append`'s event-type-to-role allowlist).
- **Secrets:** credential material is `*_REF` indirection in config/env; values never appear in the database, logs, model context or client-side code. Only the worker's `SecretStore` resolves them, and the worker's single response-encoder choke point masks exact values before anything leaves TB2; the orchestrator sends only `SanitizedContext` to the provider.
- **Audit:** append-only, enforced by DB triggers and grant revocations; `audit_write` has no application EXECUTE; forged `approval.*` / `verification.completed` events are refused database-side; chain integrity checked by `bp-admin verify-audit-chain`.
- **Errors:** structured envelope with failure-reason codes only — never stack traces, SQL text, or secret values in responses or logs.

## Sensitive Paths

Additional path globs this project treats as security-sensitive, one per line, exactly as enumerated in `docs/plans/browserpilot-mvp_implementation_plan.md` Slice 2. Additive-only on top of the harness's fixed default list: a file named `auth.py` or `secrets.py` is not a path segment equal to `auth` or `secret`, so these files are declared explicitly here. Read by the harness's Triage to force such requests to the `full` documentation tier.

- backend/src/browserpilot/api/routers/auth.py
- backend/src/browserpilot/api/deps.py
- backend/src/browserpilot/api/rate_limit.py
- backend/src/browserpilot/api/csrf.py
- backend/src/browserpilot/db/repos/sessions.py
- backend/src/browserpilot/db/repos/users.py
- backend/src/browserpilot/worker/secrets.py
- frontend/src/middleware.ts
- frontend/src/lib/session.ts
- frontend/src/lib/csrf.ts
- backend/alembic/**
- mock_app/alembic/**
- infra/**
- backend/src/browserpilot/worker/**
- backend/src/browserpilot/verifier/**
- backend/src/browserpilot/orchestrator/llm/**
- backend/src/browserpilot/orchestrator/approvals.py
- backend/src/browserpilot/orchestrator/recovery.py
- backend/src/browserpilot/domain/policy.py
- backend/src/browserpilot/domain/validation.py
- backend/src/browserpilot/domain/allowlist.py
- backend/src/browserpilot/domain/approval_payload.py
- backend/src/browserpilot/db/audit.py
- backend/src/browserpilot/api/routers/approvals.py
- backend/src/browserpilot/admin/cli.py
- mock_app/src/mock_app/testing/**
- mock_app/src/mock_app/verify/**
- config/profiles.yaml
- docker-compose*.yml
- .env.example
- tests/fixtures/compose-test.env
- frontend/next.config.ts
- frontend/src/app/approvals/**

**Additive-only union — never replace, never narrow:** the harness's fixed default sensitive-path list — any path containing `auth`, `payment`, `billing`, `secret`, or `migration` as a path segment (case-insensitive); any path under `.github/workflows/`; `install.sh`; `.claude/settings.json`; `docs/PRD.md` — is ALWAYS active, no matter what this section does or does not declare. Whatever globs are listed here are UNIONED onto that fixed list; they are never a substitute for it. This section MUST NOT be read as replacing the fixed default, and it is structurally incapable of narrowing or suppressing it: even a trivial, narrow, or completely empty `## Sensitive Paths` section still leaves the full default protection in force for every request — there is no way for project-supplied content in this file to opt out of it.

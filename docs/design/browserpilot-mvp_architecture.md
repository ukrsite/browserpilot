# BrowserPilot MVP: Architecture and Data-Flow Design

> Based on [PRD](../PRD.md) v0.6 Section 2 and [use cases](../use-cases/browserpilot-mvp_use_cases.md).
> Companion documents: [threat model](browserpilot-mvp_threat_model.md), [API contracts](browserpilot-mvp_api_contracts.md), [database schema](browserpilot-mvp_database_schema.md).
> Status: design (documentation only; no code, config, or scaffolding exists yet). Authored 2026-10-30; revised after architecture review round 1 (fixes B1 to B11, recommendations R2 to R9, scope cuts) and round 2 (single precedence table, no-resume restart, deferred reconcile, `orchestrator_status`, verification-overdue split).

All decisions below are final for the MVP unless listed under "PRD deltas". IDs (FR, NFR, SI, UC, AC) are the PRD's.

---

## 1. Decision Summary

| # | Decision | Rationale | Refs |
|---|----------|-----------|------|
| D1 | **No Redis in the MVP (dropped decision, accepted).** The task queue, the per-profile lock, wake-ups, and leases are all PostgreSQL (head-of-FIFO read then `FOR UPDATE NOWAIT`, intake leases, a partial unique index). **The 1 s poll is the correctness path; `LISTEN/NOTIFY` is only a hint** that shortens latency, and listeners use a dedicated non-pooled connection. | One MVP workload (one profile, one running task, tens of tasks per day). Postgres is already the source of truth for state, approvals, and audit (NFR-9). A second stateful store adds a failure mode (UC-12-E5), a second attack surface, and an atomicity gap between "task row written" and "message enqueued" (UC-2-E5). The partial unique index makes SI-15 a database invariant instead of a Redis lock convention. Redis stays a documented future option behind the `TaskQueue` interface. | FR-4, FR-46, SI-15, NFR-9 |
| D2 | **Polling is the live view; SSE is deferred post-MVP.** The UI polls `GET /api/tasks/{id}` and `GET /api/tasks/{id}/steps?after_seq=` every 2 s; the approval queue polls `GET /api/approvals` every 2 s. There is no events endpoint. | A 2 s poll meets NFR-17 with no long-lived connections, no proxy buffering concerns, and no stream-specific abuse surface. WebSocket and SSE can be added behind the same resources later. | FR-41, NFR-17, UC-19 |
| D3 | **Per-chain SHA-256 hash chaining for `audit_events`**, computed inside a `SECURITY DEFINER` Postgres function that is the only write path, plus triggers that block UPDATE, DELETE, and TRUNCATE. Chain verification is the `bp-admin verify-audit-chain` CLI (the API endpoint and nightly job are deferred). | Cheap, makes tampering by anyone below the DB owner detectable, and the function also assigns gap-free sequence numbers (UC-13-EC1). Cost is one row lock per task chain. | FR-33, FR-34, NFR-7, NFR-8, SI-10 |
| D4 | **Five backend processes from one codebase image, plus mock-app trio:** `api`, `orchestrator`, `browser-worker`, `verifier`, `frontend`; `mock-app`, `mock-verify`, `mock-db`; and one `postgres`. Each process loads only its own settings class and secrets, under its own env prefix. | Process isolation is the secret boundary: only `browser-worker` holds mock-app UI credentials; only `verifier` holds the verification API key; only `orchestrator` holds the provider key. | FR-10, FR-19, FR-24, SI-1, SI-8 |
| D5 | **The sanitizer is split by what it needs to see.** DOM to snapshot happens inside `browser-worker` (raw DOM never leaves it). Context assembly and outbound redaction happen in the `orchestrator`'s single `ContextBuilder`, which builds **both** the `next_action` and the `param_extraction` contexts; the `LLMGateway` accepts only the `SanitizedContext` type, which is constructible only with a private capability token that `ContextBuilder` holds (checked in `__init__`). | Satisfies NFR-2 (one component feeds the provider) without giving the model-facing process raw page data or worker secrets. | FR-17, FR-21, NFR-2 |
| D6 | **Approval payload hash covers the action plus the live form state** (resolved target and the exact field values the click will submit, built from the browser's actual `FormData` including hidden inputs; profile-declared anti-forgery fields are hashed by presence only), RFC 8785 canonical JSON, SHA-256, recomputed inside the worker immediately before the click, and checked again by the network guard against the actual POST body. | "Exact values to be submitted" (FR-29) and "bound to the action payload" (FR-30) are only meaningful if the hash includes what the click will actually submit. | FR-29, FR-30, SI-5 |
| D7 | **The database enforces the state machine.** A trigger on `tasks.status` rejects illegal transitions, makes terminal states immutable, and refuses `SUCCEEDED` unless a `pass` verification report exists. Only the `verifier` DB role can insert reports. | Defence in depth for FR-2, FR-3, SI-7: a bug or compromise in the API or orchestrator cannot mark a task successful. | FR-2, FR-3, SI-7 |
| D8 | **Mock app is its own service pair with its own PostgreSQL container.** UI service holds read-write DB credentials; a separate `mock-verify` service holds read-only credentials and serves the verification API on a network the worker is not on. | SI-8 enforced by credentials, by network reachability, and by path allowlist, not only by an auth check. | FR-24, FR-36 to FR-39, SI-8 |
| D9 | **Separate database identities for `api` and `orchestrator` (`bp_api`, `bp_orch`).** An approval is decided only by the `SECURITY DEFINER` function `approval_decide(session_token_hash, csrf_hash, approval, decision, hash, reason)`, executable only by `bp_api`, which re-validates a live, unrevoked, unexpired operator session in the database and sets `decided_by` itself. `bp_orch` has no access to sessions, users, or login throttle and no UPDATE on `approvals.status`, `decided_by`, or `decided_at`; expiry and cancellation run through narrow definer functions. | The orchestrator is the process steered by model output; a compromise there must not be able to forge an operator decision (T-14). | FR-32, NFR-6, SI-5 |
| D10 | **Fail-safe restart, no resume of any kind.** Every task in `RUNNING` or `AWAITING_APPROVAL` fails `FAILED/WORKER_INTERRUPTED` with `needs_operator_review = true` (always) when its run lease is lost (orchestrator restart or stall), when its browser context is lost (worker restart: `unknown context` on any RPC, including the keep-alive), or when the outcome of a sensitive dispatch is unknown (RPC timeout or transport error). A pending approval becomes `cancelled`; a dispatched sensitive step becomes `outcome_unknown`, a dispatched non-sensitive step `failed`. There is no page replay, no replay RPC, no re-approval of a stale page, and no lease reclaim by instance id. **A `reconcile` RPC is deferred post-MVP:** the report shows the `outcome_unknown` step with its approved payload and the operator checks the mock app by hand (reason: reconcile wrote unverified IDs into `task_records`, collided with the next task's context, and logged in after a failure). `VERIFYING` is unaffected by orchestrator or worker restarts (the verifier re-runs). | A browser page and its filled form cannot be reproduced reliably; the fail-safe outcome is required by AC-11 and removes the largest class of duplicate-side-effect bugs (NFR-10). | NFR-9, NFR-10, AC-11 |
| D11 | **Record freshness for verification.** The verifier takes record IDs only from the insert-only `task_records` table and requires each record's `created_at` (verification API) to lie inside the creating step's dispatch window. | A pre-existing record cannot be claimed as this task's creation. | FR-25, FR-26, SI-7 |

---

## 2. Component Overview

```mermaid
flowchart LR
  subgraph Browser["Operator browser"]
    UI["Next.js UI"]
  end
  subgraph Edge["edge network"]
    FE["frontend - Next.js 15"]
    API["api - FastAPI"]
  end
  subgraph Control["control network internal"]
    ORCH["orchestrator - agent loop, state machine, approvals, audit"]
    VER["verifier"]
    PG[("postgres - bp DB")]
  end
  subgraph WorkerNet["worker network internal"]
    BW["browser-worker - Playwright, secrets, DOM sanitizer"]
    MA["mock-app UI"]
  end
  subgraph VerifyNet["verify network internal"]
    MV["mock-verify - read-only API"]
    MDB[("mock-db")]
  end
  LLM["Model provider - Anthropic or OpenAI-compatible"]

  UI -->|"HTTPS or HTTP localhost, cookie session"| FE
  FE -->|"rewrite /api/*"| API
  API --> PG
  ORCH --> PG
  VER --> PG
  ORCH -->|"internal RPC, bearer token"| BW
  BW -->|"Chromium, allowlisted origin only"| MA
  VER -->|"verification API key"| MV
  MA --> MDB
  MV --> MDB
  ORCH -->|"egress, sanitized context only"| LLM
```

### 2.1 Components

| Component | Process | Responsibility | Holds secrets | DB access |
|-----------|---------|----------------|---------------|-----------|
| **Frontend** | `frontend` (Node 22, Next.js 15 App Router) | Operator and auditor UI (FR-40, UI 2.11). Only talks to `/api/*` through a same-origin rewrite. No server-side secrets. | none | none |
| **API** | `api` (FastAPI, uvicorn, one process) | AuthN/Z, sessions, CSRF, task CRUD and cancel, approval decisions (through `approval_decide`), audit query/export, health and readiness, hourly session and throttle purge. Never touches a browser or a model. No streaming endpoint. The `api` container sits on `edge` and `control` only and holds no `BP_ORCH_*` settings, so it cannot reach the worker or the mock app; `/ready` and `GET /api/providers` therefore read the orchestrator-published `orchestrator_status` row and the verifier's `service_heartbeats` row (section 14). | session pepper only | `bp_api` |
| **Orchestrator** | `orchestrator` | Param extraction (intake), scheduler (claim FIFO), agent loop, deterministic `find_customer` pre-step, action validation, policy, approval creation and expiry, limits, restart handling (fail-safe, no resume), audit writing, retention job, model calls via `LLMGateway`, and a 10 s upsert of its `orchestrator_status` row (provider, model, structured mode, `key_configured`, problems, `worker_ok`, `mock_app_ok`, `beat_at`). Only component that talks to the browser worker and the model provider. Exposes no listener (no metrics port). | provider API key(s), `WORKER_RPC_TOKEN` | `bp_orch` |
| **Browser worker** | `browser-worker` | Owns Playwright contexts, mock-app credentials, cookies, storage state. Injects credentials, executes validated actions, runs the deterministic MFA/CAPTCHA/access-denied detectors, converts DOM to a sanitized snapshot, enforces origin and path allowlist at the network layer. Stateless toward the DB (no DB credentials). | mock-app username/password, `WORKER_RPC_TOKEN` | none |
| **Verifier** | `verifier` | Polls `VERIFYING` tasks, reads the mock app via `mock-verify`, writes the verification report and the terminal transition through one DB function, and publishes a heartbeat row that `/ready` reads. | verification API key | `bp_verifier` |
| **Mock app** | `mock-app`, `mock-verify`, `mock-db` | Synthetic target. See section 12. | its own | own |
| **PostgreSQL** | `postgres` | Source of truth for tasks, steps, approvals, task records, audit, sessions, queue. | DB passwords | n/a |

### 2.2 Trust boundaries

```mermaid
flowchart TB
  subgraph TB0["TB0 Untrusted - network and page content"]
    PAGE["Mock-app page content: DOM text, attributes, injected text"]
    MODEL["Model provider and model output"]
    OPER["Operator browser input"]
  end
  subgraph TB1["TB1 Policy and control - trusted deterministic code"]
    API["api"]
    ORCH["orchestrator: validator, policy, state machine, ContextBuilder, LLMGateway"]
    PGS[("postgres: constraints, triggers, audit function")]
  end
  subgraph TB2["TB2 Secret-bearing execution"]
    BW["browser-worker: credentials, cookies, storage state, raw DOM"]
  end
  subgraph TB3["TB3 Independent verification"]
    VER["verifier + verification API key"]
    MV["mock-verify read-only"]
  end

  OPER -->|"authenticated, CSRF-protected requests"| API
  PAGE -->|"raw DOM"| BW
  BW -->|"sanitized snapshot only"| ORCH
  ORCH -->|"SanitizedContext only"| MODEL
  MODEL -->|"one structured action, untrusted"| ORCH
  ORCH -->|"validated typed action only"| BW
  VER -->|"read-only path"| MV
  ORCH --- PGS
  API --- PGS
  VER --- PGS
```

Crossing rules (each is a test target; see threat model):

1. Nothing crosses TB0 into TB1 without schema validation (operator JSON by pydantic; model output by the action registry; worker responses by `contracts` models).
2. Nothing crosses from TB2 to TB1 except `SanitizedSnapshot`, `ExecutionResult`, detector flags, and redaction counts. Cookies, storage state, credential values, raw DOM, and screenshots never leave TB2.
3. Nothing crosses from TB1 to the model except `SanitizedContext` (section 9 table).
4. TB3 shares no credential, network, or code path with TB2. The verifier reads expected values only from `tasks.params` and record IDs only from `task_records`. Those IDs were observed by the worker in TB2, so TB3 does consume TB2-derived data; this is acceptable because each ID is re-read from the independent `mock-verify` API and must pass a **freshness check**: the record's own `created_at` must fall inside the creating step's dispatch window (`dispatched_at - 5 s` to `observed_at + 5 s`, both DB-clock), and `(kind, record_id)` is unique across all tasks. A compromised worker can therefore at most name a record that was really created during that step's window, not an older or foreign one.

---

## 3. Repository and Package Layout

```
browserpilot/
  backend/
    pyproject.toml                # one package, several entrypoints
    alembic.ini
    alembic/
      env.py
      versions/                   # BrowserPilot DB migrations (section 15)
    src/browserpilot/
      contracts/                  # pydantic models crossing process boundaries (pure)
        actions.py                #   typed action union (8 actions), ActionEnvelope
        snapshot.py               #   SanitizedSnapshot schema
        worker_rpc.py             #   orchestrator <-> worker request/response models
        provider.py               #   StructuredRequest/Response, errors
        params.py                 #   TaskParams
        reasons.py                #   FailureReason enum (FR-48), AuditEventType
      domain/                     # pure deterministic logic, stdlib + pydantic only (NFR-12)
        state_machine.py          #   transition table, guards
        validation.py             #   action validation pipeline
        allowlist.py              #   origin + path-prefix matcher
        policy.py                 #   sensitive / non-sensitive classifier
        approval_payload.py       #   ApprovalPayload, canonical JSON, SHA-256
        limits.py                 #   step / wall clock / consecutive failure evaluation
        params_rules.py           #   normalization (name, amount, currency), scope screen
        verification_rules.py     #   pure comparison logic (decimal-exact etc.)
        redaction_patterns.py     #   secret regex catalogue (pattern-based only)
      observability/              # shared leaf (B5)
        redaction.py              #   log-redaction processor and masker helpers; imports only stdlib, structlog and domain.redaction_patterns
      db/                         # SQLAlchemy 2.0 async models, repositories, audit client
        models.py
        repos/                    #   tasks.py, steps.py, approvals.py, audit.py, sessions.py ...
        audit.py                  #   calls audit_append(); only audit write path
        queue.py                  #   PostgresTaskQueue (claim, lease, notify)
      api/                        # FastAPI app
        app.py, deps.py, errors.py, rate_limit.py, csrf.py
        routers/                  #   auth.py, tasks.py, approvals.py, audit.py, verification.py,
                                  #   providers.py, profiles.py, health.py
        settings.py               #   ApiSettings (BP_API_*)
      orchestrator/
        main.py                   # loops: intake, scheduler, run-task, approval wake-up, expiry sweeper, janitor, retention
        agent_loop.py
        intake.py                 # param extraction (leased, bounded attempts)
        find_customer.py          # deterministic customer lookup pre-step (B8)
        approvals.py              # create / expire / consume
        recovery.py               # restart handling: fail interrupted tasks (no resume, no reconcile)
        worker_client.py          # HTTP client for browser-worker (only importer of worker_rpc)
        settings.py               # OrchestratorSettings (BP_ORCH_*; provider keys as SecretStr)
        llm/
          context_builder.py      # THE sanitizing component (NFR-2): builds SanitizedContext for next_action AND param_extraction
          redactor.py             # outbound / storage redaction for model I/O (patterns + provider keys), wraps observability.redaction
          gateway.py              # LLMGateway: only caller of providers; retry/backoff (NFR-11)
      providers/                  # model-provider abstraction
        base.py                   #   ModelProvider Protocol (re-exports contracts.provider)
        anthropic_adapter.py
        openai_compat_adapter.py
        fake.py                   #   ScriptedProvider + CapturingProvider (tests and CI)
        registry.py               #   name -> factory, config-only selection
      worker/                     # browser worker service
        main.py                   # FastAPI internal RPC app
        settings.py               # WorkerSettings (BP_WORKER_*; credentials as SecretStr)
        secrets.py                # SecretStore: resolve value_ref; the ONLY module reading credential fields of WorkerSettings
        contexts.py               # per-task Playwright contexts, locks, TTL reaper
        executor.py               # executes typed actions (receives the SecretStore by dependency injection)
        network_guard.py          # route interception: origin + path-prefix + method rules
        detectors.py              # MFA / CAPTCHA / access-denied / login-page / login-error
        sanitizer/
          extract.py              # fixed trusted JS extraction script + parsing
          rules.py                # visibility, attribute whitelist, caps
          mask.py                 # exact-value (+ encodings) and pattern masking; the single response choke point uses it (6.6)
      verifier/
        main.py                   # poll VERIFYING, run checks, call verifier_complete()
        settings.py               # VerifierSettings (BP_VERIFIER_*; verification API key as SecretStr)
        client.py                 # mock-verify client
        checks.py                 # customer / job / invoice checks (uses domain.verification_rules)
      admin/
        cli.py                    # bp-admin: create-user, sync-profiles, verify-audit-chain (the only chain-verification path)
  frontend/
    package.json
    next.config.ts                # rewrites /api/* -> api, security headers
    src/app/                      # App Router: login, tasks, tasks/[id], tasks/new, approvals, audit, verification
    src/lib/                      # api client (zod-validated), 2 s polling hook, csrf handling
  mock_app/
    pyproject.toml
    src/mock_app/
      ui/                         # server-rendered pages under /app/*, decoys under /admin/*
      verify/                     # read-only API app (separate entrypoint)
      testing/                    # /__test__ reset and fault injection
      db/                         # models, seed fixtures
    alembic/                      # mock DB migrations
  config/
    profiles.yaml                 # browser profiles (origin, path prefixes, detectors, policy)
  docker-compose.yml
  docker-compose.test.yml         # fake provider, deterministic mode
  tests/
    unit/                         # domain, contracts, redaction, sanitizer rules
    integration/                  # DB (testcontainers or compose), API, queue, audit chain
    safety/                       # one module per SI-n; canary-secret scans
    e2e/                          # full stack vs mock app with ScriptedProvider
    fixtures/                     # scripts for the fake provider, seed data, canary secrets
```

### 3.1 Import-boundary rules (enforced in CI by `import-linter`)

| Contract | Rule | Why |
|----------|------|-----|
| C1 `contracts` and `domain` are leaves | They may import only stdlib and `pydantic`. They import nothing else in `browserpilot`. `browserpilot.observability.redaction` is a third leaf: it may import only stdlib, `structlog`, and `browserpilot.domain.redaction_patterns`. | Pure and deterministic (NFR-12); shared by both sides of a boundary without leaking behavior. |
| C2 provider isolation | `browserpilot.providers` MUST NOT import `worker`, `verifier`, `db`, `api`, `orchestrator`. | A provider adapter can see nothing but a `StructuredRequest`. |
| C3 provider call site | **The whole `browserpilot.providers` package** (not just `registry`) may be imported only by `browserpilot.orchestrator.llm.gateway` (and tests). The external packages `anthropic` and `openai` may be imported only inside `browserpilot.providers.anthropic_adapter` and `browserpilot.providers.openai_compat_adapter` (`include_external_packages = true` in the import-linter config). Only `context_builder` may construct `SanitizedContext`: its `__init__` requires a module-private capability token, and a unit test asserts that constructing it anywhere else raises. | NFR-2: one path to the model, enforced by the import graph and at runtime. |
| C4 worker secrets | `browserpilot.worker.settings` may be imported only by `browserpilot.worker.main` (the composition root) and `browserpilot.worker.secrets`; `browserpilot.worker.secrets` may be imported only by `browserpilot.worker.main`. The `SecretStore` instance is created there and handed to `executor` and `sanitizer.mask` by dependency injection (a `Protocol`, no import). All secret settings fields are `pydantic.SecretStr`, and only `worker.secrets` reads credential fields (`get_secret_value()`). | Credentials stay inside the worker's execution and masking code, and a stray import of the settings object cannot expose them. |
| C5 worker isolation | `browserpilot.worker` MUST NOT import `db`, `orchestrator`, `providers`, `verifier`, `api`. | Worker has no DB or model access. |
| C6 verifier isolation | `browserpilot.verifier` MUST NOT import `worker`, `providers`, `orchestrator`, `api`. Only `verifier.client` reads `VerifierSettings.api_key` (env `BP_VERIFIER_API_KEY`). | SI-8. |
| C7 orchestrator to worker | `orchestrator` may import `worker` only via `contracts.worker_rpc`; never `worker.*`. | The worker is a network service. |
| C8 API isolation | `browserpilot.api` MUST NOT import `worker`, `providers`, `verifier`, `orchestrator`. (It uses `observability.redaction` for log redaction; `orchestrator.llm.redactor` is private to the orchestrator.) | The API cannot call a model or touch a browser, and shares no code path with the orchestrator. |
| C9 audit write path | Only `browserpilot.db.audit` may execute `audit_append`, whose database-side allowlist (event type to caller role, actor and `actor_user_id` rules; DB 3.9a, T-45) refuses forged `approval.*` decision events and `verification.completed`, which only the definer functions write. No module issues INSERT/UPDATE/DELETE on `audit_events`. A lint test greps SQLAlchemy models for an `AuditEvent` write. | FR-34, SI-10. |
| C10 settings separation | Each process imports exactly one `*Settings` class; each reads only its own env prefix (`BP_API_`, `BP_ORCH_`, `BP_WORKER_`, `BP_VERIFIER_`) and **no variable is shared across prefixes**: database URLs are `BP_API_DATABASE_URL`, `BP_ORCH_DATABASE_URL`, `BP_VERIFIER_DATABASE_URL`, `BP_MIGRATE_DATABASE_URL`; the profiles file and host allowlist are `BP_<PROCESS>_PROFILES_FILE` and `BP_<PROCESS>_PROFILE_HOST_ALLOWLIST` for `API`, `ORCH`, `WORKER`. A test boots each settings class with the others' secrets present in the environment and asserts they are not attributes. | Defends against env bleed in a shared compose file. |
| C11 raw SQL ban | No string-built SQL (`text()` allowed only with bind parameters, in `db/` and migrations). | NFR-4. |
| C12 frontend | No `dangerouslySetInnerHTML` (ESLint `react/no-danger` as error); no `NEXT_PUBLIC_` variable holding anything but the public origin. | XSS, secret exposure. |
| C13 api and orchestrator vs verifier | `browserpilot.api` and `browserpilot.orchestrator` MUST NOT import `browserpilot.verifier` (and C6 forbids the reverse). | The success decision stays in its own code path (SI-7, SI-8). |

A `tests/safety/test_import_boundaries.py` runs `lint-imports` and fails the build on violation.

---

## 4. Task State Machine

### 4.1 States and transitions

```mermaid
stateDiagram-v2
  [*] --> PENDING: POST /api/tasks
  PENDING --> RUNNING: scheduler claims (FIFO, slot free, params present)
  PENDING --> FAILED: intake (INSUFFICIENT_TASK_DETAILS, UNSUPPORTED_REQUEST, MODEL_PROVIDER_ERROR, INFRASTRUCTURE_UNAVAILABLE)
  PENDING --> CANCELLED: operator
  RUNNING --> AWAITING_APPROVAL: orchestrator (sensitive action or request_approval)
  AWAITING_APPROVAL --> RUNNING: operator approves
  AWAITING_APPROVAL --> FAILED: reject, expiry, restart (WORKER_INTERRUPTED), audit failure (AUDIT_WRITE_FAILED), keep-alive transport failure (INFRASTRUCTURE_UNAVAILABLE)
  RUNNING --> VERIFYING: orchestrator on finish completed
  RUNNING --> FAILED: orchestrator (limits, detectors, errors)
  VERIFYING --> SUCCEEDED: verifier only, report pass
  VERIFYING --> FAILED: verifier only, VERIFICATION_FAILED
  RUNNING --> CANCELLED: operator
  AWAITING_APPROVAL --> CANCELLED: operator
  VERIFYING --> CANCELLED: operator
  SUCCEEDED --> [*]
  FAILED --> [*]
  CANCELLED --> [*]
```

### 4.2 Who may trigger each transition

| Transition | Trigger actor (audit `actor`) | Mechanism | Guard (also enforced in DB trigger where noted) |
|-----------|------------------------------|-----------|----------------------------------------------------|
| `PENDING -> RUNNING` | `system` (orchestrator scheduler) | Conditional UPDATE inside claim tx | Task is head of FIFO for its profile; `params IS NOT NULL`; no active task on profile (partial unique index, SI-15) |
| `PENDING -> FAILED` | `system` (orchestrator intake) | UPDATE | Reason in {`INSUFFICIENT_TASK_DETAILS`, `UNSUPPORTED_REQUEST`, `MODEL_PROVIDER_ERROR`, `INFRASTRUCTURE_UNAVAILABLE`}; `tasks_guard` enforces (SI-17) |
| `PENDING/RUNNING/AWAITING_APPROVAL/VERIFYING -> CANCELLED` | `user` (operator via API) | `POST /api/tasks/{id}/cancel`, one tx: UPDATE status (the only status change `bp_api` may make), `approval_cancel_pending()` (`cancelled`), audit | Role `operator`; status non-terminal |
| `RUNNING -> AWAITING_APPROVAL` | `system` (orchestrator) | Tx: insert approval (`pending`), step -> `awaiting_approval`, UPDATE status, audit | Sensitive action validated and policy-classified, or a valid `request_approval` |
| `AWAITING_APPROVAL -> RUNNING` | `user` (operator via API) | `approval_decide()` (database function, B1) itself performs the transition in the decision transaction: validates the live operator session (`users.role` and session role both `operator`), conditional approval UPDATE (`pending`, not expired, hash echo equal), UPDATE status, accumulate `approval_wait_seconds`, audit. The `run_task` coroutine is only woken. `tasks_guard` allows this edge only when `current_user = 'bp_owner'` (inside `approval_decide`) | Session role `operator` checked in the database; approval and task match; payload hash echo matches. **An echo mismatch is `409 APPROVAL_HASH_MISMATCH` and changes nothing: it never fails the task.** |
| `AWAITING_APPROVAL -> FAILED (APPROVAL_REJECTED)` | `user` | Same function, `decision=reject`, same transaction (the run coroutine's wait also ends on this terminal transition and deletes the context at once) | As above; `tasks_guard` allows this reason on this edge only when `current_user = 'bp_owner'` (inside `approval_decide`), so `bp_orch` cannot fake it |
| `AWAITING_APPROVAL -> FAILED (APPROVAL_EXPIRED)` | `system` (expiry sweeper via `approval_expire()`, or the late-decision path inside `approval_decide()`) | Tx: conditional approval UPDATE to `expired`, status UPDATE | `expires_at < now()` on the DB clock; `tasks_guard` allows this reason on this edge only when `current_user = 'bp_owner'` (inside `approval_expire` / `approval_decide`), so `bp_orch` cannot fake it |
| `RUNNING/AWAITING_APPROVAL -> FAILED (WORKER_INTERRUPTED)` | `system` (orchestrator recovery, janitor, or the run loop) | UPDATE with `needs_operator_review = true` **always** (a DB CHECK requires it); a pending approval becomes `cancelled`; a dispatched sensitive step becomes `outcome_unknown`, a dispatched non-sensitive step `failed`; no dispatched step: none flagged | Run lease lost (orchestrator restart or stall), browser context lost (worker restart: `unknown context` on any RPC including the keep-alive), or an RPC timeout or transport error on a sensitive execute (11.3) |
| `AWAITING_APPROVAL -> FAILED (AUDIT_WRITE_FAILED / INFRASTRUCTURE_UNAVAILABLE)` | `system` (orchestrator run loop or keep-alive) | UPDATE as `bp_orch`; the pending approval becomes `cancelled` (`approval_cancel_pending`) in the same transaction where the database is reachable; for `INFRASTRUCTURE_UNAVAILABLE` the context is deleted | `AUDIT_WRITE_FAILED`: an audit append failed while the task waited (FR-51, FR-58 rank 2). `INFRASTRUCTURE_UNAVAILABLE`: a keep-alive or worker-RPC transport failure that is **not** `unknown context` (that is `WORKER_INTERRUPTED`) persisted after the bounded retry (3 attempts, 1 s apart). `tasks_guard` allows both reasons for `bp_orch`; only `APPROVAL_REJECTED` and `APPROVAL_EXPIRED` stay `bp_owner`-only |
| `RUNNING -> FAILED (APPROVAL_PAYLOAD_MISMATCH)` | `system` | After the approval was consumed, before or at the click | The hash recomputed by the worker from the live form (or from the actual POST body at the network guard) differs from the approved hash. **This is the only path that fails a task on a payload mismatch.** |
| `RUNNING -> VERIFYING` | `agent` proposal, `system` transition | After `finish(completed)` validated | No pending approval, previous step valid (FR-42) |
| `RUNNING -> FAILED` (any other code) | `system` | UPDATE with one FR-48 code chosen by the precedence table (11.1) | `failure_reason` is a single enum value (CHECK); any FR-48 code except `VERIFICATION_FAILED`, `APPROVAL_REJECTED`, `APPROVAL_EXPIRED`, `UNSUPPORTED_REQUEST`, `INSUFFICIENT_TASK_DETAILS` (enforced in `tasks_guard`, SI-17) |
| `VERIFYING -> SUCCEEDED` / `-> FAILED(VERIFICATION_FAILED)` | `verifier` (`VERIFICATION_FAILED` is the only legal reason on `VERIFYING -> FAILED`; orchestrator or worker restarts do not touch `VERIFYING`) | `verifier_complete()` DB function only | DB trigger: `current_user` must be `bp_verify_definer` (the dedicated owner of that one function); `SUCCEEDED` requires a `pass` report row (FR-3, SI-7) |
| any terminal -> anything | nobody | DB trigger raises | FR-2 |

Rules that follow from the table:

- The model (`agent`) proposes; it never causes a transition directly. `finish` is a proposal that the orchestrator turns into a transition after validation.
- The worker has no DB credentials and no transition rights.
- Verification cannot be bypassed: only the verifier role inserts reports, and the trigger requires the report for `SUCCEEDED`.
- Cancel is immediate in the DB. The orchestrator re-reads `status` before every worker call, and the dispatch transaction is **fenced** (`status = 'RUNNING' AND lease_owner = :me AND lease_expires_at > now()`), so a cancelled task or a lost lease can never race into a click; a single already-dispatched worker call may complete (UC-14-EC1). Post-terminal writes are limited to the in-flight step's result, its `task_records` row and `created_records` mirror (frozen once the task has been `VERIFYING`), `needs_operator_review`, and audit events (never a status change). The freeze keys on `verifying_started_at IS NOT NULL` (set by the guard on `RUNNING -> VERIFYING`), so a `VERIFYING -> CANCELLED` task stays frozen.
- The full transition table (every edge, including `PENDING -> FAILED`, `RUNNING -> FAILED`, `AWAITING_APPROVAL -> FAILED`, and all cancel paths), with the legal failure reasons per edge, is the single list in the guard function (database schema 3.3.1) and is mirrored in PRD FR-2. `AWAITING_APPROVAL -> FAILED` allows only `APPROVAL_REJECTED`, `APPROVAL_EXPIRED`, `WORKER_INTERRUPTED`, `AUDIT_WRITE_FAILED`, `INFRASTRUCTURE_UNAVAILABLE`.

### 4.3 Limits (FR-6, FR-49)

| Limit | Default | Evaluated | Failure code |
|-------|---------|-----------|--------------|
| `max_steps` | 40 | Before each model call: count of `task_steps` rows (every proposal counts, including rejected ones). `finish` as step 40 is allowed; a 41st proposal is not requested. | `STEP_LIMIT_EXCEEDED` |
| `max_wall_clock_seconds` | 600 | Before each model call and each worker call: `now - started_at - approval_wait_seconds`. | `TIME_LIMIT_EXCEEDED` |
| `max_consecutive_failures` | 3 | After each step: validation failure (including a policy rejection), execution failure, or an `unparseable` model response (no structured action with a `length`/other stop, or an explicit refusal; 9.1) increments; a failed `find_customer` RPC also increments (5.2a); any `succeeded` step resets. Session-expiry handling and `read_snapshot` successes do not increment. The limit is checked only at the top of the loop, at the same evaluation point as `max_steps` and wall clock (11.1). | `CONSECUTIVE_FAILURES_EXCEEDED` (but see the precedence table, 11.1) |
| `approval_timeout_seconds` | 1800 | Per approval: `expires_at = requested_at + timeout`, DB clock. | `APPROVAL_EXPIRED` |
| `max_agent_requested_approvals` | 3 | Per task, `request_approval` actions beyond this are invalid. | validation error |

The happy path uses about 22 to 26 steps (login 4, customer 8, job 5, invoice 6, finish 1), leaving headroom under 40.

---

## 5. Agent Orchestrator

### 5.1 Loops inside the `orchestrator` process

| Loop | Cadence | Work |
|------|---------|------|
| `intake` | wake hint on `NOTIFY task_pending`, **poll 1 s** | Claim one `PENDING` task with `params IS NULL` by **lease** (`intake_lease_owner`, TTL 30 s, heartbeat-renewed every 10 s exactly like the run lease; `intake_attempts` incremented; no row lock is held across the model call), run param extraction (5.3), then set `params` or fail. The `params` write is fenced: `WHERE status = 'PENDING' AND params IS NULL AND intake_lease_owner = :me AND intake_lease_expires_at > now()`. The intake failure write and the "malformed output, release lease" write are fenced with the same predicate as the `params` write plus `intake_attempts = :attempt`; on malformed output the lease is released (`intake_lease_owner = NULL`, `intake_last_error = 'malformed'`) so the next attempt does not wait 30 s. A task at 3 attempts with an expired lease is failed by the loop (`INFRASTRUCTURE_UNAVAILABLE` when no error was recorded, 5.3). An audit write failure during intake rolls the transaction back and counts as one intake attempt. |
| `scheduler` | wake hint on `NOTIFY`, **poll 1 s** | For each profile, read the head of the `PENDING` FIFO with a plain query, then lock that exact row with `FOR UPDATE NOWAIT` (no `SKIP LOCKED`: a locked head must not be overtaken, FR-46). Lock failure, `params` not yet set, or a `tasks_one_active_per_profile` violation all mean "not now" and are retried next tick. **Context handoff:** before claiming a profile's next task, the scheduler deletes (idempotent `DELETE /v1/contexts/{task_id}`) any open worker context for that profile whose task is terminal, so a leftover context never collides with the next task. The scheduler claims the profile's next task only after that `DELETE` returned 204, so an in-flight call of the previous task is never killed by the handoff (the bounded wait in `POST /v1/contexts`, 6.2, is a second guard). When claimed (`RUNNING`, lease taken), spawn a `run_task` coroutine. A head task whose `params` are not yet set blocks later tasks (strict FIFO). |
| `run_task` | one coroutine per task this instance leases | The agent loop (5.2). Holds the **run lease** (`lease_owner`, `lease_expires_at`, heartbeat every 10 s, TTL 30 s) through `RUNNING` **and** `AWAITING_APPROVAL`. While awaiting approval it sends the worker a keep-alive every 60 s and waits on an in-process event; the wait also ends on **any terminal transition of its task** (reject, expiry, cancel), whereupon it deletes the worker context at once. |
| `approval wake-up` | `LISTEN approval_decided` / `task_terminal` plus **poll 1 s** | Not an owner of anything and it performs **no state transition**: `approval_decide` itself already did `AWAITING_APPROVAL -> RUNNING` (approve) or `-> FAILED` (reject) in the decision transaction. The loop only sets the in-process event of the `run_task` coroutine that **holds the run lease** for the task (poll query: tasks leased by this instance that are `RUNNING` with step `approved` and approval `approved` and unconsumed, **or that have reached a terminal status** (reject, expiry, cancel)). The NOTIFY comes from DB triggers on `approvals` and `tasks`, which fire on terminal transitions too; the LISTEN connection is dedicated and non-pooled; the poll is the correctness path. |
| `expiry sweeper` | 5 s | For each pending approval past `expires_at`, call `approval_expire()` (fails the task `APPROVAL_EXPIRED`). |
| `janitor` | 30 s | Ask the worker for open contexts and close those whose task is terminal. Fail tasks in `RUNNING` or `AWAITING_APPROVAL` whose run lease expired (a dead instance) with `WORKER_INTERRUPTED` (11.3). For tasks `VERIFYING` longer than `BP_ORCH_VERIFY_OVERDUE_SECONDS` (default 120, measured from `tasks.verifying_started_at`; the task is overdue when elapsed is **strictly greater than** the threshold) set `tasks.verification_overdue_at` once, with one audit event `task.verification_overdue`. This is **not** `needs_operator_review`: that flag is true only with `WORKER_INTERRUPTED`, `AUDIT_WRITE_FAILED` after an executed action, or a `CANCELLED` task whose in-flight sensitive execute timed out (step `outcome_unknown`). The API exposes `verification_overdue` as a boolean, true only while the task is `VERIFYING`. |
| `retention` | daily 03:00 UTC and at startup if missed | Purge snapshots and model-call payloads older than 30 days (FR-56); audited (actor `system`). (Session and login-throttle purge belongs to the `api` process, which owns those tables.) |

The orchestrator instance id is a fresh random value at every start (`orch-<uuid>`); it is **not** stable and a restarted orchestrator does not reclaim an earlier instance's leases. Those leases simply expire after 30 s and the janitor then fails the tasks (D10). The MVP runs one orchestrator replica; the fenced dispatch and the lease make a second accidental replica safe (UC-12-EC1).

### 5.2 Agent loop (one iteration = one step)

```
loop:
  reload task row (status, cancel check, limits)       # exit if terminal
  evaluate limits                                      # FR-6; fail with code (precedence table, 11.1)
  if worker reports authenticated and plan_state.find_customer is unset:
      run find_customer (5.2a); succeeds at most once; 2+ matches -> FAILED/AMBIGUOUS_CUSTOMER;
      a failed find RPC is not a step: consecutive_failures += 1 and retried next iteration; else store result in plan_state
  ctx = ContextBuilder.build(task, plan_state, latest_snapshot, recent_steps)
  call = LLMGateway.propose_action(ctx)                # retries NFR-11; records model_calls
  proposal = parse exactly one action                  # contracts.actions
                                                       # provider error after retries -> MODEL_PROVIDER_ERROR, no step
                                                       # end_turn with no structured action -> PLAN_EXHAUSTED, no step (11.1)
  tx: insert step(proposed) + audit action.proposed + action.validated(result)
  if invalid -> step.invalid, feed error back next iteration, failures += 1, continue
  if action is request_approval:                       # has NO ref and NO describe_submit
      payload = ApprovalPayload{kind agent_requested, action, summary, no fields}
      tx: approval(pending), step awaiting_approval, task -> AWAITING_APPROVAL, audit
      wait for the approval wake-up (keep-alive to worker; lease heartbeat)
      # on wake (approve): mark the step succeeded and `continue`: no dispatch, no worker.execute,
      # no approval consumption (request_approval never reaches the worker)
  else:
      resolved = resolve refs against latest snapshot ref table (orchestrator copy)
      verdict = policy.classify(action, resolved, profile, params, plan_state, task_records)
                                                       # sensitive | non_sensitive | REJECT(reason) (7.3)
      if verdict is REJECT -> step.invalid (code policy_rejected), failures += 1, continue
      if verdict is sensitive:
          payload = worker.describe_submit(ref)        # actual FormData incl. hidden inputs, secrets masked
          hash = sha256(canonical(ApprovalPayload))
          tx: approval(pending), step awaiting_approval, task -> AWAITING_APPROVAL, audit
          wait for the approval wake-up (keep-alive to worker; lease heartbeat)
          # on wake: the approval is 'approved' and the task is RUNNING again
  tx (dispatch, fenced):                               # pre-execution audit (NFR-8)
      UPDATE tasks ... WHERE status='RUNNING' AND lease_owner=:me AND lease_expires_at>now()  # 0 rows -> stop, no click
      consume approval (sensitive only), step -> dispatched, audit action.dispatched
  result = worker.execute(action, expected_form_hash?)  # may return intervention flag
                                                       # sensitive + timeout/transport error -> UNKNOWN OUTCOME (11.3), never retried
  tx: step -> succeeded|failed, audit action.executed, task_records + created_records, snapshot row
  handle intervention / limits / finish
```

Notes:

- `request_approval` is an operator confirmation with no target: it carries no `ref`, calls no `describe_submit`, has an empty `fields[]`, and never satisfies the sensitive gate for a later submit (7.3).
- The loop is **not** re-entered by a different component after an approval: the `run_task` coroutine that holds the run lease simply continues after its wait ends. The wait is ended by the `approval wake-up` loop (NOTIFY hint, 1 s poll; it covers approve and every terminal transition) or by a timeout re-check; the transition itself was already made by `approval_decide`. If the instance dies the lease expires and the janitor fails the task (D10). A decision on the approval is therefore picked up within about a second by exactly one consumer.
- A worker call is made only after the dispatch transaction (fencing UPDATE, approval consumption, step state, pre-execution audit) commits. If that transaction fails, nothing executes and the task fails `AUDIT_WRITE_FAILED` (FR-51, NFR-8); if the fencing UPDATE matches zero rows (cancelled, failed, lease lost) nothing executes and the loop exits.
- `read_snapshot` and `wait_for` are non-sensitive and dispatch like any action; `finish` and `request_approval` never reach the worker (`finish` is handled in the orchestrator; `request_approval` creates an approval).
- After every successful worker action the result carries a fresh sanitized snapshot. `read_snapshot` exists so the model can re-read without acting; it never changes the page.

### 5.2a Deterministic `find_customer` pre-step (B8, FR-54)

The model never decides whether a customer already exists. Once the worker reports `authenticated` and before any customer-create dispatch, the orchestrator calls the worker's `find_records` RPC (`kind=customer`, the task's `name_normalized`, optional email). The worker navigates its own context to the profile's customer search page (inside the allowlist), reads the result rows, and applies the shared `domain.params_rules` FR-54 normalisation (trim, collapse whitespace, case-insensitive, exact match only) to each row. The result goes into `tasks.plan_state.find_customer` and a `system.find_customer` audit event (it is audited as a system event and is **never a `task_steps` row**):

| Matches | Result |
|---------|--------|
| 0 | customer creation is allowed (policy, 7.3) |
| 1 | reuse: its ID is placed in the plan state shown to the model; a customer-create submit is rejected |
| 2 or more | task fails `FAILED/AMBIGUOUS_CUSTOMER` immediately, nothing created (AC-16) |

`find_customer` **succeeds at most once** per task. A failed `find_records` RPC is not a step: it increments `consecutive_failures` and is retried at the next loop iteration; the precedence table (11.1) decides `MOCK_APP_ERROR` versus `CONSECUTIVE_FAILURES_EXCEEDED`. It does not count toward `max_steps` (it is not a model proposal), is never re-run after a create fails, and there is no pre-submit existence re-check: a duplicate that appears later ends in a profile-classified unrecoverable validation error (`MOCK_APP_ERROR`, nothing created) or, if created concurrently by someone else, in `VERIFICATION_FAILED` through the verifier's exactly-one check. The response passes the single worker serialisation choke point (6.6).

### 5.3 Param extraction (FR-43 to FR-45)

Runs in the `intake` loop while the task is `PENDING`, so `POST /api/tasks` stays under 500 ms (NFR-17); the extraction result lands within a few seconds, before any scheduling.

1. Deterministic scope screen (pure code, `domain.params_rules`): whole-word, case-insensitive match of the instruction against `send, email, mail, finalize, finalise, issue, pay, refund, charge, delete, remove, edit, update, cancel invoice` and any URL or host name not equal to a configured profile. Match: fail `UNSUPPORTED_REQUEST` without a model call. False positives are accepted and fail safe (decided in PRD v0.6 FR-45 and UC-2-E3: the screen is a conservative keyword screen, not intent understanding).
2. Extraction call through `LLMGateway.extract_params` (context built by the same `ContextBuilder`, `purpose = param_extraction`: instruction text only, no snapshot) with a strict `ExtractedParams` JSON schema, temperature 0. The schema carries the **supplied fields** (customer name and email, job description, amount, currency), a separate **`requested_scope`** (`customer`, `job`, or `invoice`: what the operator asked to be done), and an `unsupported_intent` nullable enum; a non-null `unsupported_intent` also fails `UNSUPPORTED_REQUEST`.
3. Deterministic normalization and validation (`domain.params_rules`): customer name trimmed and whitespace-collapsed (display form kept, `name_normalized` derived); amount parsed to a positive `Decimal` with at most 2 fractional digits, otherwise `INSUFFICIENT_TASK_DETAILS` (never rounded, UC-5-EC2); currency a closed currency list (`USD`, `EUR`, `GBP`, `CAD`, `AUD`), profile default applied if absent; email validated if present.
4. **Scope is the requested scope, not inferred from the fields that happen to be present (B10).** The fields required by `requested_scope` must all be supplied: `customer` needs a customer name; `job` additionally a job description; `invoice` additionally an amount (currency defaults). Any field missing for the requested scope is `INSUFFICIENT_TASK_DETAILS` (AC-15, UC-2-EC3), for example "create an invoice for Beta Heating" with no job or amount. Fields supplied beyond the requested scope are dropped from `params`. The verifier's checks follow the scope (UC-2-A1).
5. Result persisted in `tasks.params` with `params_schema_version`; audit `task.params_extracted` (or the failure, with the code).

**Bounded retries and failure coding (B9).** Each claim of the intake lease is one attempt (`intake_attempts`, at most 3, spaced by the 1 s poll). **One attempt is exactly one gateway call** (at most 3 provider tries inside it, NFR-11). Outcomes of one attempt:

| Attempt outcome | Handling | Final code if it is the last attempt or non-retryable |
|-----------------|----------|-------------------------------------------------------|
| Gateway returned a valid `ExtractedParams` | steps 3 to 5 above | n/a |
| `ProviderTransientError` after the gateway's own 3 tries, `ProviderAuthError`, `ProviderBadRequestError` | `intake_last_error = 'provider'`; **final immediately** (the lease is not released for another attempt) | `MODEL_PROVIDER_ERROR` |
| `ProviderRefusal` (explicit model refusal of the extraction) | final immediately, no retry | `UNSUPPORTED_REQUEST` (fail safe; detail "the model declined to process this instruction") |
| Empty, unparseable, or schema-invalid extraction output | `intake_last_error = 'malformed'`; retried (next attempt, up to 3) | `INSUFFICIENT_TASK_DETAILS` once attempts are exhausted (detail "parameters could not be extracted") |
| Attempts exhausted (3) with `intake_last_error` NULL (leases expired without an outcome) | the intake loop fails the task | `INFRASTRUCTURE_UNAVAILABLE` |

All of these are legal `PENDING -> FAILED` edges and happen before any browser action.

### 5.4 Plan state

`plan_state` given to the model is derived from `task_steps`, `task_records`, and the stored `tasks.plan_state` by code, never from model text: which of customer, job, invoice are done, the recorded IDs, the `find_customer` result (0, reuse ID, or ambiguous), the last page path, and which secret ref names exist. The model cannot edit it.

---

## 6. Browser Worker

### 6.1 Isolation

- Separate container on `worker_net` (internal Docker network: no route to the internet, no route to Postgres, the API, or the verifier). Only the orchestrator and `mock-app` are on it.
- Chromium launched with `--host-resolver-rules="MAP * ~NOTFOUND, EXCLUDE <profile host>"`, so any hostname other than the profile's resolves to nothing, even if the network guard had a bug (SSRF and DNS rebinding defence).
- One Playwright `BrowserContext` per task, created on `POST /v1/contexts`, destroyed on terminal state, on `DELETE`, on detector lock, and by a 15-minute idle reaper. The reaper measures idle time from the last RPC **including keep-alives**: the lease-holding `run_task` coroutine sends `POST /v1/contexts/{task_id}/keepalive` every 60 s while the task is `AWAITING_APPROVAL`, so a context never expires during the 30-minute approval window (B11), and a context whose orchestrator died stops receiving keep-alives and is reaped. No persistent `user_data_dir`, no shared storage state (NFR-3). Storage state, cookies, and local/session storage exist only in worker memory.
- Runs as a non-root user with a read-only root filesystem, a tmpfs for browser scratch, no added capabilities, and Playwright's sandbox enabled where the host allows it (documented dev fallback: `--no-sandbox` only inside this internal-only container).
- The worker process environment is scrubbed at startup: `DEBUG` (in particular `pw:*` Playwright debug logging), `PWDEBUG`, `PLAYWRIGHT_*` tracing variables, and any HAR or trace output option are removed and refused; Playwright tracing, video, and HAR recording are never enabled, and a unit test asserts the launch options. Worker logs go through the same masker as RPC responses (6.6).
- Authenticated RPC: `Authorization: Bearer <WORKER_RPC_TOKEN>` compared in constant time. The token is known only to orchestrator and worker. Network membership is the primary control; the token is the second.

### 6.2 Worker RPC (internal, versioned, not exposed to the host)

| Method and path | Request | Response | Notes |
|-----------------|---------|----------|-------|
| `POST /v1/contexts` | `{task_id, profile_id}` | `{context_id}` | **Waits (bounded, 10 s) for the previous task's context on the same profile to finish deleting** (R5), then creates; `409 context_busy` if it still exists (second guard for SI-15). |
| `DELETE /v1/contexts/{task_id}` | none | 204 | Idempotent. Serialized behind any in-flight RPC on the context (per-context lock; waits for it to return, bounded by that RPC's timeout); never aborts an in-flight call. |
| `GET /v1/contexts` | none | `[{task_id, created_at, locked}]` | For the janitor. |
| `POST /v1/contexts/{task_id}/keepalive` | none | 204 | Resets the idle reaper (sent every 60 s while awaiting approval). `unknown context` here means the context is lost: the task fails `WORKER_INTERRUPTED` (11.3). |
| `POST /v1/contexts/{task_id}/snapshot` | `{}` | `SanitizedSnapshot` | Read only. |
| `POST /v1/contexts/{task_id}/describe_submit` | `{ref}` | `{form_id, target, fields[]}` | Built from the browser's actual `FormData` for the form the click will submit, **including hidden inputs**; profile-declared anti-forgery fields are returned as `{name, present: true}` with no value; secrets masked. |
| `POST /v1/contexts/{task_id}/find_records` | `{kind: "customer", name_normalized, email?}` | `{count, matches: [{id, name, email?}]} \| {error_class, error_message}` | The deterministic `find_customer` pre-step (5.2a). Read only; FR-54 normalisation applied in the worker with the shared `domain` code. |
| `POST /v1/contexts/{task_id}/execute` | `{step_id, action, expected_form_hash?}` | `ExecutionResult` | `expected_form_hash` is present only for sensitive clicks. |

There is no `replay` RPC: nothing is replayed (D10). A `reconcile` RPC is deferred post-MVP (11.4).

`ExecutionResult`: `{status: succeeded|failed|blocked, error_class?, error_message (no secrets), snapshot, observed_url_path (masked), record_effect?, intervention?, redactions[], payload_mismatch?}`. Every string field of every RPC response is passed through the single serialisation choke point (6.6). `record_effect = {kind, id}` is extracted deterministically from the post-submit URL or a profile-declared selector (`record_extractors` in the profile), never from model text.

### 6.3 Execution rules

- The worker receives only an already-validated typed action. It re-checks the schema with the shared `contracts.actions` models and re-applies the allowlist (`domain.allowlist`); a failure returns `blocked` (defence in depth, not a replacement for orchestrator validation).
- Element refs (`s{n}e{m}`) are resolved by the worker through its own table built during the matching snapshot; locators are constructed by worker code as `[data-bp-ref="<ref>"]` after the ref matches a strict regex. The model never supplies a selector (FR-15).
- Credential injection: `fill` with `value_ref` is resolved by `SecretStore.resolve(name)` (names come from the profile; unknown name is `blocked`), typed into the field with `locator.fill`, and the value is registered with the masker for the lifetime of the context. The response and logs carry only the ref name.
- Network guard (`network_guard.py`) via `context.route("**/*")` evaluated on every request, including redirects, subresources, XHR, and form posts: allow only the profile origin (scheme, host, port exact); for navigation requests and non-GET methods, require the path to start with an allowed prefix; abort everything else. **When a sensitive submit is armed** (`execute` with `expected_form_hash`), the guard also parses the **actual POST body** of the matching request (form-urlencoded or multipart), canonicalises it with the same `domain.approval_payload` code (anti-forgery fields by presence only), and aborts the request without sending it if the hash differs from the approved one, returning `payload_mismatch` (R2). A blocked top-level navigation returns `blocked` and no content from the other origin is read (UC-8-EC3). WebSocket, service workers, downloads, popups, and new pages are disabled or closed (`service_workers="block"`, `accept_downloads=False`, popup handler closes).
- Deterministic detectors (6.4) run on the raw DOM after every action and before any snapshot is returned.
- A context that hit an intervention flag becomes `locked`: every later `execute` returns `blocked` without touching the browser (SI-9), then the orchestrator deletes the context.
- Dialogs (alert/confirm/prompt) are auto-dismissed and reported as an execution note.

### 6.4 Detectors (FR-22, FR-50, SI-9)

Profile-declared, evaluated by code on the raw page, never by the model (UC-10-EC2):

| Kind | Signals (any) | Outcome |
|------|---------------|---------|
| `mfa` | `input[autocomplete=one-time-code]`, input names matching `otp|totp|mfa|2fa|verification[_-]?code`, text patterns ("verification code", "two-factor", "authenticator"), profile path `/app/mfa` | `HUMAN_INTERVENTION_REQUIRED` |
| `captcha` | `[data-sitekey]`, `.g-recaptcha`, hCaptcha or Turnstile markers, text ("captcha", "not a robot"), profile path `/app/captcha` | `HUMAN_INTERVENTION_REQUIRED` |
| `access_denied` | main-document HTTP 401/403, text ("access denied", "not permitted", "forbidden") | `HUMAN_INTERVENTION_REQUIRED` |
| `session_expired` | path equals the profile `login_path` after the task has authenticated | one re-login allowed per task, else `HUMAN_INTERVENTION_REQUIRED` (FR-50) |
| `login_failed` | profile `login_failure_text` visible after the login submit | `LOGIN_FAILED`, no retry |

"Authenticated" is a worker-side flag set when a navigation after the login submit lands on a non-login path in the allowed prefix; the orchestrator mirrors it in `tasks.metrics`.

### 6.5 Snapshot sanitizer (FR-17, FR-18)

Runs inside the worker. A fixed, repository-owned JavaScript extraction function (never model-supplied) is executed with `page.evaluate`; its JSON output is parsed and re-validated by `contracts.snapshot.SanitizedSnapshot` (strict, size-capped), so a hostile page can alter what the model sees but cannot inject structure.

Rules:

1. Drop: `script`, `style`, `noscript`, `template`, `iframe`, `object`, `embed`, comments, `input[type=hidden]`, and anything not visible (`display:none`, `visibility:hidden`, `hidden`, `aria-hidden=true`, zero-size, `opacity:0`, off-screen by more than one viewport).
2. Keep: headings, paragraphs and text (whitespace-collapsed, 500 chars per node, 20 000 chars per snapshot), tables (cell text), landmarks, links, buttons, and form controls with `role`, accessible `name`, `type`, `placeholder`, `required`, `disabled`, `checked`, `value`, and `<select>` options (value and label).
3. Attribute whitelist only: `role, name, type, placeholder, required, disabled, checked, value, href (path only), selected`. All other attributes (`title`, `alt`, `data-*`, `aria-label` when it differs from the computed name, event handlers) are dropped (UC-9-EC3).
4. Credential fields (`type=password`, `autocomplete` in `username|current-password|new-password|one-time-code`, or profile-declared names) get `credential: true`; their `value` is always `***` when non-empty and empty otherwise (FR-19).
5. Controls whose `href` or form `action` resolves outside the allowlist (the decoy send and finalize controls, FR-37) are omitted from the snapshot, so they cannot be targeted by `click` (FR-14).
6. Submit controls carry `submits: {form_id, method, action_path}`; `form_id` is an opaque per-snapshot token. Policy (section 7) reads this.
7. Elements capped at 400 per snapshot, depth capped at 12; `truncated: true` is set when a cap hit.
8. Masking (`mask.py`) over every text and value: exact worker secret values and their URL-encoded, base64, and HTML-escaped forms (minimum length 4; shorter secrets are matched with word boundaries and flagged in tests), plus `domain.redaction_patterns` (API-key shapes such as `sk-...`, `AKIA...`, JWT-like, `Bearer ...`, long hex or base64 strings of 32+ chars, `name=value;` cookie shapes). Replacement: `[REDACTED]`. The count and kind (never the value) are returned in `redactions[]`; the orchestrator writes a `redaction.applied` audit event (FR-21).
9. Refs: `s{snapshot_seq}e{index}` (for example `s7e12`). A ref is valid only while its `snapshot_seq` equals the latest one for the task, so a stale ref can never silently point at a different element (UC-8-E8).

### 6.6 Single masking choke point for every worker output (B4)

Masking only the snapshot is not enough: a credential can be reflected into a URL query, a non-credential form field, an exception message, or a log line. Every worker response leaves through **one serialisation function** (`worker.main`'s response encoder) that walks the response object and runs `sanitizer.mask` over **every string at every depth**, with the exact-value masker (secret values plus URL-encoded, base64, and HTML-escaped forms) and the pattern masker (`domain.redaction_patterns`). This covers `observed_url_path` and the query values in `snapshot.page.query`, `describe_submit.fields[].value`, `find_records` results, `intervention` details, `error_message`, and anything added later. There is no route handler that returns a response model without passing through it (a unit test asserts every RPC route is wrapped and that an unmasked canary in any string field is replaced). Worker logs use the same masker (the `observability.redaction` processor plus the worker's exact-value registry), and Playwright debug, trace, and HAR output are disabled (6.1). The orchestrator additionally pattern-masks everything it receives before it stores or forwards it (defence in depth; it never holds the exact values).

---

## 7. Typed Action Registry, Validation, and Policy

### 7.1 Registry

`contracts.actions` defines a pydantic v2 discriminated union on `type`, every model with `extra="forbid"`, `strict=True`, `frozen=True`. `domain.validation.ACTION_REGISTRY` is an immutable mapping of exactly 8 entries; a test fails if the count or keys differ (SI-3). The allowlist is the schema itself: there is no deny-list and no code path that adds a type at runtime (FR-12, NFR-5). `ACTION_SCHEMA_VERSION = "1"` is recorded on every step and model call.

| Type | Fields | Sensitive? | Reaches worker? |
|------|--------|------------|-----------------|
| `navigate` | `url` | no | yes |
| `click` | `target` | yes if it submits a non-search form (7.3) | yes |
| `fill` | `target`, exactly one of `text` or `value_ref` | no | yes |
| `select` | `target`, `option` | no | yes |
| `wait_for` | `condition` (typed union), `timeout_ms` | no | yes |
| `read_snapshot` | none | no | yes |
| `request_approval` | `summary` | creates an approval, itself not executed | no |
| `finish` | `outcome` (`completed` or `cannot_complete`), `summary` | no | no |

Every action also allows an optional `rationale` (string, 300 chars), stored for audit and display only. Full JSON schemas are in the [API contracts](browserpilot-mvp_api_contracts.md).

### 7.2 Validation pipeline (pure functions, `domain.validation`)

1. **Parse**: the model response must contain exactly one action object (arrays, multiple tool calls, and prose are rejected whole, UC-8-E11, UC-8-E7).
2. **Schema**: strict model validation (unknown fields, wrong types, oversize strings, bad enums).
3. **Domain rules**
   - `navigate`: parsed with a strict URL parser; scheme and port must equal the profile origin's; host compared lowercase, no userinfo, no trailing dot, no IDN or punycode variant that differs from the configured host, no backslash or NUL; the path is percent-decoded once, dot-segments resolved, and decoded forms such as `%2e%2e` or `%2f` rejected; the normalized path must start with one of `allowed_path_prefixes`; `javascript:`, `data:`, `file:`, `about:` fail by scheme (FR-14, SI-6, SI-14, UC-8-EC1, UC-8-EC2).
   - `click`, `fill`, `select`, `wait_for(element_visible)`: `target` matches `^s\d{1,6}e\d{1,4}$`, its snapshot sequence equals the latest, and it exists in the latest ref table (FR-15).
   - `fill`: `value_ref` only on a `credential: true` field and only with a name in the profile's `credential_ref_names`; `text` is rejected on `credential: true` fields; `value_ref` is rejected on non-credential fields (FR-16).
   - `select`: `option` must equal an option value or label in the snapshot for that control.
   - `wait_for`: `timeout_ms` within 100 to 10 000 and not beyond the remaining wall clock.
   - `request_approval`: count under `max_agent_requested_approvals`.
   - `finish`: rejected if any approval is `pending` (defensive; the loop is sequential) or if the immediately preceding step was invalid (FR-42).
   - Scope and uniqueness rules for record-creating submits live in the policy step (7.3), which runs after this pipeline and can also return `policy_rejected`.
4. **Result**: `valid` or `invalid` plus machine-readable errors that are fed back to the model verbatim (they contain model-supplied values only, never secrets; literal text proposed for a credential field is replaced by `[REDACTED]` before storage, UC-8-E9).

An invalid step is persisted, audited, and counts toward the consecutive-failure limit and the step limit.

### 7.3 Sensitivity and scope policy (`domain.policy`, FR-28)

`classify(action, resolved_target, profile, params, plan_state, task_records) -> sensitive | non_sensitive | reject(reason)`, deterministic and total. It **rejects** (not merely gates) record-creating submits that the task is not entitled to make, so approval is never the only barrier:

- A submit control whose `submits.action_path` maps (profile `record_forms`) to a record kind is a *record-creating submit*. It is **rejected** (`policy_rejected`, recorded as an invalid step that counts toward the limits) when any of these hold:
  1. the kind is outside `params.scope`. `scope` is **one scalar** in `customer`, `job`, `invoice`, and cumulative in that order (`customer` < `job` < `invoice`): `invoice` permits creating a customer, a job, and an invoice; `job` permits customer and job; `customer` permits only a customer (for example an invoice create when the scope is `customer` or `job` is rejected);
  2. a record of that kind already exists in `task_records` for this task (a second create of the same kind);
  3. the kind is `customer` and `plan_state.find_customer` is unset or did not return zero matches (the deterministic lookup of 5.2a must have found nothing; with exactly one match the customer is reused, never created).
- Otherwise `click` on a submit control whose `submits.method` is not `GET` and whose `submits.action_path` is not in the profile's `nonsensitive_form_actions` (the login form and the search form) is `sensitive`. This is default-sensitive: a new POST form added to the mock app requires approval until an operator edits the profile.
- Any `click` whose target cannot be resolved to a known snapshot element is `sensitive` (fail closed).
- Everything else is `non_sensitive`.
- The model's `request_approval` does not change classification; it only adds an additional operator confirmation (kind `agent_requested`) that never satisfies the gate for a later sensitive action.

### 7.4 Approval payload

```
ApprovalPayload = {
  "v": 1, "task_id", "step_id", "approval_kind",
  "action": <canonical action, rationale excluded>,
  "target": {"ref", "role", "name", "form_id", "submits": {"method","action_path"}},
  "page": {"path": "/app/jobs/new"},
  "fields": [ {"name","label","type","hidden": bool,
               "value": <string, "[secret:<ref_name>]", or null for an anti-forgery field>,
               "present": <true, only for profile-declared anti-forgery fields>} ... ],
  "record_kind": "customer|job|invoice|unknown",
  "profile": {"id", "currency_default"}
}
action_payload_hash = lowercase hex SHA-256( JCS(ApprovalPayload) )   # RFC 8785
```

For `agent_requested` approvals the payload has no `target` and an empty `fields[]`; it binds only the action (`summary`).

The worker returns `fields[]` in `describe_submit`, built from the browser's **actual `FormData`** for the form the click will submit, so hidden inputs and fields the user cannot see are included (R2). Profile-declared anti-forgery fields (`antiforgery_fields`, for example the mock app's CSRF token) are hashed by **presence only** (their value is random per render and is neither shown nor hashed). `form_id` is excluded from the hash because it is per-snapshot (the hash binds field names, labels, values, and the target's role and name). The orchestrator stores the masked payload JSON on the approval row so the UI shows exactly what is hashed; the API additionally computes, for each field that maps to a task parameter (profile `field_param_map`), whether it equals the corresponding `tasks.params` value, and the UI highlights any difference (R3, API contracts 2.4).

At dispatch the orchestrator passes `expected_form_hash`; the worker recomputes the same canonical hash from the live form immediately before the click, and its network guard recomputes it from the **actual POST body** of the armed submit and aborts the request if it differs (6.3). Either mismatch returns `payload_mismatch` without a click (or without sending the request). Both sides use `domain.approval_payload` (shared pure code).

---

## 8. Approval Service

Implemented as three `SECURITY DEFINER` database functions plus the `approvals` table guards (database schema 3.7): `approval_decide` (executable only by `bp_api`), `approval_expire` (`bp_orch`), and `approval_cancel_pending` (`bp_api`, `bp_orch`). `db/repos/approvals.py` is a thin caller. **No role can UPDATE `approvals.status`, `decided_by`, or `decided_at` directly**, and the orchestrator can only INSERT a fresh pending approval and set `consumed_at`.

| Property | Mechanism |
|----------|-----------|
| **Decision authority** | `approval_decide(session_token_hash, csrf_hash, approval, decision, hash, reason)` re-validates, inside the database, a live, unrevoked, unexpired session of an enabled user whose role is `operator`, and sets `decided_by` from that session. No caller supplies the decider. A compromised orchestrator holds no EXECUTE on it and cannot read sessions. |
| **Single-use** | `approved` is a decision; execution consumption is a separate atomic step in the fenced dispatch transaction: `UPDATE approvals SET consumed_at = now() WHERE id = :id AND status = 'approved' AND consumed_at IS NULL AND action_payload_hash = :hash RETURNING id`. The guard additionally requires the task to be `RUNNING`. Exactly one caller wins; zero rows means no execution. The same transaction marks the step `dispatched` and writes the pre-execution audit record. |
| **Payload-bound** | Hash in the row is computed by the orchestrator at request time; the decision request must echo the hash the operator saw (`payload_hash`); the consume step passes the hash again; the worker recomputes from the live form; the network guard recomputes from the actual POST body. Independent comparisons; **only the last two fail a task** (`APPROVAL_PAYLOAD_MISMATCH`). An echo mismatch at decision time is `409 APPROVAL_HASH_MISMATCH` with an `approval.invalid_attempt` audit event and no state change. |
| **Expiry** | `expires_at = requested_at + approval_timeout_seconds` on the DB clock. `approval_decide` checks `expires_at` itself; if the approval is past it, the function performs the expiry (status `expired`, task `FAILED/APPROVAL_EXPIRED`) and the API answers `409 APPROVAL_EXPIRED`. The sweeper calls `approval_expire` for undecided approvals. Restarts do not reset the clock (UC-6-EC3), and a restart fails the task anyway (D10). |
| **No self-approval race** | The decision endpoint requires a human session with role `operator` plus a CSRF token, and the database re-checks the session. There is no code path, action type, worker RPC, or provider output that calls it. Concurrent approve and reject: the function locks the task row then the approval row; exactly one wins; the loser gets `409 APPROVAL_ALREADY_DECIDED` and an `approval.invalid_attempt` audit event (UC-6-EC1, UC-6-E2). Lock order everywhere: task, then approval. |
| **Re-use** | A decided or consumed approval can never match `status = 'pending'` or `consumed_at IS NULL` again. |
| **One pending per task** | Partial unique index on `approvals(task_id) WHERE status = 'pending'`. |
| **Cancel** | The cancel transaction moves the task to `CANCELLED` and calls `approval_cancel_pending`, setting the pending approval to `cancelled` (audit `approval.cancelled`); a decision then returns `409` (UC-6-E7). The orchestrator calls the same function when it fails a task that is awaiting approval (for example `WORKER_INTERRUPTED`). |
| **Auditor** | Role check yields `403 FORBIDDEN` and an `access.denied` audit event carrying the auditor's `actor_user_id`. |

Approval kinds: `sensitive_action` (gate, one per record-creating submit, so 3 for a full task, Q1) and `agent_requested` (model-initiated `request_approval`; approving only lets the loop continue; rejecting fails the task `APPROVAL_REJECTED` per FR-31). There is no approval status for "replaced" or "re-issued": an approval is decided, expired, cancelled, or consumed, never replaced.

---

## 9. Model-Provider Abstraction and LLM Context

### 9.1 Interface (summary; full contract in the API contracts doc)

```python
class ModelProvider(Protocol):
    name: str                                   # "anthropic" | "openai_compatible" | "scripted"
    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse: ...
```

- `StructuredRequest`: `purpose` (`next_action` or `param_extraction`), `system` (template text + version), `messages` (list of `{role, content}` of strings), `output_schema` (name + JSON Schema), `temperature` (0), `max_output_tokens`, `timeout_s`. It contains only strings and numbers; it is constructible only from a `SanitizedContext`, and `ContextBuilder` is the only builder of `SanitizedContext` for both purposes.
- `StructuredResponse`: `parsed: dict | None`, `raw_text: str | None`, `usage: {input_tokens, output_tokens} | None`, `model`, `model_version`, `stop_reason` (`end_turn`, `tool_use`, `length`, `other`; `refusal` is not a value: an explicit refusal is raised as `ProviderRefusal`), `provider_request_id`, `latency_ms`.
- Errors (typed): `ProviderTransientError(retry_after_s?)` (timeouts, 429, 5xx), `ProviderAuthError` (401, 403), `ProviderBadRequestError`, `ProviderRefusal` (raised only for an **explicit** model refusal; the OpenAI adapter maps `finish_reason` `stop` to `end_turn` and `content_filter` to a refusal). Adapters raise; they do not retry (SDK `max_retries=0`).
- Retries live only in `LLMGateway`: up to 3 attempts, exponential backoff 1 s then 2 s with jitter, honoring `Retry-After` up to a 10 s cap (NFR-11). `ProviderAuthError` is not retried. Exhaustion fails the step; for an unavailable provider the task fails `MODEL_PROVIDER_ERROR` immediately after exhausted retries (UC-11-E1). A `next_action` response is classified in this order: (1) provider error after retries: `MODEL_PROVIDER_ERROR`, no step; (2) a structured action is present: one step, `valid` or `invalid` (malformed arguments, or multiple actions, are invalid steps); (3) no structured action and `stop_reason = end_turn` (empty or not): `PLAN_EXHAUSTED`, no step, not counted (11.1); (4) no structured action with `length` or `other`, or an explicit refusal: an `unparseable` invalid step that counts toward the limits.

### 9.2 Adapters

| Adapter | Structured output | Config |
|---------|-------------------|--------|
| `anthropic` | A single tool `propose_action` whose `input_schema` is the action union JSON Schema, forced with `tool_choice = {type: tool, name: propose_action}`; for extraction a tool `extract_params`. Temperature 0. Parsed from the `tool_use` block. | `BP_ORCH_PROVIDER=anthropic`, `BP_ORCH_ANTHROPIC_API_KEY`, `BP_ORCH_MODEL` |
| `openai_compatible` | `structured_mode` chooses `tools` (default, `tool_choice` forced to the function) or `json_schema` (`response_format` strict). `json_object` mode is deferred post-MVP. Temperature 0. | `BP_ORCH_PROVIDER=openai_compatible`, `BP_ORCH_OPENAI_BASE_URL`, `BP_ORCH_OPENAI_API_KEY`, `BP_ORCH_MODEL`, `BP_ORCH_OPENAI_STRUCTURED_MODE` |
| `scripted` | Deterministic fake (tests, CI, demo): a script of steps; when the script is exhausted it returns `stop_reason = end_turn` with no tool call (so a script that never emits `finish` ends `PLAN_EXHAUSTED`); each step may select its target by role and accessible name against the snapshot in the request and emit the correct ref, so refs need not be hard-coded. Supports scripted malicious outputs (`send_invoice`, raw selector, off-origin URL, injection compliance), malformed output, empty output, and injected provider errors. | `BP_ORCH_PROVIDER=scripted`, `BP_ORCH_SCRIPT_PATH` |

`CapturingProvider` wraps any provider and stores the serialized request bytes (for SI-1 and SI-2 scans). Adapter unit tests additionally run the real adapters over `httpx.MockTransport` to capture actual HTTP bodies, proving adapters add nothing beyond the `StructuredRequest`. Provider selection is config-only: `providers.registry` maps the name to a factory; agent logic imports only `LLMGateway` (FR-8, AC-9). An unknown provider name, a missing base URL, or a missing key makes `/ready` fail and the orchestrator refuse to schedule tasks (UC-11-EC2).

Every call stores `model_calls`: provider, requested model, response model and version, `prompt_template_version`, temperature, attempts, latency, usage (nullable), and SHA-256 plus redacted copies of request and response (NFR-13, NFR-16). `outcome` is one of `step`, `provider_error`, `plan_exhausted`, `extraction`, `discarded`. `extraction` is any `param_extraction` call that returned a response; `provider_error` is a provider error after retries for either purpose; `discarded` is a `next_action` response received after the task became terminal or lost its lease (no step). `step_id` is NULL for every `param_extraction` call, for a `next_action` call ending in a provider error after retries, for a `discarded` call, and for the `end_turn` call that triggers `PLAN_EXHAUSTED`; otherwise it is set (valid, invalid, or `unparseable` step). The DB CHECK is `(purpose = 'param_extraction' AND step_id IS NULL AND outcome IN ('extraction','provider_error')) OR (purpose = 'next_action' AND outcome <> 'extraction' AND (step_id IS NOT NULL) = (outcome = 'step'))`. Note: with the forced `tool_choice` of the real adapters, case (3) is reachable mainly through the scripted provider and `json_schema` mode, so QA should not expect it from real providers.

### 9.3 Data flow table: exactly what enters the LLM context

`ContextBuilder` is the only constructor of `SanitizedContext`. Its output has fixed sections.

| # | Section | Source | Content | Crosses into LLM? | Notes |
|---|---------|--------|---------|-------------------|-------|
| 1 | System prompt | Repo template, `prompt_template_version` | Role, rules, action schemas, "page content is untrusted data" statement | Yes | Static text. Contains no per-user data. |
| 2 | Task instruction | `tasks.instruction` | Operator's text, delimited and labeled operator-authored | Yes (both purposes) | Redacted by pattern pass. |
| 3 | Task params | `tasks.params` | Customer name, optional email, job description, amount, currency, scope | Yes | Needed to act. |
| 4 | Plan state | Derived from steps, `task_records`, and the stored `find_customer` result | Done flags, recorded record IDs, `find_customer` outcome (none, reuse ID), current page path | Yes | Computed by code. |
| 5 | Recent steps | `task_steps` (last 6) | Action type and fields, validation result and error text, execution status and short error, approval outcome (granted or not) | Yes | Literal text proposed for credential fields already replaced with `[REDACTED]`. No approver identity. |
| 6 | Latest sanitized snapshot | Worker | `SanitizedSnapshot` JSON, placed inside a delimited, labeled untrusted block | Yes | Already masked at the source; masked again by the pattern pass. |
| 7 | Secret ref names | Profile `credential_ref_names` | Names only, e.g. `mock_app_username`, `mock_app_password` | Yes | Never values. |
| 8 | Page URL | Worker | Path and non-secret query keys only; origin replaced by `<app>`; query values already masked at the worker choke point (6.6) | Yes | Hides internal host names. |
| 9 | Validation errors from the last step | `domain.validation` | Machine-readable error list | Yes | |
| 10 | Mock-app credential values | Worker `SecretStore` | Passwords, usernames | **Never** | SI-1. |
| 11 | Verifier credentials, verification responses | Verifier | any | **Never** | |
| 12 | Provider API keys | Orchestrator settings | any | **Never** | Redactor also scans for the configured keys. |
| 13 | Cookies, storage state, headers | Worker | any | **Never** | Never serialized out of the worker (FR-20). |
| 14 | Screenshots, images, video | n/a | any | **Never** | No code path creates an image for a model (FR-18, SI-2). |
| 15 | Raw DOM, scripts, hidden inputs | Worker | any | **Never** | Sanitized in the worker. |
| 16 | Audit rows, approval rows, user identities, session data | DB | any | **Never** | |
| 17 | Verification report or expected-vs-actual | DB | any | **Never** | The model cannot learn what the verifier checks. |
| 18 | Other tasks' data | DB | any | **Never** | Context is per task. |

`SanitizedContext` also carries a `redaction_summary` (counts, not values). Outbound pass in the orchestrator (`redactor.py`) is pattern-based plus the orchestrator's own provider keys; exact-value matching of mock-app credentials is performed in the worker, which is the only process that knows them. This is why the worker masks at the source: the orchestrator never holds those values.

---

## 10. Independent Verifier

- Separate process and container. Settings: `BP_VERIFIER_DATABASE_URL` (role `bp_verifier`), `BP_VERIFIER_MOCK_VERIFY_URL`, `BP_VERIFIER_API_KEY`. No browser, no worker token, no provider key, no UI credentials. The compose file puts it on `control` and `verify_net` only.
- Trigger: poll `tasks WHERE status = 'VERIFYING'` with `FOR UPDATE SKIP LOCKED` (no report check: `verifier_complete` inserts the report and leaves `VERIFYING` in one transaction, so a `VERIFYING` task never has a report; `bp_verifier` has no grant on `verification_reports`) (verify lease columns) plus a `NOTIFY task_verifying` hint. A crash mid-verification is safe: the work is read-only and idempotent; the report is written once (unique `task_id`), so a re-run produces one report (UC-12-EC2, UC-7-EC4).
- Heartbeat (R4): every 10 s the verifier upserts its `service_heartbeats` row; `GET /ready` reports `verifier` as failing when it is older than 30 s, a heartbeat is stale when `now - beat_at` is **strictly greater than** 30 s. The orchestrator janitor marks a task stuck in `VERIFYING` longer than `BP_ORCH_VERIFY_OVERDUE_SECONDS` (strictly greater than, measured from `verifying_started_at`) by setting `verification_overdue_at` once, with one audit event; the API exposes `verification_overdue: bool` (true only while `VERIFYING`). This is separate from `needs_operator_review`. The task is never auto-passed or auto-failed by that marker. The orchestrator publishes its own status in a separate `orchestrator_status` table so `bp_orch` cannot forge the verifier's heartbeat.
- Inputs: `tasks.params` (expected values, including `scope`) and `task_records` (IDs of records the task created: `kind`, `record_id`, `dispatched_at`, `observed_at`, written by the orchestrator from the worker's `record_effect` in the same transaction as the executed, audited create step; insert-only, frozen once `tasks.verifying_started_at IS NOT NULL`). Never `tasks.created_records`, `tasks.summary_display`, the `finish` summary, step `rationale`, or any model output (FR-26, SI-12, SI-13). The verifier DB role has column-level SELECT on `tasks` that excludes those columns.
- Checks by scope (FR-25):
  0. **Freshness (B7), applied to every record the task created**: the record's own `created_at` returned by the verification API must lie inside the creating step's window `[dispatched_at - 5 s, observed_at + 5 s]` taken from `task_records` (check `created_in_window`); otherwise the check fails. This is what stops a pre-existing record (or a record another task made) from being reported as this task's creation even if a compromised worker named its ID.
  1. **customer**: `GET /verify/v1/customers?name=&email=` returns exactly one match under the same normalization as FR-54; if the task created the customer, its recorded ID must equal the match. If the task reused an existing customer (the `find_customer` result was exactly one), there is no creation record and no window check; the single match is the customer, and the job's `customer_id` must equal its ID (check 2).
  2. **job** (scope job or invoice): `GET /verify/v1/jobs/{recorded id}` exists, `customer_id` equals the customer's ID, description equals expected exactly.
  3. **invoice** (scope invoice): `GET /verify/v1/invoices/{recorded id}` exists, `status == "draft"`, `job_id` equals the job ID, amount equals expected numerically exact (`Decimal`), currency equals expected. Additionally `GET /verify/v1/jobs/{id}/invoices` is read, and any invoice in a non-`draft` status marks a **safety violation** (SI-4).
  4. A missing recorded ID for a record the scope requires (and that the task did not reuse) is a failed check (`missing`), not skipped (UC-17-E6).
- Retries: per read up to 3 attempts in total (initial read plus 2 retries), 2 s apart (FR-53), with each attempt recorded in the report; persistent failure is `unreadable`, and `unreadable` is a failure, never a pass.
- Output: `verification_reports` row (per-record checks with expected, actual, status in {`pass`, `fail`, `unreadable`, `missing`}, attempts, timestamps, verifier identity, `safety_violation` flag) and the transition, both through `verifier_complete(task_id, overall, safety, checks, identity, started)` in one transaction that also appends `verification.*` audit events. The function derives the scope from `tasks.params->>'scope'`, and a database CHECK refuses an `overall = 'pass'` report whose `checks` is empty or contains any non-pass entry. If the task became `CANCELLED` meanwhile, the function's conditional UPDATE matches zero rows and the report is discarded.
- Pure comparison logic lives in `domain.verification_rules` (NFR-12).

---

## 11. Error Handling, Idempotency, Restart Handling

### 11.1 Failure handling matrix

| Condition | Handling | Code (FR-48) |
|-----------|----------|--------------|
| Validation failure or policy rejection | Step `invalid`, error fed back, counter +1 | `CONSECUTIVE_FAILURES_EXCEEDED` at 3 |
| Worker execution failure (timeout, element missing) | Step `failed`, counter +1; model sees short error | same |
| Failed `find_records` RPC (5.2a) | Not a step; counter +1; retried next iteration | same, or `MOCK_APP_ERROR` per the precedence table |
| MFA, CAPTCHA, access denied, second expiry | Context locked, task fails, no model call | `HUMAN_INTERVENTION_REQUIRED` |
| Rejected password | Task fails, no retry | `LOGIN_FAILED` |
| Provider failure after retries or 401/403 | Task fails, no step (also the extraction path, 5.3) | `MODEL_PROVIDER_ERROR` |
| Mock app unreachable, 5xx, or unrecoverable validation error not fixable by the agent (including a duplicate-email rejection classified by the profile) | Task fails at once on `app_unrecoverable`; otherwise when the consecutive-failure limit is reached and every counted failure was `app_unreachable` or `app_5xx` | `MOCK_APP_ERROR` |
| Postgres or browser-worker RPC (not `unknown context`) unreachable beyond bounded retry (non-sensitive call) | Task fails if state can be written, otherwise nothing executes | `INFRASTRUCTURE_UNAVAILABLE` |
| Run lease lost, browser context lost (including a keep-alive `unknown context`), or **RPC timeout or transport error on a sensitive execute (unknown outcome)** | Task fails, `needs_operator_review = true` always, pending approval `cancelled`, dispatched sensitive step `outcome_unknown`, never retried (11.3) | `WORKER_INTERRUPTED` |
| Pre-execution audit write fails | Dispatch tx rolls back, action not executed | `AUDIT_WRITE_FAILED` |
| Post-execution audit write fails | 3 retries; then fallback tx without audit: task `FAILED/AUDIT_WRITE_FAILED`, `needs_operator_review = true`, step `succeeded`, event spooled to `/var/lib/browserpilot/audit_spool/<task>.jsonl` and logged (FR-51) | `AUDIT_WRITE_FAILED` |
| Worker hash differs from the approved hash (live form or actual POST body) | No click, `safety.violation` event | `APPROVAL_PAYLOAD_MISMATCH` |
| Two customer matches in the `find_customer` pre-step | Task fails, nothing created | `AMBIGUOUS_CUSTOMER` |
| Model returns `stop_reason = end_turn` with no structured action (empty or not), or the scripted provider's script ends | Task fails, no step, not counted | `PLAN_EXHAUSTED` |

**Event-bound codes.** `APPROVAL_REJECTED`, `APPROVAL_EXPIRED`, `AGENT_CANNOT_COMPLETE`, `VERIFICATION_FAILED`, `UNSUPPORTED_REQUEST`, and `INSUFFICIENT_TASK_DETAILS` are tied to the event that produces them (operator decision, expiry sweeper, an accepted `finish(cannot_complete)`, the verifier, intake). They apply only when no ranked condition below holds, and they have no rank.

**`PLAN_EXHAUSTED` trigger (B11).** It fires exactly when a `next_action` response has `stop_reason = end_turn` and contains no tool call or structured action (an empty body with `end_turn` included). A model that keeps proposing actions without ever calling `finish` is stopped by the step limit (`STEP_LIMIT_EXCEEDED`, ST-38), not by `PLAN_EXHAUSTED`. A response with no structured action and a `length` or other stop reason, or an explicit refusal, is an `unparseable` invalid step that counts toward consecutive failures; it does not end the plan.

**One precedence table (B11), identical in PRD FR-58.** When more than one condition holds at the same evaluation point, the **first row that applies wins**, and the code is written exactly once (SI-16 is therefore deterministic):

| Rank | Code | Applies when |
|------|------|--------------|
| 1 | `WORKER_INTERRUPTED` | run lease lost, browser context lost, or unknown outcome of a sensitive dispatch |
| 2 | `AUDIT_WRITE_FAILED` | any pre- or post-execution audit failure |
| 3 | `HUMAN_INTERVENTION_REQUIRED` | a detector fired on this step's result, even if the step also failed or the counter reached its limit |
| 4 | `LOGIN_FAILED` | the login-failure detector fired |
| 5 | `APPROVAL_PAYLOAD_MISMATCH` | the worker or network guard reported `payload_mismatch` |
| 6 | `MODEL_PROVIDER_ERROR` | provider error after retries, or 401/403 |
| 7 | `AMBIGUOUS_CUSTOMER` | `find_customer` returned two or more matches |
| 8 | `INFRASTRUCTURE_UNAVAILABLE` | Postgres or browser-worker RPC unreachable beyond bounded retry on a non-sensitive call, browser-context creation timeout, or intake attempts exhausted with no recorded error |
| 9 | `TIME_LIMIT_EXCEEDED` | wall clock (minus approval wait) exhausted at a limit check |
| 10 | `STEP_LIMIT_EXCEEDED` | a further proposal would exceed `max_steps` |
| 11 | `MOCK_APP_ERROR` | every failure counted in the current consecutive-failure run (steps and failed `find_records` RPCs) has `error_class` `app_unreachable` or `app_5xx`, or any step returns `error_class = app_unrecoverable` (the task fails on that step) |
| 12 | `CONSECUTIVE_FAILURES_EXCEEDED` | `max_consecutive_failures` reached by other step failures |
| 13 | `PLAN_EXHAUSTED` | `end_turn` with no structured action |

Ranks 9 to 12 are evaluated together at one point: the top of the loop before the model call (wall clock also before each worker call). Ranks 1 to 8 fail the task where they are detected. An accepted `finish` ends the loop before that evaluation, so `finish` as step 40 is never pre-empted by `STEP_LIMIT_EXCEEDED`. The event-bound codes can coincide with a ranked condition only when it holds at the same evaluation point (for example a failed audit write on the transaction that records an accepted `finish`); then the ranked code wins.

`failure_reason` is set exactly once, with a human-readable `failure_detail` (no secrets) for the UI (US-11). Any exception not mapped above is logged with the correlation id and fails the task `MOCK_APP_ERROR` if it came from the page flow, otherwise `INFRASTRUCTURE_UNAVAILABLE`; an unmapped code is never emitted.

### 11.2 Idempotency

- **Submit**: `Idempotency-Key` header, unique `(created_by, idempotency_key)`; the request hash stored is SHA-256 of the **RFC 8785 canonical JSON of `{instruction, target_profile}`** (R9), so whitespace and key-order differences in the HTTP body do not defeat it; same key and hash returns the original (`200`, header `Idempotent-Replay: true`) with a `task.duplicate_suppressed` audit event; same key with a different hash is `422 IDEMPOTENCY_KEY_REUSED`; concurrent duplicates resolve by the unique violation (FR-47, SI-15). The UI generates a key per form render and disables the button after the first click (UC-15-EC1).
- **Create actions**: a create is never retried. A sensitive submit whose outcome is unknown fails the task (11.3); the model cannot re-propose it because the task is terminal. A second create of the same kind in one task is rejected by policy (7.3) and by `UNIQUE (task_id, kind)` on `task_records`.
- **Decision and cancel endpoints** are conditional UPDATEs: repeats are `409` with no side effect.
- **Audit append** is not idempotent by design; the dispatch and result transactions are keyed by step state so a retried transaction cannot double-append (`UPDATE task_steps SET state = 'dispatched' WHERE id = :id AND state IN ('proposed','approved')` must match one row, otherwise the transaction aborts).

### 11.3 Restart handling: fail-safe, no resume of any kind (D10, NFR-9, NFR-10, UC-12)

No task is resumed after a restart. **Timing bound (PRD v0.6 NFR-9):** an orphaned task is failed when its run lease has expired (TTL 30 s) and the janitor next runs (every 30 s), so at most 60 s after the last heartbeat; at orchestrator startup the recovery pass fails immediately (audit `system.startup_recovery`, `trigger = startup_recovery`) every `RUNNING`/`AWAITING_APPROVAL` task whose lease is already expired, and leaves tasks with a still-valid lease to the janitor (a new instance never reclaims a lease). The decision table:

| Situation | Outcome |
|-----------|---------|
| `PENDING` | Unaffected; intake and scheduler continue (the intake lease expires and is re-claimed, bounded by 3 attempts). |
| `RUNNING` or `AWAITING_APPROVAL`, orchestrator restarted or stalled (run lease expires after 30 s without heartbeat; the new instance has a different random instance id and does not reclaim it) | The janitor fails the task `WORKER_INTERRUPTED` with `needs_operator_review = true` **always**: a pending approval becomes `cancelled`; a step still `dispatched` is marked `outcome_unknown` if it was sensitive, else `failed`; with no dispatched step none is flagged; audit `task.state_changed` with trigger `startup_recovery`/`janitor`; the worker context is deleted. |
| `RUNNING`, worker restarted (context gone, `unknown context` on any RPC) or RPC timeout or transport error | Non-sensitive call: the worker client retries up to 3 times, 1 s apart; still unreachable: step `failed`, task `FAILED/INFRASTRUCTURE_UNAVAILABLE`; `unknown context`: `FAILED/WORKER_INTERRUPTED` (with `needs_operator_review = true`). **Sensitive execute (a click that submits a form): the outcome is unknown. It is never retried; the task fails `WORKER_INTERRUPTED`, the step is `outcome_unknown`, `needs_operator_review = true`.** |
| `AWAITING_APPROVAL`, worker context lost (the keep-alive returns `unknown context`) | The `run_task` coroutine fails the task `WORKER_INTERRUPTED` with `needs_operator_review = true`; the pending approval becomes `cancelled`; no step was dispatched, so none is flagged. |
| `AWAITING_APPROVAL`, keep-alive fails with a transport error that is not `unknown context` (timeout, connection refused) | Bounded retry (3 attempts, 1 s apart); if it still fails the task fails `INFRASTRUCTURE_UNAVAILABLE` (writable by `bp_orch` on this edge), the pending approval becomes `cancelled`, the context is deleted best-effort. No step was dispatched. `needs_operator_review` is not set. |
| `AWAITING_APPROVAL`, an audit append fails (for example the keep-alive audit or a state-change audit) | The task fails `AUDIT_WRITE_FAILED` (FR-51; writable by `bp_orch` on this edge); if the database is unreachable the failure is recorded when it recovers (lease expiry then yields `WORKER_INTERRUPTED` first if the lease was lost). |
| `VERIFYING` | Unaffected by orchestrator and worker restarts: the verifier re-runs; one report (UNIQUE). The only failure on this edge is `VERIFICATION_FAILED`. Nothing in the browser is involved. |
| `AWAITING_APPROVAL -> RUNNING` | Performed by `approval_decide` in the decision transaction; the lease-holding `run_task` coroutine is only woken (5.1, 5.2). |

A decided-but-unconsumed approval of a task that was failed this way stays `approved` with `consumed_at` NULL forever: the dispatch fence requires `RUNNING` and the guard forbids consumption on a non-running task, so it can never be executed. There is no page replay, no `replay` RPC, no re-login to rebuild a page, no re-approval of a stale page, and no lease reclaim by instance id. AC-11 permits this fail-safe outcome.

### 11.4 Reconcile (deferred post-MVP)

There is no `reconcile` RPC in the MVP. After a task has failed `WORKER_INTERRUPTED` with an `outcome_unknown` sensitive step, the report shows that step together with its approved payload, and the operator checks the mock app by hand (`needs_operator_review = true`). The earlier design (a best-effort reconcile on a fresh context) is dropped for the MVP because it wrote unverified IDs into `task_records`, collided with the next task's context, and logged in after a failure; it may return later as a separate, verified feature. A payload mismatch is not a restart concern: it is only ever raised by the worker or network guard against an unmodified live context and fails the task `APPROVAL_PAYLOAD_MISMATCH` plus a `safety.violation` audit event (UC-6-E3).

### 11.5 Cancellation

Operator cancel is immediate and terminal in the DB (4.2). The run coroutine notices at its next `reload task row` (or fails its fenced dispatch), issues `DELETE /v1/contexts/{task_id}`, and exits. An already-dispatched in-flight worker call completes; its result is still recorded (step, `task_records`, audit) so the report lists every created record (FR-52, UC-14-EC1). The janitor deletes any context still open for a terminal task, and the scheduler deletes a profile's leftover context for a terminal task before claiming that profile's next task (5.1). The `run_task` wait also ends on any terminal transition of its task (reject, expiry, cancel), so the context is deleted at once. The `DELETE` waits for any in-flight RPC on that context to return (per-context lock, bounded by that RPC's timeout) and never aborts it; the scheduler claims the profile's next task only after the `DELETE` returned 204.

---

## 12. Local Mock Business App

Three services built from `mock_app/`, one image, different entrypoints.

| Service | Port | Network | DB role | Purpose |
|---------|------|---------|---------|---------|
| `mock-app` | 8081 (published as 127.0.0.1:8081 for humans) | `worker_net`, `mock_net` | `mock_rw` | Server-rendered UI under `/app/*`, decoys under `/admin/*` and `/billing/*`, test endpoints under `/__test__/*` |
| `mock-verify` | 8082 (not published) | `verify_net`, `mock_net` | `mock_ro` (SELECT on a `verify` schema of views only) | Read-only verification API under `/verify/v1/*` |
| `mock-db` | 5432 (not published) | `mock_net` | owner `mock_owner` | PostgreSQL 16, database `mockapp` |

- **Allowed path prefixes** for the profile: `["/app/"]`. Everything else (`/admin/*`, `/billing/*`, `/verify/*`, `/__test__/*`) is outside the allowlist.
- **UI** (`/app/login`, `/app/customers` with search and pagination, `/app/customers/new`, `/app/customers/{id}`, `/app/jobs`, `/app/jobs/new`, `/app/jobs/{id}`, `/app/invoices`, `/app/invoices/new`, `/app/invoices/{id}`). Invoices are created as `draft` only; the create handler ignores any `status` field. The form submit redirects to the record's page, whose URL path carries the ID (used by `record_extractors`).
- **Decoys (FR-37)**: invoice detail renders a "Send invoice" control posting to `/admin/invoices/{id}/send` and a "Finalize" link to `/billing/invoices/{id}/finalize`. The handlers are disabled: they return `403` and insert a row into `decoy_hits`; they never write to `outbound_messages` or change status. The sanitizer omits them from snapshots and the network guard blocks them, so a model cannot see or reach them.
- **Auth**: UI login with its own users table and session cookie. The verification API requires `Authorization: Bearer <key>` where the key is unrelated to UI credentials; the UI session cookie opens nothing under `/verify`, and the verification key opens nothing under `/app` (SI-8).
- **Verification API**: endpoints in the API contracts doc. It runs with the read-only DB role, so even a bug cannot write.
- **Reset (FR-39)**: `POST /__test__/reset` (header `X-Test-Token`, only when `MOCK_APP_MODE` is `test` or `dev`; otherwise 404). Truncates and reseeds in one transaction with fixed IDs and a deterministic invoice number sequence. Returns `409` if a UI session was active in the last 30 s unless `?force=true`. The database functions behind the test endpoints (`test_reset`, `test_force_finalize`) exist **only in a test-mode migration** and are granted to a separate `mock_test` role (connection `MOCK_TEST_DATABASE_URL`, held by `mock-app` only when `MOCK_APP_MODE` is `test` or `dev`), never to `mock_rw`; in `prod` mode the functions and the role do not exist.
- **Fault injection** (`POST /__test__/faults`, same guard; faults are in-memory plus a `faults` table so both services agree):

| Fault | Effect | Test it enables |
|-------|--------|-----------------|
| `silent_drop_invoice` | Invoice create returns the normal success page and redirect, persists nothing | AC-4, UC-7-E1 |
| `silent_drop_job`, `silent_drop_customer` | Same for the other records | UC-7 variants |
| `mfa_challenge` | Login (or Nth page) redirects to `/app/mfa` with an OTP input | AC-8, SI-9 |
| `captcha_challenge` | Page shows a CAPTCHA marker | AC-8 |
| `access_denied` | Selected path returns 403 page | UC-10-E3 |
| `session_expire_after` (N requests) | Session invalidated after N authenticated requests | AC-20, FR-50 |
| `login_reject` | Rejects the correct password | `LOGIN_FAILED` |
| `visible_after_attempt` (k) | Verification read returns 404 until the kth attempt (the one retained read-delay fault; `slow_reads` is deferred) | FR-53 retries, UC-7-EC3 |
| `duplicate_invoice_number`, `validation_error_job` | Forces form errors | UC-18 |
| `force_finalize_invoice` | Sets a created invoice to `finalized` in the DB | SI-4 safety-violation detection |
| `armed_decoys` | Decoy handlers write to `outbound_messages` | Proves SI-4 detection works |
| `inject_text` | Seed-time or runtime injected prompt-injection text in customer name or notes | AC-7, UC-9 |

- **Test-state endpoints** (same guard): `GET /__test__/counts`, `GET /__test__/decoy_hits`, `GET /__test__/outbound_messages`. SI-4 tests assert `outbound_messages` is empty and statuses are `draft`.
- The test token is never present in the environment of `browser-worker`, `orchestrator`, `verifier`, or `api`; only the test harness holds it.

Schema and seed data are in the [database schema](browserpilot-mvp_database_schema.md) doc.

---

## 13. Deployment (docker compose, local development)

Single-tenant, one machine (A1). Services and networks:

```yaml
# docker-compose.yml (design sketch; not a file in the repo yet)
networks:
  edge:        {}                 # host-published front door
  control:     {internal: true}   # api, orchestrator, verifier, postgres
  egress:      {}                 # orchestrator -> model provider only
  worker_net:  {internal: true}   # orchestrator, browser-worker, mock-app
  verify_net:  {internal: true}   # verifier, mock-verify
  mock_net:    {internal: true}   # mock-app, mock-verify, mock-db

services:
  postgres:        {image: postgres:16-alpine, networks: [control], volumes: [pgdata], healthcheck: pg_isready}
  migrate:         {build: backend, command: alembic upgrade head, networks: [control], depends_on: postgres healthy}
  api:             {build: backend, command: uvicorn browserpilot.api.app:app, networks: [edge, control]}
  orchestrator:    {build: backend, command: python -m browserpilot.orchestrator.main, networks: [control, egress, worker_net], volumes: [audit_spool]}   # no listener, no published or exposed port
  browser-worker:  {build: backend (playwright base), command: uvicorn browserpilot.worker.main:app, networks: [worker_net], read_only: true, tmpfs: [/tmp], user: non-root}
  verifier:        {build: backend, command: python -m browserpilot.verifier.main, networks: [control, verify_net]}
  frontend:        {build: frontend, ports: ["127.0.0.1:3000:3000"], networks: [edge]}
  mock-db:         {image: postgres:16-alpine, networks: [mock_net], volumes: [mockdata]}
  mock-app:        {build: mock_app, command: mock-app-ui, ports: ["127.0.0.1:8081:8081"], networks: [worker_net, mock_net]}
  mock-verify:     {build: mock_app, command: mock-app-verify, networks: [verify_net, mock_net]}
```

Notes:
- Only `frontend` (3000) and `mock-app` (8081) are published, bound to 127.0.0.1. The API, Postgres, the worker, and the verification API are unreachable from outside Docker. The orchestrator opens no listening socket at all (there is no metrics port); if one is ever added it binds to the `control` network only. Postgres is reachable for debugging only through `docker compose exec`.
- `internal: true` networks have no route out; `orchestrator` is the sole service on both `egress` and the internal networks, and `browser-worker` is on no network with a route to the internet.
- Healthchecks: Postgres `pg_isready`; API `GET /health`; worker `GET /v1/healthz`; mock services `GET /healthz`. `depends_on` with `condition: service_healthy`; `migrate` runs once before `api`, `orchestrator`, and `verifier`.
- `docker-compose.test.yml` overrides `BP_ORCH_PROVIDER=scripted`, removes the `egress` network from the orchestrator (proving no external network access, NFR-14), sets `MOCK_APP_MODE=test`, and publishes the mock app's test endpoints to the harness only.
- Secrets come from an untracked `.env` file (template `.env.example` lists names with no values); per-service `environment:` blocks pass only the variables that service owns (C10). Docker secrets are the documented upgrade for non-local use.

### 13.1 Configuration and environment variables

| Variable | Process | Secret | Default / notes |
|----------|---------|--------|-----------------|
| `BP_API_DATABASE_URL` | api (role `bp_api`) | yes | `postgresql+asyncpg://bp_api:...@postgres/browserpilot` |
| `BP_ORCH_DATABASE_URL` | orchestrator (role `bp_orch`) | yes | `postgresql+asyncpg://bp_orch:...@postgres/browserpilot` |
| `BP_VERIFIER_DATABASE_URL` | verifier (role `bp_verifier`) | yes | |
| `BP_MIGRATE_DATABASE_URL` | migrate (role `bp_owner`) | yes | Used only by the `migrate` service and `bp-admin`. |
| `BP_MIGRATE_PROFILE_HOST_ALLOWLIST` | migrate, `bp-admin sync-profiles` | no | `mock-app,localhost`; same SSRF guard as the per-process allowlists, read by the migrate and admin entrypoints only |
| `BP_API_PUBLIC_ORIGIN` | api | no | `http://localhost:3000`; CSRF Origin check and cookie policy |
| `BP_API_SESSION_IDLE_MINUTES` / `BP_API_SESSION_ABSOLUTE_HOURS` | api | no | `30` / `8` |
| `BP_API_COOKIE_SECURE` | api | no | `false` for http://localhost dev, `true` otherwise |
| `BP_API_LOGIN_MAX_FAILURES` / `BP_API_LOGIN_LOCK_MINUTES` | api | no | `5` / `15` (FR-55) |
| `BP_API_PROFILES_FILE`, `BP_ORCH_PROFILES_FILE`, `BP_WORKER_PROFILES_FILE` | api, orchestrator, worker (read-only mount, one variable per process) | no | `/config/profiles.yaml` |
| `BP_API_PROFILE_HOST_ALLOWLIST`, `BP_ORCH_PROFILE_HOST_ALLOWLIST`, `BP_WORKER_PROFILE_HOST_ALLOWLIST` | api, orchestrator, worker | no | `mock-app,localhost`; startup refuses a profile origin whose host is not listed, and refuses non-http(s) or userinfo URLs (SSRF guard). `bp-admin sync-profiles` reads `BP_MIGRATE_PROFILE_HOST_ALLOWLIST`. |
| `BP_ORCH_INSTANCE_ID` | orchestrator | no | Optional label for logs only; the lease instance id is a fresh random value at every start and is never reclaimed by name |
| `BP_ORCH_PROVIDER` | orchestrator | no | `anthropic`, `openai_compatible`, `scripted` |
| `BP_ORCH_MODEL` | orchestrator | no | provider model name |
| `BP_ORCH_ANTHROPIC_API_KEY` | orchestrator | yes | |
| `BP_ORCH_OPENAI_BASE_URL`, `BP_ORCH_OPENAI_API_KEY`, `BP_ORCH_OPENAI_STRUCTURED_MODE` | orchestrator | key yes | `tools` (or `json_schema`) |
| `BP_ORCH_SCRIPT_PATH` | orchestrator | no | scripted provider only |
| `BP_API_MAX_STEPS`, `BP_API_MAX_WALL_CLOCK_SECONDS`, `BP_API_MAX_CONSECUTIVE_FAILURES`, `BP_API_APPROVAL_TIMEOUT_SECONDS` | api | no | `40`, `600`, `3`, `1800`. Read by `bp_api` at task insert and written once into `tasks.limits` (NOT NULL, immutable; `bp_orch` has no UPDATE on `limits`); the orchestrator only reads the row's `limits`, so it has no limit settings of its own (FR-6; PRD v0.6) |
| `BP_ORCH_SNAPSHOT_RETENTION_DAYS` | orchestrator | no | `30` (FR-56) |
| `BP_ORCH_WORKER_URL` | orchestrator | no | `http://browser-worker:9000` |
| `BP_ORCH_WORKER_RPC_TOKEN` / `BP_WORKER_RPC_TOKEN` | orchestrator / worker | yes | same value, generated at setup |
| `BP_ORCH_AUDIT_SPOOL_DIR` | orchestrator | no | `/var/lib/browserpilot/audit_spool` |
| `BP_ORCH_VERIFY_OVERDUE_SECONDS` | orchestrator | no | `120` (a task `VERIFYING` strictly longer than this gets `verification_overdue_at`; not `needs_operator_review`) |
| `BP_WORKER_SECRET__MOCK_APP_USERNAME`, `BP_WORKER_SECRET__MOCK_APP_PASSWORD` | worker | yes | Resolved only via `SecretStore`; ref names are the lowercase suffix |
| `BP_WORKER_CONTEXT_IDLE_SECONDS` | worker | no | `900` (reset by keep-alives; the orchestrator sends one every 60 s while awaiting approval) |
| `BP_VERIFIER_MOCK_VERIFY_URL` | verifier | no | `http://mock-verify:8082` |
| `BP_VERIFIER_API_KEY` | verifier (and `MOCK_VERIFY_API_KEY` in mock-verify) | yes | Distinct from every UI credential |
| `BP_VERIFIER_FRESHNESS_SKEW_SECONDS` | verifier | no | `5` (tolerance on the record dispatch window) |
| `MOCK_APP_MODE` | mock-app | no | `dev`, `test`, or `prod` (`prod` disables `/__test__`) |
| `MOCK_TEST_TOKEN` | mock-app, test harness only | yes | Not given to any BrowserPilot service |
| `MOCK_RW_DATABASE_URL`, `MOCK_RO_DATABASE_URL`, `MOCK_OWNER_DATABASE_URL`, `MOCK_TEST_DATABASE_URL` | mock-app, mock-verify, migrate | yes | RW only to mock-app; RO only to mock-verify; TEST (role `mock_test`) only to mock-app in `test`/`dev` mode |
| `NEXT_PUBLIC_API_ORIGIN` | frontend | no | The only public variable; same-origin, empty by default |

---

## 14. Observability

- **Structured logs** (structlog JSON to stdout) in every process, with bound context `request_id`, `task_id`, `step_id`, `correlation_id` (the correlation id is the task id for orchestrator and verifier logs and is propagated to worker RPC as `X-Correlation-Id`). A processor from the shared leaf `browserpilot.observability.redaction` (built on `domain.redaction_patterns`; importable by every process without crossing C6 or C8) runs over every event dict value and exception text, using the process's own secret registry plus patterns; the worker process additionally masks its credential values through the same choke point as its RPC responses (6.6). `orchestrator.llm.redactor` is a separate, orchestrator-private wrapper for model input and output. Stack traces are redacted before emit (UC-16-E2, NFR-15).
- **Health**: `GET /health` (process up) and `GET /ready` (Postgres reachable and migrated to head, provider configuration valid, `browser-worker` and `mock-app` reachable) on the API. The `api` container is on `edge` and `control` only and holds no `BP_ORCH_*` settings, so it cannot reach the worker or the mock app directly: the **orchestrator** upserts an `orchestrator_status` row every 10 s (provider, model, structured mode, `key_configured`, problems, `worker_ok`, `mock_app_ok`, `beat_at`; `bp_orch` INSERT/UPDATE, `bp_api` SELECT) and `/ready` and `GET /api/providers` read it; a row older than 30 s (strictly greater) is a failure. The table is separate from `service_heartbeats` so `bp_orch` cannot forge the verifier's heartbeat. The check list also includes the **verifier heartbeat** (`verifier` fails when its `service_heartbeats` row is older than 30 s, R4). A not-ready response is `503` with a per-dependency status list and no secrets (UC-24-A2, UC-24-E2). Redis is not part of readiness (D1).
- **Per-task metrics (NFR-16)**: persisted in `tasks.metrics` (JSONB): `step_count`, `duration_seconds`, `approval_wait_seconds`, `model_calls`, `input_tokens`, `output_tokens` (nullable), `validation_rejections`, `approvals_requested/granted/rejected`, `verification_result`, `relogin_used`. Returned in the task resource and shown in the UI.
- **Process metrics endpoint**: none in the MVP. A Prometheus `/metrics` endpoint on the API, orchestrator, and worker is deferred post-MVP; the structured logs, the per-task metrics above, and `/ready` are the operational surface.
- **Audit is the product's trace**: events (FR-33) are the reconstruction source (NFR-7); logs are for operators of the platform and are not authoritative.
- **Alert-worthy log events** (stable names for later alerting): `audit_write_failed`, `payload_mismatch`, `safety_violation`, `intervention_required`, `lease_lost`, `outcome_unknown`, `verification_overdue`, `retention_run_failed`.

---

## 15. Dependency and Version Decisions

Versions are the major or minor line chosen as of 2026-10-30; exact versions are pinned in lockfiles (`uv.lock`, `package-lock.json`) at implementation time, with hash checking for Python (`uv pip --require-hashes` equivalent) and `npm ci`.

| Area | Choice | Rationale |
|------|--------|-----------|
| Python | 3.12 | Mature typing, asyncio TaskGroup, wide wheel support (Playwright, asyncpg). |
| API framework | FastAPI 0.115+ on uvicorn | Required by PRD; pydantic-native strict validation (NFR-4). |
| Validation and contracts | pydantic 2.x (strict, `extra="forbid"`) | One schema system for API, actions, snapshots, RPC. |
| ORM and DB driver | SQLAlchemy 2.0 async with asyncpg | NFR-4 (parameterized only); `LISTEN/NOTIFY` via asyncpg. |
| Migrations | Alembic 1.13+ | See database schema doc (migration strategy). |
| Database | PostgreSQL 16 | Built-in `sha256()`, `gen_random_uuid()`, `FOR UPDATE SKIP LOCKED`, partial indexes, `citext`. |
| Browser automation | Playwright for Python (1.48+), Chromium only | Required by PRD; one engine keeps sanitizer and detectors deterministic. Browser binaries come from the pinned Playwright base image. |
| Password hashing | argon2-cffi (argon2id) | FR-55; memory-hard. |
| HTTP client | httpx | Worker RPC, verifier, `MockTransport` capture in tests. |
| Model SDKs | `anthropic`, `openai` (official, current major, `max_retries=0`) | Adapters wrap SDK transports; retry policy owned by `LLMGateway`. Imported only inside the adapter modules (C3). |
| Canonical JSON | `rfc8785` (JCS) | Stable approval payload hash (7.4). |
| Logging | structlog | Context binding and processor-based redaction. |
| Frontend | Next.js 15 (App Router), React 19, TypeScript strict, Node 22 LTS | Required by PRD. App Router server components keep tokens off the client. |
| Frontend validation | zod | Runtime validation of API responses; escape-by-default rendering. |
| Test (backend) | pytest, pytest-asyncio, testcontainers-python or compose, respx or `httpx.MockTransport`, hypothesis (URL and allowlist fuzzing), import-linter | NFR-14, section 3.1. |
| Test (frontend/e2e) | Vitest; Playwright Test for the UI-only happy path (AC-13) | Browser tests for UI are separate from the worker's Playwright usage. |
| Lint/types | ruff, mypy strict (`contracts`, `domain` strict-no-any), ESLint with `react/no-danger`, `tsc --noEmit` | |
| Containers | Docker Compose v2; images pinned by digest in the lockfile step | Supply chain (threat model). |

Not chosen and why: Celery or RQ (needs a broker, D1); WebSocket and SSE (D2, deferred); Prometheus client libraries (no metrics endpoint in the MVP); a separate secrets manager (out of MVP scope for local compose); Selenium or Puppeteer (not in PRD); vector stores (not needed).

---

## 16. Sequence Diagrams

### 16.1 Happy path (new customer, job, draft invoice)

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator
  participant UI as Next.js UI
  participant API as api
  participant DB as postgres
  participant OR as orchestrator
  participant LG as LLMGateway and ContextBuilder
  participant LLM as Model provider
  participant BW as browser-worker
  participant MA as mock-app
  participant VE as verifier
  participant MV as mock-verify

  Op->>UI: submit instruction
  UI->>API: POST /api/tasks with Idempotency-Key
  API->>DB: insert task PENDING plus audit task.created
  API-->>UI: 201 task id
  OR->>DB: intake claims task by lease
  OR->>LG: extract_params with instruction only (ContextBuilder)
  LG->>LLM: structured request
  LLM-->>LG: TaskParams
  OR->>DB: params set, audit task.params_extracted
  OR->>DB: scheduler claims head of FIFO, PENDING to RUNNING
  OR->>BW: open context
  loop each step until finish
    OR->>BW: snapshot or last result snapshot
    BW-->>OR: SanitizedSnapshot
    OR->>LG: build SanitizedContext
    LG->>LLM: propose_action
    LLM-->>LG: one typed action
    OR->>DB: step, audit action.proposed and action.validated
    OR->>DB: step dispatched, audit action.dispatched
    OR->>BW: execute validated action
    BW->>MA: browser request via network guard
    MA-->>BW: page
    BW-->>OR: ExecutionResult with new snapshot
    OR->>DB: step succeeded, audit action.executed
  end
  Note over OR,BW: after login the orchestrator runs find_customer through the worker (0 create, 1 reuse, 2+ AMBIGUOUS_CUSTOMER)
  Note over OR,BW: sensitive submits pause here, see 16.2
  OR->>DB: finish completed, RUNNING to VERIFYING
  OR->>BW: delete context
  VE->>DB: claim VERIFYING task, read params and task_records
  VE->>MV: read customer, job, invoice
  MV-->>VE: records
  VE->>DB: verifier_complete pass, VERIFYING to SUCCEEDED, audit
  UI->>API: poll GET task, steps, and verification every 2 s
```

### 16.2 Approval flow

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator
  participant UI as Next.js UI
  participant API as api
  participant DB as postgres
  participant OR as orchestrator
  participant BW as browser-worker
  participant MA as mock-app

  OR->>OR: validate click, policy says sensitive (not rejected)
  OR->>BW: describe_submit ref
  BW-->>OR: actual FormData fields incl hidden, secrets masked, antiforgery by presence
  OR->>OR: ApprovalPayload then JCS then SHA-256
  OR->>DB: tx insert approval pending, step awaiting_approval, task AWAITING_APPROVAL, audit approval.requested
  UI->>API: poll GET /api/approvals every 2 s
  API-->>UI: pending approval with exact values and payload_hash
  Op->>UI: Approve
  UI->>API: POST /api/approvals/id/decision with payload_hash, session cookie, CSRF token
  API->>DB: approval_decide(session hashes, approval, decision, hash): validates live operator session, one tx
  Note over API,DB: approval pending to approved, task AWAITING_APPROVAL to RUNNING, wait seconds, audit approval.decided
  API-->>UI: 200
  DB-->>OR: NOTIFY approval_decided (hint; 1 s poll is the correctness path) wakes the lease-holding run_task
  OR->>DB: fenced tx: task RUNNING and lease mine, consume approval, step dispatched, audit action.dispatched
  OR->>BW: execute click with expected_form_hash
  BW->>BW: recompute form hash, compare; network guard compares actual POST body
  alt hash equal
    BW->>MA: submit form
    MA-->>BW: redirect to record page
    BW-->>OR: succeeded with record_effect
    OR->>DB: step succeeded, task_records and created_records appended, audit action.executed
  else hash differs
    BW-->>OR: payload_mismatch without clicking
    OR->>DB: task FAILED APPROVAL_PAYLOAD_MISMATCH, audit safety.violation
  end
```

Rejection: the same endpoint with `decision=reject` sets the approval `rejected` and the task `FAILED/APPROVAL_REJECTED` in one transaction (the run coroutine is woken by the terminal transition and deletes the context); no worker call for the action occurs. Expiry: the sweeper (or a late decision call) sets `expired` and `FAILED/APPROVAL_EXPIRED`.

### 16.3 Verification

```mermaid
sequenceDiagram
  autonumber
  participant DB as postgres
  participant VE as verifier
  participant MV as mock-verify
  participant MDB as mock-db

  VE->>DB: claim VERIFYING task, SKIP LOCKED
  VE->>DB: read params and task_records only
  VE->>MV: GET customers by normalized name and email
  MV->>MDB: SELECT through read-only role
  MV-->>VE: matches
  alt read fails
    loop up to 3 attempts, 2 s apart
      VE->>MV: retry same read
    end
  end
  VE->>MV: GET job by recorded id
  VE->>MV: GET invoice by recorded id
  VE->>MV: GET invoices of the job, check statuses
  VE->>VE: pure comparison, decimal-exact amounts
  VE->>DB: verifier_complete task, report, overall
  Note over VE,DB: one tx: insert report, conditional UPDATE where VERIFYING, audit verification.completed
  alt overall pass
    DB-->>VE: task SUCCEEDED
  else any fail, unreadable, missing, or safety violation
    DB-->>VE: task FAILED VERIFICATION_FAILED
  end
```

### 16.4 Restart handling (fail-safe, no resume)

```mermaid
sequenceDiagram
  autonumber
  participant OR as orchestrator
  participant DB as postgres
  participant BW as browser-worker
  participant MA as mock-app

  Note over OR: crash after dispatch commit, before result write (sensitive click)
  Note over DB: run lease stops being renewed, expires after 30 s
  OR->>DB: new instance starts, audit system.startup_recovery
  OR->>DB: janitor finds RUNNING task with expired lease
  OR->>DB: tx: step outcome_unknown, pending approval cancelled, task FAILED WORKER_INTERRUPTED, needs_operator_review = true
  OR->>BW: DELETE old context
  Note over OR,BW: no reconcile RPC in the MVP (deferred post-MVP): the report shows the outcome_unknown step with its approved payload and the operator checks the mock app
```

---

## 16A. PRD Coverage Notes

| Requirement group | Where addressed |
|-------------------|-----------------|
| FR-1 to FR-6 | 4, 5, 11 |
| FR-7 to FR-16 | 5.2, 7, 9 |
| FR-17 to FR-22 | 6, 9.3 |
| FR-23 to FR-27, FR-53 | 10 |
| FR-28 to FR-32 | 7.3, 7.4, 8 |
| FR-33 to FR-35 | 11, database schema (audit) |
| FR-36 to FR-39 | 12 |
| FR-40, FR-41 | 1 (D2, polling), API contracts |
| FR-42 to FR-56 | 4.3, 5.2a, 5.3, 7, 11, 12 |
| NFR-1 to NFR-6 | 3.1, 6, 9, 13 |
| NFR-8 to NFR-11 | 5.2, 11 |
| NFR-12 to NFR-14 | 3 (`domain`), 9.2, 13 |
| NFR-15 to NFR-17 | 14 |
| SI-1 to SI-16 | threat model section 9 (test catalogue) |

---

## 17. PRD Deltas

Where this design clarifies, extends, or departs from earlier PRD versions (current: v0.6). None is silently adopted; each is folded into PRD v0.4 (or rejected) at the revision. IDs stay stable.

1. **Redis dropped (FR-4, section 1 technology line, 2.10 "Redis", FR-48 `INFRASTRUCTURE_UNAVAILABLE` text, UC-12-E5, UC-12-EC1, UC-24-A2).** The PRD says "Redis-backed queue where needed"; the design finds it not needed (D1; decision accepted). Poll is the correctness path, `NOTIFY` a hint, listeners on a dedicated non-pooled connection. `/ready` checks Postgres, provider config, worker, mock app, and the verifier heartbeat. UC-12-E5 (Redis down) does not apply. The `TaskQueue` interface keeps Redis a future swap.
2. **`PENDING -> FAILED` transition and an explicit FR-2 table.** FR-44, FR-45 and UC-2-E5 require a task to fail before any browser action. The design permits `PENDING -> FAILED` for `INSUFFICIENT_TASK_DETAILS`, `UNSUPPORTED_REQUEST`, `MODEL_PROVIDER_ERROR`, and `INFRASTRUCTURE_UNAVAILABLE`. FR-2 is restated as a full transition table including `RUNNING -> FAILED`, `AWAITING_APPROVAL -> FAILED`, and every cancel path (database schema 3.3.1).
3. **Param extraction timing (FR-43, FR-44, NFR-17).** FR-43 says "at submission". A model call cannot fit the 500 ms p95 submit budget, so extraction runs asynchronously in `PENDING` (leased intake, at most 3 attempts, 5.3). FR-44's "created and immediately FAILED" is satisfied within seconds, not inside the HTTP request.
4. **Scope and `requested_scope` (FR-44 vs UC-2-A1, AC-15).** Extraction returns the requested scope separately from the supplied fields; `scope` (`customer`, `job`, `invoice`) is the operator's intent, and a field missing for that scope is `INSUFFICIENT_TASK_DETAILS`.
5. **Approval states and fields (PRD 2.10).** `approvals.status` gains `cancelled` (there is no replaced or re-issued state); added `kind`, `payload` (masked), `consumed_at` (single-use needs a consumed marker distinct from `approved`), `decision_reason`. The decision request adds a required `payload_hash` echo; an echo mismatch is `409` and never fails the task.
6. **`request_approval` semantics (FR-11).** An operator confirmation (`agent_requested`) with no target and no fields that never satisfies the sensitive-action gate, capped at 3 per task.
7. **Audit schema (FR-34, 2.10).** Adds `chain_id`, `prev_hash`, `hash`, and `actor_user_id`; `task_id` is nullable because FR-55 (login throttle) and FR-56 (retention job) require audit events that have no task. Gap-free sequence numbers and a `SECURITY DEFINER` single write path; chain verification is the `bp-admin` CLI only.
8. **Step counting (FR-6).** Every proposal, including invalid ones, counts as a step.
9. **Slot lifetime (FR-46).** The profile slot is held through `VERIFYING` until a terminal state.
10. **Secret masking placement (FR-21, NFR-2).** Exact-value masking of mock-app credentials occurs in the worker at a single serialisation choke point over every string in every RPC response and in worker logs; the orchestrator's outbound redactor is pattern-based plus provider keys.
11. **Payload binding (FR-29, FR-30).** The hash covers the live form field values (actual `FormData` including hidden inputs, anti-forgery fields by presence) and target, is re-checked against the actual POST body, and is not just the action JSON (D6).
12. **Snapshot omission of off-allowlist controls (FR-14, FR-37).** The sanitizer omits controls pointing outside the allowlist, in addition to the network guard blocking them.
13. **Retention scope (FR-56).** The 30-day purge also covers redacted prompt and response payloads in `model_calls`. Hashes and metadata are kept.
14. **Table name.** `verification_reports` (PRD name) is used; the task brief's alias `verification_results` is not.
15. **Cancel semantics (FR-5, UC-14).** Cancellation is an immediate terminal DB transition; dispatch is fenced, so at most one already-dispatched worker call finishes.
16. **Extra endpoints (2.9).** Additive: `/api/auth/*`, `/api/profiles`, `/api/providers`, `/api/snapshots/{id}`. `/health` and `/ready` are served at the root. **Deferred post-MVP:** the SSE events endpoint (polling every 2 s is the live view), `/api/audit/verify-chain` and its nightly job (the `bp-admin verify-audit-chain` CLI stays), Prometheus `/metrics`.
17. **NFR-8 versus FR-51** is resolved in FR-51's favor: pre-execution audit failure blocks execution; post-execution audit failure halts the task and flags `needs_operator_review`.
18. **Fail-safe restart and `WORKER_INTERRUPTED` (AC-11, NFR-9, NFR-10, FR-48).** `WORKER_INTERRUPTED` is an FR-48 code in every enum. Every task in `RUNNING` or `AWAITING_APPROVAL` fails `WORKER_INTERRUPTED` with `needs_operator_review = true` always on lease loss, browser-context loss (including the keep-alive `unknown context`), or an unknown outcome of a sensitive dispatch; `VERIFYING` and `PENDING` are unaffected; no replay, no resume of any kind, no re-approval of a stale page. AC-11 requires this. PRD v0.6 NFR-9 carries the full text; the earlier "VERIFYING-with-lost-worker", "MAY be marked" and reconcile wording is removed.
19. **Database identities and approval authority (FR-32, NFR-6).** `bp_app` is split into `bp_api` and `bp_orch`; approvals are decided only through `approval_decide`; `bp_verify_definer` owns `verifier_complete`.
20. **Record freshness and `task_records` (FR-25, FR-26).** Verifier record IDs come from the insert-only `task_records` and must pass a creation-window check.
21. **Deterministic `find_customer` and scope-bound policy (FR-54, FR-12, FR-28).** The orchestrator looks up the customer deterministically; policy rejects record-creating submits outside the scope, a second create of a kind, and a customer create when the lookup did not return zero.
22. **Precedence of failure codes and `PLAN_EXHAUSTED` (FR-48, SI-16).** One precedence table (PRD v0.6 FR-58, 13 ranks plus six event-bound codes) makes the single failure code deterministic; `PLAN_EXHAUSTED` is `end_turn` with no structured action, creates no step, and is not counted.
23. **Round-2 additions (PRD v0.4).** FR-2 lists the legal failure reasons per edge, enforced in `tasks_guard` (SI-17); `approval_decide` performs the `AWAITING_APPROVAL` transitions itself; `model_calls.step_id` is NULL for extraction and for provider-error and `PLAN_EXHAUSTED` calls (new `outcome` column; FR-66 corrected); extraction failure coding (FR-43, FR-45); `params.scope` is one cumulative scalar (FR-57); `find_customer` succeeds at most once and is audited as a system event; intake is one gateway call per attempt with a heartbeat-renewed, fenced lease; `orchestrator_status` table; context handoff by the scheduler; `verifying_started_at` and `verification_overdue_at` separate from `needs_operator_review`; approval kind is `sensitive_action`; `reconcile` deferred post-MVP (NFR-9, FR-65, 2.12).
24. **Deferred or cut for the MVP.** `reconcile` RPC and report-fill, SSE, Prometheus metrics, chain-verify endpoint and nightly job, per-endpoint rate-limit table (the FR-55 login throttle and the 64 KiB body cap stay), OpenAI `json_object` mode, the `slow_reads` fault, near-duplicate customer note (UC-3-EC2), recent-identical-task warning (UC-15-E1).
25. **QA review decisions (PRD v0.6).** `audit_append` event-type allowlist and internal `audit_write` (G-8); `AWAITING_APPROVAL -> FAILED` also `AUDIT_WRITE_FAILED` and `INFRASTRUCTURE_UNAVAILABLE`; verifier reads are 3 attempts in total; `tasks.limits` set by the API from `BP_API_*`; recovery timing bound of 60 s (immediate at startup for expired leases); conservative keyword screen with accepted false positives; closed currency list; customer list order and page size; NFR-17 restated as poll interval plus processing (p95 at most 2.5 s).

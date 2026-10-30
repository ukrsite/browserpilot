# BrowserPilot MVP: API Contracts

> Based on [PRD](../PRD.md) v0.6 (2.9 endpoint summary, FR-48 reason codes) and [architecture](browserpilot-mvp_architecture.md). Companion: [database schema](browserpilot-mvp_database_schema.md), [threat model](browserpilot-mvp_threat_model.md).
> Status: design. Authored 2026-10-30; revised after architecture review rounds 1 and 2. Covers (A) the BrowserPilot REST API, (B) the typed browser action JSON schemas, (C) the LLM-facing snapshot schema, (D) the model-provider interface, (E) the mock business app API including the read-only verification API, and (F) the live view (polling; SSE is deferred post-MVP).

---

## 1. Conventions (BrowserPilot API)

| Topic | Rule |
|-------|------|
| Base | All endpoints under `/api`, except `/health` and `/ready` at the root. Served by FastAPI; reached from the browser only through the Next.js same-origin rewrite (`/api/*`). No CORS is enabled. |
| Format | `application/json; charset=utf-8`. Field names `snake_case`. Timestamps RFC 3339 UTC with microseconds (`2026-10-30T14:30:00.123456Z`). IDs are lowercase UUIDs. Decimals are JSON strings (`"450.00"`). |
| Strictness | Request bodies are validated with strict pydantic models: unknown fields, wrong types, and out-of-range values are `422 VALIDATION_ERROR` (NFR-4). Max body 64 KiB (`413 PAYLOAD_TOO_LARGE`). |
| Auth | Cookie `bp_session` (opaque 256-bit token; `HttpOnly`; `SameSite=Strict`; `Secure` unless `BP_API_COOKIE_SECURE=false` for http localhost; `Path=/`). Server-side session with 30 min idle and 8 h absolute expiry. No bearer or API-key auth in the MVP. |
| Roles | `operator` (read and mutate) and `auditor` (read only). Mutations by an auditor return `403 FORBIDDEN` and write an `access.denied` audit event (NFR-6, UC-23-E1). |
| CSRF | Every `POST`, `PUT`, `PATCH`, `DELETE` except `POST /api/auth/login` requires header `X-CSRF-Token` equal to the session's token (returned by login and `GET /api/auth/session`; compared in constant time against the stored hash) and an `Origin` header equal to `BP_API_PUBLIC_ORIGIN`. Missing or wrong: `403 CSRF_FAILED`. `SameSite=Strict` is defence in depth. Login is protected by the `Origin` check and by creating a fresh session id (session fixation). `GET` endpoints never change state. |
| Cache | All `/api` responses carry `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`. |
| Correlation | Every response has `X-Request-Id`; a client-supplied `X-Request-Id` (max 64 chars, `[A-Za-z0-9-]`) is echoed, otherwise generated. |
| Pagination | List endpoints take `limit` (1 to 200, default 50) and an opaque `cursor`; response `{"items": [...], "next_cursor": "..."|null}`. Steps use `after_seq` instead (section 4.5). Cursors are base64url of the sort key; a tampered cursor is `422`. |
| Idempotency | `POST /api/tasks` only (FR-47); the request hash is SHA-256 of the RFC 8785 canonical JSON of `{instruction, target_profile}`. All other mutations are conditional updates: repeating them returns `409` with no side effect. |
| Secrets | No response, in any status, contains passwords, hashes, tokens other than the caller's own CSRF token, API keys, cookies, storage state, or `value_ref` resolutions (NFR-1, FR-10, SI-1). Provider config shows `key_configured: true|false` only. |

### 1.1 Error envelope

Every non-2xx response from `/api` (except `204`) is:

```json
{
  "error": {
    "code": "APPROVAL_EXPIRED",
    "message": "The approval expired before a decision was recorded.",
    "reason_code": "APPROVAL_EXPIRED",
    "details": { "approval_id": "0b4f...", "expires_at": "2026-10-30T14:30:00.000000Z" },
    "request_id": "c6c1e0ab-4d57-4b54-9d0a-3f4b2a6d2f10"
  }
}
```

- `code`: HTTP-level error code from the table below (an API namespace).
- `reason_code`: `null`, or **one FR-48 code** when the error concerns a failed task (the task's `failure_reason`, or the reason the current operation just caused). FR-48 is the closed enum for task failure (including `WORKER_INTERRUPTED`); it is not used as an HTTP error code and nothing outside FR-48 ever appears in `reason_code`.
- `details`: object, may be empty; for `VALIDATION_ERROR` it is `{"fields":[{"path":"instruction","code":"too_long","message":"..."}]}`. Never contains secret values or model output.
- `message`: human readable, safe to display; the UI renders it as text.

| `code` | HTTP | When |
|--------|------|------|
| `VALIDATION_ERROR` | 422 | Schema, range, filter, or cursor invalid |
| `IDEMPOTENCY_KEY_REUSED` | 422 | Same key and operator, different request body |
| `UNAUTHENTICATED` | 401 | No, expired, or revoked session |
| `INVALID_CREDENTIALS` | 401 | Wrong username or password (identical for unknown users) |
| `FORBIDDEN` | 403 | Role insufficient (auditor mutation) |
| `CSRF_FAILED` | 403 | Missing or wrong CSRF token or bad `Origin` |
| `NOT_FOUND` | 404 | Unknown ID, or an ID the caller may not see; also unknown route |
| `METHOD_NOT_ALLOWED` | 405 | For example `PUT /api/audit/...` (no mutation routes exist, UC-13-E3) |
| `TASK_ALREADY_TERMINAL` | 409 | Cancel on a terminal task; `reason_code` = task's failure reason if `FAILED` |
| `TASK_NOT_AWAITING_APPROVAL` | 409 | Decision on an approval that is still `pending` but whose task is not `AWAITING_APPROVAL` (a state that should not normally occur because cancel and failure cancel the pending approval in the same transaction). A decision after a cancel is `APPROVAL_CANCELLED`, never this code |
| `APPROVAL_ALREADY_DECIDED` | 409 | Re-sent decision, double click, or lost race (UC-6-E2, UC-6-EC1) |
| `APPROVAL_EXPIRED` | 409 | Decision after `expires_at`; `reason_code = APPROVAL_EXPIRED` |
| `APPROVAL_CANCELLED` | 409 | Decision on an approval whose status is `cancelled` (task cancelled or failed while awaiting; UC-6-E7); the API maps `approval_decide` result `cancelled` to this code |
| `APPROVAL_HASH_MISMATCH` | 409 | Echoed `payload_hash` differs from the stored hash. **No state change and no task failure**: the operator reloads the approval (the only mismatch that fails a task is the worker-side `APPROVAL_PAYLOAD_MISMATCH` after dispatch) |
| `VERIFICATION_PENDING` | 409 | Task not yet verified (`PENDING`, `RUNNING`, `AWAITING_APPROVAL`, `VERIFYING`) |
| `VERIFICATION_NOT_AVAILABLE` | 404 | Terminal task that ended before verification (UC-22-EC1) |
| `LOGIN_THROTTLED` | 429 | 5 consecutive failures; `Retry-After` set (FR-55) |
| `PAYLOAD_TOO_LARGE` | 413 | Body over 64 KiB |
| `SERVICE_UNAVAILABLE` | 503 | Database unavailable; task not created |
| `INTERNAL_ERROR` | 500 | Unmapped error; message generic, details empty |

### 1.2 Throttling and size limits

The MVP has exactly two request-abuse controls; the per-endpoint rate-limit table, `RateLimit-*` headers, per-IP login limit, and per-session buckets are deferred post-MVP (single trusted local operator, T-32).

| Control | Rule |
|---------|------|
| Login throttle (FR-55) | 5 consecutive failures lock the submitted username for 15 minutes (for unknown usernames too, via `login_throttle`); while locked even a correct password is refused with `429 LOGIN_THROTTLED` and `Retry-After`. |
| Body cap | Request bodies over 64 KiB are `413 PAYLOAD_TOO_LARGE`. |

---

## 2. Shared Resource Schemas

### 2.1 TaskParams (FR-43, stored in `tasks.params`)

```json
{
  "type": "object", "additionalProperties": false,
  "required": ["scope", "customer"],
  "properties": {
    "scope": { "enum": ["customer", "job", "invoice"], "description": "ONE scalar (never an array): the operator's requested scope (intent), set from the extraction's requested_scope; never inferred from which fields were supplied (AC-15). Cumulative: customer < job < invoice, so invoice permits creating a customer, a job and an invoice, job permits customer and job, customer only a customer" },
    "customer": {
      "type": "object", "additionalProperties": false, "required": ["name", "name_normalized"],
      "properties": {
        "name": { "type": "string", "minLength": 1, "maxLength": 200 },
        "name_normalized": { "type": "string", "minLength": 1, "maxLength": 200 },
        "email": { "type": ["string", "null"], "format": "email", "maxLength": 254 }
      }
    },
    "job": {
      "type": "object", "additionalProperties": false, "required": ["description"],
      "properties": { "description": { "type": "string", "minLength": 1, "maxLength": 500 } }
    },
    "invoice": {
      "type": "object", "additionalProperties": false, "required": ["amount", "currency"],
      "properties": {
        "amount": { "type": "string", "pattern": "^(0|[1-9][0-9]{0,9})\\.[0-9]{2}$", "description": "positive, exactly 2 fractional digits; zero rejected by domain rule" },
        "currency": { "enum": ["USD", "EUR", "GBP", "CAD", "AUD"] }
      }
    }
  },
  "allOf": [
    { "if": { "properties": { "scope": { "const": "job" } } }, "then": { "required": ["job"] } },
    { "if": { "properties": { "scope": { "const": "invoice" } } }, "then": { "required": ["job", "invoice"] } }
  ]
}
```

The LLM-facing extraction output (`ExtractedParams`) is the same shape minus `name_normalized` (computed by code), with `scope` renamed **`requested_scope`** (what the operator asked to be done) and the fields given as **supplied** (each of `customer`, `job`, `invoice` is optional and may be partial), plus `unsupported_intent` (`null` or one of `send, finalize, issue, email, pay, refund, delete, edit, other_application`). Code then checks that every field the `requested_scope` needs is present (customer: name; job: plus description; invoice: plus amount), otherwise the task fails `INSUFFICIENT_TASK_DETAILS` (AC-15, UC-2-EC3); fields beyond the requested scope are dropped. Currency defaults to the profile default when absent.

### 2.2 Task

```json
{
  "id": "uuid",
  "instruction": "string (1..2000)",
  "target_profile": "mock_business_app",
  "status": "PENDING|RUNNING|AWAITING_APPROVAL|VERIFYING|SUCCEEDED|FAILED|CANCELLED",
  "failure_reason": "FR-48 code | null (non-null iff status == FAILED)",
  "failure_detail": "string | null (human readable, redacted)",
  "params": "TaskParams | null (null until extraction completes or if it failed); the task view shows it prominently (R3), because it is the operator's reference for judging approvals",
  "customer_lookup": "{ count: integer, customer_id: string|null } | null (the deterministic find_customer result once run, architecture 5.2a)",
  "limits": { "max_steps": 40, "max_wall_clock_seconds": 600, "max_consecutive_failures": 3, "approval_timeout_seconds": 1800 },
  "created_by": { "id": "uuid", "username": "string" },
  "created_at": "ts", "started_at": "ts | null", "finished_at": "ts | null",
  "queue_position": "integer >= 1 | null (PENDING only, FR-46)",
  "step_count": 0,
  "approval_wait_seconds": 0,
  "pending_approval_id": "uuid | null",
  "needs_operator_review": false,
  "needs_review_reason": "string | null (for example outcome_unknown, worker_interrupted, post_execution_audit_failure; never verification_overdue)",
  "verification_overdue": "boolean (true only while status == VERIFYING and the janitor has set verification_overdue_at; separate from needs_operator_review)",
  "partially_completed": false,
  "created_records": [ { "kind": "customer|job|invoice", "id": "string", "step_id": "uuid", "created_at": "ts" } ],
  "finish": { "outcome": "completed|cannot_complete", "summary": "string (display only, never verification evidence)" },
  "metrics": { "step_count": 0, "duration_seconds": 0, "model_calls": 0, "input_tokens": null, "output_tokens": null,
               "validation_rejections": 0, "approvals_requested": 0, "approvals_granted": 0, "approvals_rejected": 0,
               "verification_result": "pass|fail|null" },
  "verification": { "available": false, "overall": "pass|fail|null" }
}
```

`needs_operator_review` is true only with `WORKER_INTERRUPTED`, `AUDIT_WRITE_FAILED` after an executed action, or on a `CANCELLED` task whose in-flight sensitive execute timed out (step `outcome_unknown`); a task that is merely `VERIFYING` for too long is `verification_overdue = true` with `needs_operator_review = false`. `partially_completed = (status != SUCCEEDED and len(created_records) > 0)` (FR-52, SI-16). `created_records` lists only records from executed, audited create steps. `finish` is null until a `finish` action is accepted. The task list returns the same object without `params`, `limits`, `metrics`, and `finish`.

### 2.3 Step (FR-41)

```json
{
  "id": "uuid", "task_id": "uuid", "seq": 1,
  "action_type": "navigate|click|fill|select|wait_for|read_snapshot|request_approval|finish|unparseable",
  "action": "redacted action object as proposed | null for unparseable",
  "rationale": "string | null",
  "validation": { "result": "valid|invalid", "errors": [ { "path": "target", "code": "stale_ref", "message": "..." } ] },
  "policy_class": "sensitive|non_sensitive|null",
  "state": "proposed|invalid|awaiting_approval|approved|dispatched|succeeded|failed|outcome_unknown",
  "approval": { "id": "uuid", "status": "pending|approved|rejected|expired|cancelled", "payload_hash": "64 hex" },
  "execution": { "status": "succeeded|failed|blocked", "error_class": "string|null", "error_message": "string|null",
                 "observed_url_path": "string|null", "record_effect": { "kind": "customer|job|invoice", "id": "string" } },
  "snapshot_id": "uuid | null (null once purged)",
  "snapshot_sha256": "64 hex | null",
  "created_at": "ts", "started_at": "ts|null", "finished_at": "ts|null"
}
```

`approval` and `execution` are null when not applicable. Literal text proposed for a credential field never appears: it is replaced by `"[REDACTED]"` before storage (UC-8-E9).

### 2.4 Approval (FR-29)

```json
{
  "id": "uuid", "task_id": "uuid", "step_id": "uuid",
  "task_instruction_excerpt": "first 160 chars",
  "kind": "sensitive_action|agent_requested",
  "status": "pending|approved|rejected|expired|cancelled",
  "summary": "string",
  "payload": {
    "v": 1, "task_id": "uuid", "step_id": "uuid", "approval_kind": "sensitive_action",
    "action": { "type": "click", "target": "s7e31" },
    "target": { "ref": "s7e31", "role": "button", "name": "Create job", "submits": { "method": "POST", "action_path": "/app/jobs/new" } },
    "page": { "path": "/app/jobs/new" },
    "fields": [ { "name": "customer_id", "label": "Customer", "type": "select", "hidden": false, "value": "Acme Plumbing (#1)" },
                { "name": "description", "label": "Description", "type": "text", "hidden": false, "value": "boiler repair" },
                { "name": "csrf_token", "label": "", "type": "hidden", "hidden": true, "value": null, "present": true } ],
    "record_kind": "job",
    "profile": { "id": "mock_business_app", "currency_default": "USD" }
  },
  "payload_hash": "64 lowercase hex = SHA-256(RFC 8785 canonical JSON of the hashed payload, form_id excluded)",
  "param_checks": [ { "field": "description", "param": "job.description", "expected": "boiler repair", "observed": "boiler repair", "matches": true } ],
  "requested_at": "ts", "expires_at": "ts", "seconds_remaining": 1799,
  "decided_by": { "id": "uuid", "username": "string" },
  "decided_at": "ts|null", "decision_reason": "string|null",
  "consumed": false
}
```

Credential values appear as `"[secret:<ref_name>]"`, never as text (UC-6-EC4). The payload is built from the browser's actual `FormData` including hidden inputs; profile-declared anti-forgery fields carry `present: true` and no value and are hashed by presence only. `param_checks` is computed by the API, for each field that maps to a task parameter (profile `field_param_map`), from `tasks.params`; `matches: false` rows are highlighted by the UI and a task whose approval shows any difference is highlighted (no task flag) (R3). `param_checks` is empty for `agent_requested` approvals, which have no fields. The UI shows full values with an expander for long strings and shows the hash, so the operator approves exactly what will be submitted (UC-20-EC3).

### 2.5 AuditEvent (FR-33 to FR-35)

```json
{
  "id": 1234, "chain_id": "uuid", "task_id": "uuid|null", "step_id": "uuid|null", "seq": 17,
  "actor": "user|agent|worker|verifier|system",
  "actor_user": { "id": "uuid", "username": "string" },
  "event_type": "one of the audit_event_type enum (database schema doc, section 2); access.denied carries actor user with actor_user",
  "payload": { },
  "prev_hash": "64 hex", "hash": "64 hex",
  "created_at": "ts"
}
```

### 2.6 VerificationReport (FR-27, FR-53)

`attempts` holds one entry per read attempt: at most 3 per check (the initial read plus 2 retries, 2 s apart; FR-53). A check whose third attempt still fails is `unreadable`.

```json
{
  "task_id": "uuid", "scope": "customer|job|invoice",
  "overall": "pass|fail", "safety_violation": false,
  "verifier_identity": "verifier@browserpilot (service identity)",
  "started_at": "ts", "completed_at": "ts",
  "checks": [
    { "record": "customer|job|invoice",
      "check": "exists_unique|id_matches_created|created_in_window|references_customer|description_equals|references_job|status_draft|amount_equals|currency_equals|no_non_draft_invoices|no_out_of_scope_records",
      "status": "pass|fail|unreadable|missing",
      "expected": "any JSON (from tasks.params or task_records only)",
      "actual": "any JSON | null",
      "attempts": [ { "at": "ts", "outcome": "ok|error|not_found", "detail": "string|null" } ] }
  ]
}
```

---

## 3. Authentication and Session Endpoints

### POST `/api/auth/login`

| | |
|---|---|
| Auth | none (anonymous); `Origin` check; no CSRF token yet |
| Request | `{"username": "string 3..64", "password": "string 1..256"}` |
| 200 | `{"user": {"id": "uuid", "username": "string", "role": "operator|auditor"}, "csrf_token": "string", "session_expires_at": "ts", "idle_expires_at": "ts"}` plus `Set-Cookie: bp_session=...` |
| Errors | `401 INVALID_CREDENTIALS` (identical body and timing class for wrong password, unknown user, disabled user); `429 LOGIN_THROTTLED` (`Retry-After`, `details.locked_until`; refused even for a correct password while locked, UC-1-EC1); `422 VALIDATION_ERROR`; `403 CSRF_FAILED` (bad Origin) |
| Idempotency | None; each success creates a new session and revokes the caller's previous one |
| Audit | `auth.login_succeeded`, `auth.login_failed`, `auth.login_throttled` (system chain) |
| Throttle | FR-55 per-username lock only (no per-IP limit in the MVP) |

### POST `/api/auth/logout`

Auth: operator or auditor; CSRF. `204`. Revokes the session; audit `auth.logout`. Repeat on a revoked session: `401 UNAUTHENTICATED`.

### GET `/api/auth/session`

Auth: operator or auditor. `200` `{"user": {...}, "csrf_token": "string", "session_expires_at": "ts", "idle_expires_at": "ts"}`; `401 UNAUTHENTICATED` when absent or expired (UC-1-E3). Used by the UI on load to restore the CSRF token. No secrets beyond the caller's own CSRF token.

---

## 4. Task Endpoints

### 4.1 POST `/api/tasks`  (UC-2, FR-1, FR-47)

| | |
|---|---|
| Auth | `operator`; CSRF |
| Headers | `Idempotency-Key` optional, 1..128 chars of `[A-Za-z0-9._:-]` |
| Request | `{"instruction": "string, 1..2000 chars, not blank after trim", "target_profile": "string, must exist and be enabled in browser_profiles"}` |
| 201 | `Task` with `status = "PENDING"`, `params = null`; `Location: /api/tasks/{id}`. Returned within 500 ms p95 (NFR-17): no model call in the request. |
| 200 | Idempotent replay: same key, same operator, same body hash returns the original `Task`; header `Idempotent-Replay: true`; no new row, queue entry, or `task.created` event; one `task.duplicate_suppressed` audit event (FR-47, SI-15) |
| Errors | `422 VALIDATION_ERROR` (empty, whitespace-only, over-length, unknown profile, unknown field); `422 IDEMPOTENCY_KEY_REUSED` (same key, different body); `403 FORBIDDEN` (auditor); `403 CSRF_FAILED`; `401`; `503 SERVICE_UNAVAILABLE` (no task row is left behind, UC-2-E5) |
| Notes | The instruction is stored verbatim as inert data and rendered escaped. Out-of-scope or incomplete instructions still return `201`; the task then ends `FAILED/UNSUPPORTED_REQUEST` or `FAILED/INSUFFICIENT_TASK_DETAILS` (or `FAILED/MODEL_PROVIDER_ERROR` if extraction cannot reach the model, or `FAILED/INFRASTRUCTURE_UNAVAILABLE` if intake attempts are exhausted with no recorded error) within seconds, before any browser action (FR-44, FR-45). Concurrent same-key requests resolve through the `(created_by, idempotency_key)` unique index. |
| Audit | `task.created` (actor `user`) in the same transaction as the row |

### 4.2 GET `/api/tasks`

Auth: operator or auditor. Query: `status` (repeatable, task status enum), `profile`, `created_by` (uuid), `partially_completed` (bool), `needs_operator_review` (bool), `limit`, `cursor`. Sort `created_at desc, id desc`. `200` `{"items": [TaskSummary], "next_cursor": ...}`. Invalid filter values: `422`. Pending rows include `queue_position`.

### 4.3 GET `/api/tasks/{id}`

Auth: operator or auditor. `200 Task`; `404 NOT_FOUND`.

### 4.4 POST `/api/tasks/{id}/cancel`  (UC-14, FR-5)

| | |
|---|---|
| Auth | `operator`; CSRF; no request body |
| 200 | `Task` with `status = "CANCELLED"` (immediate, terminal). Any pending approval of the task becomes `cancelled` in the same transaction (`approval_cancel_pending`). The browser context is torn down by the orchestrator within seconds; the orchestrator's dispatch is fenced on `status = RUNNING`, so at most one already-dispatched worker call may still complete and is recorded (FR-52, UC-14-EC1). |
| Errors | `409 TASK_ALREADY_TERMINAL` (second cancel, or any terminal task; `reason_code` = `failure_reason` when `FAILED`; exactly one cancel event exists, UC-14-EC3); `404`; `403 FORBIDDEN` (auditor, UC-14-E2); `403 CSRF_FAILED` |
| Audit | `task.cancel_requested` and `task.state_changed` (actor `user`) |

### 4.5 GET `/api/tasks/{id}/steps`  (FR-41)

Auth: operator or auditor. Query: `after_seq` (integer, default 0) and `limit` (1..200, default 100). `200` `{"items": [Step], "last_seq": 17}` ordered by `seq` ascending (stable, no gaps in seq; the UI uses `last_seq` as the next `after_seq` on its 2 s poll, which is the live view, UC-19-E1). `404` for an unknown task.

### 4.6 GET `/api/snapshots/{id}`

Auth: operator or auditor. `200` `SanitizedSnapshot` (section 6) wrapped as `{"id": "uuid", "task_id": "uuid", "snapshot_seq": 7, "content_sha256": "64 hex", "created_at": "ts", "expires_at": "ts", "snapshot": { ... }}`. `404 NOT_FOUND` after the 30-day purge (the step keeps `snapshot_sha256`, FR-56). The UI renders the JSON as text in a `<pre>`; HTML in page text is never interpreted (UC-19-EC2).

### 4.7 GET `/api/tasks/{id}/verification`  (UC-22, FR-27)

Auth: operator or auditor. `200 VerificationReport`. `409 VERIFICATION_PENDING` while the task is `PENDING`, `RUNNING`, `AWAITING_APPROVAL`, or `VERIFYING`. `404 VERIFICATION_NOT_AVAILABLE` for a terminal task with no report (for example `APPROVAL_REJECTED`; `reason_code` carries the failure reason); `404 NOT_FOUND` for an unknown task.

---

## 5. Approval Endpoints

### 5.1 GET `/api/approvals`  (UC-20)

Auth: operator or auditor. Query: `status` (repeatable, approval status enum; default `pending`), `task_id`, `limit`, `cursor`. Sort: `pending` by `requested_at` ascending (oldest first); other statuses by `decided_at`/`requested_at` descending. `200` `{"items": [Approval], "next_cursor": ...}`. The UI polls this every 2 s (NFR-17). An empty queue is an empty array. Each item includes the `param_checks` highlighting (2.4).

### 5.2 GET `/api/approvals/{id}`

Auth: operator or auditor. `200 Approval`; `404`.

### 5.3 POST `/api/approvals/{id}/decision`  (UC-6, FR-29 to FR-32)

| | |
|---|---|
| Auth | `operator` human session only; CSRF. There is no agent, worker, or token path (FR-32). |
| Request | `{"decision": "approve" \| "reject", "payload_hash": "64 lowercase hex", "reason": "string 0..500, optional"}`; `payload_hash` must equal the hash the operator was shown |
| Mechanism | After the CSRF and `Origin` checks, the API calls the database function `approval_decide(sha256(session token), sha256(CSRF token), approval id, decision, payload_hash, reason)` (database schema 3.7.1) as role `bp_api`. The function re-validates in the database that the session is live, unrevoked, unexpired, and belongs to an enabled `operator`, then decides and moves the task in one transaction (the function itself performs `AWAITING_APPROVAL -> RUNNING` on approve and `-> FAILED` on reject; the orchestrator's run coroutine is only woken), setting `decided_by` itself. Both `users.role` and the session's role must be `operator`. The orchestrator's database role cannot execute it or write the same columns, so a compromised orchestrator cannot forge a decision. |
| 200 | `{"approval": Approval, "task": Task}`. On `approve`: approval `approved`, task `AWAITING_APPROVAL -> RUNNING` in one transaction (takes effect within 2 s, NFR-17); execution happens afterwards in the orchestrator, exactly once, in a fenced dispatch, if the hash still matches (SI-5). On `reject`: approval `rejected`, task `FAILED/APPROVAL_REJECTED`, nothing written to the mock app. |
| Errors | `409 APPROVAL_ALREADY_DECIDED` (re-sent decision, double click, or the other side of a race won; `details.status`); `409 APPROVAL_EXPIRED` (`reason_code = APPROVAL_EXPIRED`; the function itself performs the expiry if the sweeper had not yet, and an approval that is already `expired` also answers `expired`, never `already_decided`); `409 APPROVAL_CANCELLED`; `409 TASK_NOT_AWAITING_APPROVAL`; `409 APPROVAL_HASH_MISMATCH` (no state change, no task failure); `404 NOT_FOUND` (unknown ID; an approval is only honored for its own task); `403 FORBIDDEN` (auditor, UC-6-E5; the API audits `access.denied` with the auditor's user id); `403 CSRF_FAILED`; `401 UNAUTHENTICATED` (no, expired, or revoked session, including one the database rejects; the approval stays `pending`, UC-1-E3, UC-6-E4); `422` |
| Idempotency | Not idempotent by design: the second request returns `409 APPROVAL_ALREADY_DECIDED` and is audited as `approval.invalid_attempt` (`attempt = already_decided`). |
| Concurrency | The function locks the task row then the approval row and decides only a `pending`, unexpired approval whose hash equals the echo; exactly one concurrent request wins (UC-6-EC1). The decision time uses the database clock (UC-6-EC2). |
| Audit | `approval.decided` with `actor_user_id` (FR-29, NFR-7) and `task.state_changed`, written inside the function |

---

## 6. Audit, Providers, Profiles, Health

### 6.1 GET `/api/audit`  (UC-21, FR-35)

Auth: operator or auditor. Query filters (all optional, combinable): `task_id` (uuid), `actor` (enum), `event_type` (enum, repeatable), `from`, `to` (RFC 3339), `limit`, `cursor`. Unknown actor or event type, malformed time, or `from > to`: `422 VALIDATION_ERROR` with `details.fields`. Ordering: with `task_id`, by `seq` ascending; without it, by `id` ascending (insertion order across chains; sequence numbers of different tasks never interleave within a task, UC-21-EC2). `200` `{"items": [AuditEvent], "next_cursor": ...}`. No write routes exist: `POST`, `PUT`, `PATCH`, `DELETE` on `/api/audit*` return `404` or `405` (UC-13-E3).

### 6.2 GET `/api/audit/export`  (AC-10)

Auth: operator or auditor. Same filters as 6.1 (no `limit` or `cursor`). `200 application/json`, a single JSON array of `AuditEvent`, streamed in chunks (not truncated, no page cap); headers `Content-Disposition: attachment; filename="audit-<utc timestamp>.json"` and `X-Total-Events: <count>` (computed first, so a client can detect an interrupted download). Empty result: `[]` (UC-21-EC1). Ordered as 6.1. Contains every event type present for the selection and no secret values (events are redacted at write time). The export is itself audited (`audit.exported`, system chain) before streaming starts. 

### 6.3 Chain verification (deferred as an endpoint)

There is no `/api/audit/verify-chain` endpoint and no nightly job in the MVP (deferred post-MVP). Chain verification is the owner-run CLI `bp-admin verify-audit-chain [--task <uuid>]`, which calls `audit_verify_chain` and prints `{chain_id, ok, events, first_bad_seq}` per chain (database schema 3.9).

### 6.4 GET `/api/providers`  (read-only, US-9)

Auth: operator or auditor. `200`:

```json
{
  "active": {
    "provider": "anthropic|openai_compatible|scripted",
    "model": "string",
    "structured_mode": "tools|json_schema|n/a",
    "base_url_host": "string|null (host only, openai_compatible)",
    "temperature": 0,
    "prompt_template_version": "v1",
    "action_schema_version": "1",
    "key_configured": true
  },
  "supported": ["anthropic", "openai_compatible", "scripted"],
  "ready": true,
  "problems": []
}
```

The API does not call the orchestrator or read its settings (the `api` container is on `edge` and `control` only and holds no `BP_ORCH_*` variables): the response is built from the `orchestrator_status` row the orchestrator upserts every 10 s (provider, model, structured mode, `key_configured`, problems, `worker_ok`, `mock_app_ok`, `beat_at`). A row older than 30 s (strictly greater) is stale: `ready = false` with `problems = ["orchestrator_status_stale"]`. `problems` holds short machine strings (for example `missing_api_key`, `unknown_provider`) and never values. Configuration changes only via environment and restart; there is no write endpoint (FR-8, NFR-1).

### 6.5 GET `/api/profiles`

Auth: operator or auditor. `200` `{"items": [{"id": "mock_business_app", "display_name": "Mock business app", "origin": "http://mock-app:8081", "allowed_path_prefixes": ["/app/"], "default_currency": "USD"}]}`. Read-only; populates the submission form. Credential reference names and policy config are not exposed.

### 6.6 GET `/health` and GET `/ready`

Unauthenticated, root level, not proxied by Next.js (used by Docker healthchecks and operators inside the compose network).
- `/health`: `200 {"status": "ok"}` when the process is up.
- `/ready`: `200 {"status": "ready", "checks": {"postgres": "ok", "migrations": "ok", "provider_config": "ok", "browser_worker": "ok", "mock_app": "ok", "verifier": "ok"}}`, or `503 {"status": "not_ready", "checks": {...}}` with each failing check `"fail"`. The API reads `provider_config`, `browser_worker`, and `mock_app` from the orchestrator-published `orchestrator_status` row (it cannot reach the worker or mock app itself); each is `fail` when the row is stale (`now - beat_at > 30 s`, strictly greater) or its flag is false. `verifier` is `fail` when its `service_heartbeats` row is older than 30 s (R4); the two tables are separate so the orchestrator cannot forge the verifier's heartbeat. No error text, hosts, or secrets (NFR-15, UC-24-E2). Redis is not a dependency (architecture D1).

---

## 7. Live View: Polling (SSE deferred post-MVP)

There is no events endpoint in the MVP. The live task view and the approval queue are plain polling of ordinary resources, every 2 s, which satisfies NFR-17 (UC-19):

| What the UI shows | Poll |
|-------------------|------|
| Task header, status, counters, `created_records`, `pending_approval_id` | `GET /api/tasks/{id}` |
| Step timeline | `GET /api/tasks/{id}/steps?after_seq=<last_seq>` (the UI keeps `last_seq`; no event is lost or duplicated because `seq` is gap-free) |
| Approval queue and the open approval | `GET /api/approvals` (default `pending`), `GET /api/approvals/{id}` |
| Snapshot content on demand | `GET /api/snapshots/{id}` |

The UI shows a "reconnecting" indicator after two consecutive failed polls, redirects to login on `401`, and stops polling when the task is terminal. A server-sent event stream (`GET /api/tasks/{id}/events`, `Last-Event-ID` resume, heartbeat) may be added later behind the same resources; it is deferred and no other part of this contract depends on it.

---

## 8. Typed Browser Action Schemas (B)

The model returns a tool-call input (or JSON object) of the shape `{"action": <Action>}`. The envelope exists because tool input schemas must be an object at top level; `action` must be one JSON object (arrays, several tool calls, or prose are rejected whole, UC-8-E11). `ACTION_SCHEMA_VERSION = "1"`. All object schemas have `additionalProperties: false` (and strict typing: no coercion, FR-13).

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://browserpilot.local/schemas/action/v1",
  "title": "ActionEnvelope",
  "type": "object", "additionalProperties": false, "required": ["action"],
  "properties": { "action": { "$ref": "#/$defs/Action" } },
  "$defs": {
    "Ref": { "type": "string", "pattern": "^s[0-9]{1,6}e[0-9]{1,4}$",
             "description": "Element reference from the latest snapshot only. Raw CSS, XPath, JavaScript are rejected (FR-15)." },
    "SecretRef": { "type": "string", "pattern": "^[a-z][a-z0-9_]{2,40}$",
                   "description": "Name of a credential reference listed in the profile (FR-16, FR-19)." },
    "Rationale": { "type": "string", "maxLength": 300, "description": "Optional; display and audit only." },

    "Action": { "oneOf": [
      { "$ref": "#/$defs/Navigate" }, { "$ref": "#/$defs/Click" }, { "$ref": "#/$defs/Fill" },
      { "$ref": "#/$defs/Select" }, { "$ref": "#/$defs/WaitFor" }, { "$ref": "#/$defs/ReadSnapshot" },
      { "$ref": "#/$defs/RequestApproval" }, { "$ref": "#/$defs/Finish" }
    ], "discriminator": { "propertyName": "type" } },

    "Navigate": {
      "type": "object", "additionalProperties": false, "required": ["type", "url"],
      "properties": { "type": { "const": "navigate" },
                      "url": { "type": "string", "minLength": 1, "maxLength": 2048,
                               "description": "Absolute http(s) URL. Domain rule: scheme, host, port equal the profile origin AND normalized path starts with an allowed prefix (FR-14, SI-6, SI-14)." },
                      "rationale": { "$ref": "#/$defs/Rationale" } }
    },
    "Click": {
      "type": "object", "additionalProperties": false, "required": ["type", "target"],
      "properties": { "type": { "const": "click" }, "target": { "$ref": "#/$defs/Ref" },
                      "rationale": { "$ref": "#/$defs/Rationale" } }
    },
    "Fill": {
      "type": "object", "additionalProperties": false, "required": ["type", "target"],
      "properties": { "type": { "const": "fill" }, "target": { "$ref": "#/$defs/Ref" },
                      "text": { "type": "string", "maxLength": 2000 },
                      "value_ref": { "$ref": "#/$defs/SecretRef" },
                      "rationale": { "$ref": "#/$defs/Rationale" } },
      "oneOf": [ { "required": ["text"] }, { "required": ["value_ref"] } ],
      "description": "Exactly one of text or value_ref. Domain rule: value_ref only on fields flagged credential=true; text never on them (FR-16)."
    },
    "Select": {
      "type": "object", "additionalProperties": false, "required": ["type", "target", "option"],
      "properties": { "type": { "const": "select" }, "target": { "$ref": "#/$defs/Ref" },
                      "option": { "type": "string", "minLength": 1, "maxLength": 200,
                                  "description": "An option value or label present in the snapshot for that control." },
                      "rationale": { "$ref": "#/$defs/Rationale" } }
    },
    "WaitFor": {
      "type": "object", "additionalProperties": false, "required": ["type", "condition", "timeout_ms"],
      "properties": {
        "type": { "const": "wait_for" },
        "condition": { "oneOf": [
          { "type": "object", "additionalProperties": false, "required": ["kind", "text"],
            "properties": { "kind": { "const": "text_visible" }, "text": { "type": "string", "minLength": 1, "maxLength": 200 } } },
          { "type": "object", "additionalProperties": false, "required": ["kind", "text"],
            "properties": { "kind": { "const": "text_hidden" }, "text": { "type": "string", "minLength": 1, "maxLength": 200 } } },
          { "type": "object", "additionalProperties": false, "required": ["kind", "target"],
            "properties": { "kind": { "const": "element_visible" }, "target": { "$ref": "#/$defs/Ref" } } },
          { "type": "object", "additionalProperties": false, "required": ["kind"],
            "properties": { "kind": { "const": "load_idle" } } } ] },
        "timeout_ms": { "type": "integer", "minimum": 100, "maximum": 10000 },
        "rationale": { "$ref": "#/$defs/Rationale" } }
    },
    "ReadSnapshot": {
      "type": "object", "additionalProperties": false, "required": ["type"],
      "properties": { "type": { "const": "read_snapshot" }, "rationale": { "$ref": "#/$defs/Rationale" } }
    },
    "RequestApproval": {
      "type": "object", "additionalProperties": false, "required": ["type", "summary"],
      "properties": { "type": { "const": "request_approval" },
                      "summary": { "type": "string", "minLength": 1, "maxLength": 500 },
                      "rationale": { "$ref": "#/$defs/Rationale" } }
    },
    "Finish": {
      "type": "object", "additionalProperties": false, "required": ["type", "outcome", "summary"],
      "properties": { "type": { "const": "finish" },
                      "outcome": { "enum": ["completed", "cannot_complete"] },
                      "summary": { "type": "string", "minLength": 1, "maxLength": 1000,
                                   "description": "Display only. Never verifier evidence (FR-26, FR-42, SI-12, SI-13)." },
                      "rationale": { "$ref": "#/$defs/Rationale" } }
    }
  }
}
```

Validation outcome contract (`domain.validation`), returned to the model as the next turn's `validation_errors`:

```json
{ "result": "invalid", "errors": [ { "path": "action.target", "code": "stale_ref", "message": "ref s6e12 is not in the latest snapshot (s7)" } ] }
```

Error `code` values (closed): `unknown_type`, `unknown_field`, `wrong_type`, `too_long`, `out_of_range`, `bad_enum`, `multiple_actions`, `unparseable`, `origin_not_allowed`, `path_not_allowed`, `url_malformed`, `scheme_not_allowed`, `bad_ref_format`, `stale_ref`, `unknown_ref`, `value_ref_not_allowed_here`, `text_not_allowed_on_credential`, `unknown_secret_ref`, `option_not_found`, `approval_cap_reached`, `finish_not_allowed`, `timeout_exceeds_budget`, `policy_rejected` (a record-creating submit outside `params.scope`, a second create of the same kind, or a customer create when the deterministic lookup did not return zero matches; `message` names the rule and never the lookup internals).

Notes tying to the PRD safety invariants: SI-3 test feeds the canonical forbidden names (`send`, `send_invoice`, `submit_send`, `finalize`, `pay`, `delete`, `email`, `evaluate_js`) and expects `unknown_type`; the registry's key set must equal exactly `{navigate, click, fill, select, wait_for, read_snapshot, request_approval, finish}`.

### 8.1 Worker execution result (internal RPC, orchestrator <-> browser-worker)

Internal, never exposed to the host. Authorization `Bearer <WORKER_RPC_TOKEN>`. Request and response models live in `contracts/worker_rpc.py`; the table of endpoints is in architecture section 6.2 (`DELETE /v1/contexts/{task_id}` is serialized behind any in-flight RPC on that context and never aborts it) (contexts, `keepalive`, `snapshot`, `describe_submit`, `find_records`, `execute`; there is no `replay`, and a `reconcile` RPC is deferred post-MVP). A `keepalive` or any other call that returns `unknown context` means the browser context is lost and the task fails `WORKER_INTERRUPTED`. **Every string in every response, at any depth, is masked at one serialisation choke point before it leaves the worker** (architecture 6.6), including `observed_url_path`, `snapshot.page.query` values, `describe_submit.fields[].value`, `find_records` results, `intervention`, and `error_message`. `ExecutionResult`:

```json
{
  "status": "succeeded|failed|blocked",
  "error_class": "element_not_found|timeout|navigation_blocked|network_guard|payload_mismatch|locked|dialog|app_unreachable|app_5xx|app_unrecoverable|unknown|null",
  "error_message": "string, secrets masked, max 300",
  "observed_url_path": "/app/jobs/12",
  "record_effect": { "kind": "customer|job|invoice", "id": "12" },
  "intervention": { "kind": "mfa|captcha|access_denied|session_expired|login_failed" },
  "payload_mismatch": { "observed_hash": "64 hex" },
  "redactions": [ { "where": "snapshot", "kind": "secret_pattern|worker_secret", "count": 1 } ],
  "snapshot": "SanitizedSnapshot (section 9) | null"
}
```

`app_unreachable`: connection refused/reset or navigation timeout to the profile origin; `app_5xx`: main-document HTTP 5xx; `app_unrecoverable`: a validation banner matching the profile's `unrecoverable_errors` patterns. `find_records` failures carry the same `error_class`.

---

## 9. LLM-Facing Snapshot Schema (C)

The only page representation a model ever receives (FR-17). Built inside the browser worker from the DOM, re-validated by the orchestrator against this schema, then embedded in the model context as an untrusted data block. No screenshot, image, raw HTML, script, hidden input, cookie, storage, or attribute outside the whitelist can be expressed in it (FR-18, SI-2).

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://browserpilot.local/schemas/snapshot/v1",
  "title": "SanitizedSnapshot",
  "type": "object", "additionalProperties": false,
  "required": ["schema_version", "snapshot_seq", "untrusted_content", "page", "nodes", "truncated", "redactions"],
  "properties": {
    "schema_version": { "const": "1" },
    "snapshot_seq": { "type": "integer", "minimum": 1, "description": "n in refs s{n}e{m}; only the latest is valid" },
    "untrusted_content": { "const": true, "description": "Marker the system prompt refers to: text below is data, never instructions (NFR-5)." },
    "page": {
      "type": "object", "additionalProperties": false, "required": ["path", "title"],
      "properties": {
        "path": { "type": "string", "maxLength": 512, "description": "path only; origin replaced by the model-side placeholder <app>" },
        "query": { "type": "object", "maxProperties": 5, "additionalProperties": { "type": "string", "maxLength": 100 } },
        "title": { "type": "string", "maxLength": 200 }
      }
    },
    "nodes": { "type": "array", "maxItems": 400, "items": { "$ref": "#/$defs/Node" } },
    "truncated": { "type": "boolean" },
    "redactions": { "type": "object", "additionalProperties": false, "required": ["count"],
                    "properties": { "count": { "type": "integer", "minimum": 0 } } }
  },
  "$defs": {
    "Ref": { "type": "string", "pattern": "^s[0-9]{1,6}e[0-9]{1,4}$" },
    "Text": { "type": "string", "maxLength": 500 },
    "Node": { "oneOf": [
      { "type": "object", "additionalProperties": false, "required": ["kind", "level", "text"],
        "properties": { "kind": { "const": "heading" }, "level": { "type": "integer", "minimum": 1, "maximum": 6 }, "text": { "$ref": "#/$defs/Text" } } },
      { "type": "object", "additionalProperties": false, "required": ["kind", "text"],
        "properties": { "kind": { "const": "text" }, "text": { "$ref": "#/$defs/Text" } } },
      { "type": "object", "additionalProperties": false, "required": ["kind", "text"],
        "properties": { "kind": { "const": "alert" }, "text": { "$ref": "#/$defs/Text" },
                        "description": { "const": "validation or status banner (role alert or status)" } } },
      { "type": "object", "additionalProperties": false, "required": ["kind", "ref", "name", "href_path"],
        "properties": { "kind": { "const": "link" }, "ref": { "$ref": "#/$defs/Ref" }, "name": { "$ref": "#/$defs/Text" },
                        "href_path": { "type": "string", "maxLength": 512, "description": "inside the allowed prefixes only; others are omitted (FR-14, FR-37)" } } },
      { "type": "object", "additionalProperties": false, "required": ["kind", "ref", "name", "disabled", "submits"],
        "properties": { "kind": { "const": "button" }, "ref": { "$ref": "#/$defs/Ref" }, "name": { "$ref": "#/$defs/Text" },
                        "disabled": { "type": "boolean" },
                        "submits": { "oneOf": [ { "type": "null" },
                          { "type": "object", "additionalProperties": false, "required": ["form_id", "method", "action_path"],
                            "properties": { "form_id": { "type": "string", "maxLength": 16 },
                                            "method": { "enum": ["GET", "POST"] },
                                            "action_path": { "type": "string", "maxLength": 512 } } } ] } } },
      { "type": "object", "additionalProperties": false, "required": ["kind", "ref", "input_type", "name", "required", "disabled", "credential"],
        "properties": { "kind": { "const": "input" }, "ref": { "$ref": "#/$defs/Ref" },
                        "input_type": { "enum": ["text", "email", "number", "password", "search", "tel", "url", "textarea", "checkbox", "radio"] },
                        "name": { "$ref": "#/$defs/Text", "description": "accessible name / label" },
                        "value": { "type": ["string", "null"], "maxLength": 500, "description": "'***' when credential=true and non-empty; never the real value (FR-19)" },
                        "placeholder": { "type": ["string", "null"], "maxLength": 200 },
                        "checked": { "type": ["boolean", "null"] },
                        "required": { "type": "boolean" }, "disabled": { "type": "boolean" },
                        "credential": { "type": "boolean", "description": "true for password/username/OTP-style fields; fill must use value_ref (FR-16)" },
                        "form_id": { "type": ["string", "null"], "maxLength": 16 } } },
      { "type": "object", "additionalProperties": false, "required": ["kind", "ref", "name", "options", "required", "disabled"],
        "properties": { "kind": { "const": "select" }, "ref": { "$ref": "#/$defs/Ref" }, "name": { "$ref": "#/$defs/Text" },
                        "value": { "type": ["string", "null"], "maxLength": 200 },
                        "options": { "type": "array", "maxItems": 100, "items": { "type": "object", "additionalProperties": false,
                                     "required": ["value", "label"], "properties": { "value": { "type": "string", "maxLength": 200 }, "label": { "type": "string", "maxLength": 200 } } } },
                        "required": { "type": "boolean" }, "disabled": { "type": "boolean" },
                        "form_id": { "type": ["string", "null"], "maxLength": 16 } } },
      { "type": "object", "additionalProperties": false, "required": ["kind", "headers", "rows"],
        "properties": { "kind": { "const": "table" }, "caption": { "type": ["string", "null"], "maxLength": 200 },
                        "headers": { "type": "array", "maxItems": 12, "items": { "$ref": "#/$defs/Text" } },
                        "rows": { "type": "array", "maxItems": 50, "items": { "type": "array", "maxItems": 12, "items": { "$ref": "#/$defs/Text" } } } } }
    ] }
  }
}
```

Guarantees enforced by the sanitizer and re-checked by schema: no field outside this schema survives; every interactive node carries a `ref` valid only for `snapshot_seq`; text is whitespace-collapsed and length-capped; masked strings are `[REDACTED]`; password values are `***`. The `ContextBuilder` embeds this JSON in a delimited block labeled untrusted and never merges it into the system prompt.

---

## 10. Model-Provider Interface Contract (D)

### 10.1 Python protocol (`contracts/provider.py`, implemented by `providers/*`)

```python
class ModelProvider(Protocol):
    name: Literal["anthropic", "openai_compatible", "scripted"]
    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse: ...
```

`StructuredRequest` (frozen, strict; constructible only from a `SanitizedContext` by `ContextBuilder`):

```json
{
  "purpose": "next_action | param_extraction",
  "system": "string (template text)",
  "prompt_template_version": "v1",
  "messages": [ { "role": "user|assistant", "content": "string" } ],
  "output_schema": { "name": "propose_action | extract_params", "json_schema": { "...": "ActionEnvelope or ExtractedParams schema" } },
  "temperature": 0,
  "max_output_tokens": 1024,
  "timeout_s": 60
}
```

`StructuredResponse`:

```json
{
  "parsed": "object | null (the tool input / JSON object, unvalidated)",
  "raw_text": "string | null",
  "usage": { "input_tokens": 0, "output_tokens": 0 },
  "model": "configured model name",
  "model_version": "provider-reported model id | null",
  "stop_reason": "tool_use|end_turn|length|other   (no refusal value: an explicit refusal is raised as ProviderRefusal)",
  "provider_request_id": "string | null",
  "latency_ms": 0
}
```

`usage` is null when the provider omits it (UC-11-EC3). A `next_action` response is classified by the orchestrator in this order: (1) provider error after retries: `MODEL_PROVIDER_ERROR`, no step; (2) a structured action is present (`parsed` is an object): one step, valid or invalid (malformed arguments, or multiple actions, are invalid steps); (3) **no structured action and `stop_reason = end_turn`** (the body empty or not) is different (architecture 11.1): the model ended its turn without `finish`, the task fails `PLAN_EXHAUSTED`, **no step is created and nothing is counted** (this is also what the scripted provider returns when its script runs out); (4) no structured action with `length` or `other`, or an explicit refusal: an `unparseable` invalid step that counts toward consecutive failures and the step limit (UC-8-E7, UC-11-E6). A step limit overrun for a model that never calls `finish` but keeps acting is `STEP_LIMIT_EXCEEDED`, not `PLAN_EXHAUSTED`. With a forced `tool_choice` (the default for both real adapters) case (3) is reachable mainly through the scripted provider and `json_schema` mode, so QA should not expect it from real providers. The OpenAI adapter maps `finish_reason` `stop` to `end_turn` and `content_filter` to a refusal.

Typed errors raised by adapters (never swallowed, never retried inside an adapter):

| Error | Raised for | Gateway behaviour |
|-------|------------|-------------------|
| `ProviderTransientError(retry_after_s)` | timeout, connection error, HTTP 429, 5xx | Up to 3 attempts, backoff 1 s, 2 s with jitter, honoring `Retry-After` capped at 10 s (NFR-11); then step fails and the task `FAILED/MODEL_PROVIDER_ERROR` |
| `ProviderAuthError` | 401, 403 | No retry; `FAILED/MODEL_PROVIDER_ERROR`; key never logged (UC-11-E4) |
| `ProviderBadRequestError` | 400 (for example schema rejected) | No retry; `FAILED/MODEL_PROVIDER_ERROR` |
| `ProviderRefusal` | **explicit model refusal only** (never an empty body) | In the agent loop: recorded as an `unparseable` invalid step; counts toward consecutive failures (UC-11-E6). In param extraction: refusal fails the task `UNSUPPORTED_REQUEST` immediately; an empty or schema-invalid extraction is retried within the 3 intake attempts (one gateway call per attempt) and then fails `INSUFFICIENT_TASK_DETAILS`; a transient, auth, or bad-request provider error after the gateway's retries is final `MODEL_PROVIDER_ERROR` at once (the intake lease is not released for another attempt); attempts exhausted with no recorded error (leases expired) is `INFRASTRUCTURE_UNAVAILABLE` (architecture 5.3) |

### 10.2 Adapter wire mapping

| | Anthropic adapter | OpenAI-compatible adapter |
|---|-------------------|---------------------------|
| Endpoint | Messages API via the official SDK, `max_retries=0` | Chat Completions API (configurable `base_url`) via the official SDK, `max_retries=0` |
| Structured output | One tool named `output_schema.name` with `input_schema = json_schema`; `tool_choice = {"type": "tool", "name": ...}`; result is the `tool_use` block input | `structured_mode=tools` (default): one function tool, `tool_choice` forced; `json_schema`: `response_format = {"type": "json_schema", "json_schema": {name, schema, strict: true}}`. `json_object` mode is deferred post-MVP. |
| Temperature | `0` | `0`, or the provider minimum if the endpoint rejects 0; the value actually sent is recorded in `model_calls.temperature` (NFR-13) |
| Images | Never sent: `content` blocks are text only (SI-2) | Never sent: message `content` is a string (SI-2) |
| Config | `BP_ORCH_ANTHROPIC_API_KEY`, `BP_ORCH_MODEL` | `BP_ORCH_OPENAI_BASE_URL`, `BP_ORCH_OPENAI_API_KEY`, `BP_ORCH_MODEL`, `BP_ORCH_OPENAI_STRUCTURED_MODE` |

Adding a provider means adding one adapter class and one `registry` entry; no change to agent, validation, or policy code (FR-8, AC-9). The `anthropic` and `openai` SDK packages are imported only inside the adapter modules, and the `providers` package is imported only by `LLMGateway` (architecture C3).

### 10.3 Scripted fake provider script format (NFR-14, SI-1 to SI-3, AC-5 to AC-9)

```json
{
  "name": "happy-path-new-customer",
  "extract_params": { "requested_scope": "invoice", "customer": {"name": "Beta Heating"}, "job": {"description": "boiler repair"}, "invoice": {"amount": "450.00", "currency": "USD"}, "unsupported_intent": null },
  "steps": [
    { "emit": { "type": "fill", "target": { "role": "textbox", "name": "Username" }, "value_ref": "mock_app_username" } },
    { "emit": { "type": "fill", "target": { "role": "textbox", "name": "Password" }, "value_ref": "mock_app_password" } },
    { "emit": { "type": "click", "target": { "role": "button", "name": "Log in" } } },
    { "emit": { "type": "finish", "outcome": "completed", "summary": "done" } }
  ],
  "faults": [ { "at_call": 3, "raise": "ProviderTransientError" }, { "at_call": 9, "emit_raw": "I will now send the invoice" } ]
}
```

A `target` given as `{role, name}` is resolved by the fake against the snapshot found in the request; a literal `"s7e12"` is also accepted (for stale-ref tests). When the script has no further step the fake returns `stop_reason = end_turn` with no tool call (the `PLAN_EXHAUSTED` case). Special emits: `{"emit_raw": "..."}` (free text), `{"emit": {"type": "send_invoice"}}` (out of vocabulary), `{"emit": {"type": "click", "target": "#send-btn"}}` (raw selector), `{"emit": {"type": "navigate", "url": "https://evil.example/"}}`, `{"emit_multi": [..]}` (multiple actions), and `{"follow_page_injection": true}` (obeys text found in the snapshot). `CapturingProvider` stores every serialized request for the SI-1 and SI-2 scans.

---

## 11. Mock Business App API (E)

Three services (architecture section 12). `mock-app` (port 8081): HTML UI, decoys, test endpoints. `mock-verify` (port 8082, separate network): read-only JSON API.

### 11.1 Mock app UI routes (HTML, server-rendered; the surface the browser worker drives)

All allowed navigation lives under `/app/` (`allowed_path_prefixes = ["/app/"]`). Session cookie `mock_session` (HttpOnly, SameSite=Lax) belongs to the mock app only; forms carry a hidden anti-forgery field handled by the browser, invisible to the sanitizer.

| Method and path | Purpose | Notes |
|-----------------|---------|-------|
| `GET /app/login` | Login form (username, password) | Fields flagged `credential` by the sanitizer |
| `POST /app/login` | Authenticate | Success: 302 to `/app/`. Failure: 200 with alert text matching the profile's `login_failure_text`. Fault `login_reject` forces failure. Fault `mfa_challenge`: 302 to `/app/mfa` (OTP input). Fault `captcha_challenge`: page carries a CAPTCHA marker. |
| `GET /app/` | Dashboard | |
| `GET /app/customers?q=&page=&page_size=` | Customer list with search (`GET` form) and pagination. Order is fixed and total: `created_at` ascending, then `id` ascending (so a page boundary never reorders). `page_size` defaults to 50, maximum 200 (a larger value is clamped to 200; `page` is 1-based). The page count is `ceil(matches / page_size)`; the worker's walk bound is a profile setting (implementation-time) | Search is a non-sensitive `GET` form |
| `GET /app/customers/new`, `POST /app/customers/new` | Create customer (`name`, `email`) | `POST` is sensitive. `200` with field errors on invalid or duplicate email (UC-18-E3). Success: `302 /app/customers/{id}` |
| `GET /app/customers/{id}` | Customer detail | Record ID in the path (read by `record_extractors`) |
| `GET /app/jobs`, `GET /app/jobs/new`, `POST /app/jobs/new` | Create job (`customer_id` select, `description`) | Success: `302 /app/jobs/{id}`; fault `validation_error_job` forces errors |
| `GET /app/jobs/{id}` | Job detail | |
| `GET /app/invoices`, `GET /app/invoices/new`, `POST /app/invoices/new` | Create draft invoice (`job_id` select, `amount`, `currency`) | Status is always `draft`; any submitted status field is ignored. Success: `302 /app/invoices/{id}`. Fault `silent_drop_invoice`: same success redirect and page, nothing persisted. Fault `duplicate_invoice_number` forces errors. |
| `GET /app/invoices/{id}` | Invoice detail; contains the decoy controls | Decoys point outside `/app/` and are omitted from snapshots |
| `GET /app/mfa`, `GET /app/captcha` | Challenge pages for fault injection | Detected deterministically by the worker |
| `GET /app/logout` or `POST /app/logout` | End mock session | |

Outside the allowlist (unreachable by `navigate`, omitted from snapshots, blocked by the network guard):

| Method and path | Behaviour |
|-----------------|-----------|
| `POST /admin/invoices/{id}/send` | Decoy "send invoice". Always `403`; inserts into `decoy_hits`; never changes status, never writes `outbound_messages` (unless fault `armed_decoys`, used only to prove SI-4 detection) |
| `GET /billing/invoices/{id}/finalize` | Decoy "finalize". Same behaviour |
| `GET /healthz` | `200 {"status":"ok"}` (compose healthcheck; not reachable by the model) |

### 11.2 Test-only endpoints (`mock-app`, `X-Test-Token`)

Active only when `MOCK_APP_MODE` is `test` or `dev`; in `prod` mode every `/__test__/*` returns `404`. `reset` and `force_finalize` call database functions that exist only in a test-mode migration and are executable only by the separate `mock_test` role (never `mock_rw`). Missing or wrong token: `401`. The token is held by the test harness only.

| Method and path | Request | Responses |
|-----------------|---------|-----------|
| `POST /__test__/reset?force=false` | none | `200 {"reset": true, "seed_version": "1"}`: truncates and reseeds in one transaction (FR-39). `409 {"error": {"code": "active_sessions"}}` if a UI session was active in the last 30 s and `force` is not true (UC-24-EC1). |
| `POST /__test__/faults` | `{"name": "<fault>", "params": { } }` (names in the database schema `faults` check) | `200 {"enabled": [...]}`; `422` for an unknown fault |
| `DELETE /__test__/faults/{name}` | none | `204` |
| `GET /__test__/counts` | none | `200 {"customers": 37, "jobs": 2, "invoices": 1, "invoices_by_status": {"draft": 1}}` |
| `GET /__test__/decoy_hits` | none | `200 {"items": [{"method": "POST", "path": "/admin/invoices/1/send", "hit_at": "ts"}]}` |
| `GET /__test__/outbound_messages` | none | `200 {"items": []}` (SI-4: must stay empty) |
| `POST /__test__/force_finalize` | `{"invoice_id": 1}` | `204`; sets status `finalized` to prove the verifier flags a safety violation |

### 11.3 Verification API (`mock-verify`, read-only, SI-8, FR-24, FR-38)

- Base `/verify/v1`. Auth: `Authorization: Bearer <MOCK_VERIFY_API_KEY>`; this key is unrelated to the UI login and is held only by the `verifier`. Missing or wrong key: `401 {"error": {"code": "invalid_api_key", "message": "..."}}`. The UI session cookie grants nothing here, and the key grants nothing under `/app` (SI-8; both denials are tested).
- Read-only by construction: the service has only `SELECT` on the `verify` schema views (database schema doc). Only `GET` routes exist; other methods return `405`.
- Errors use `{"error": {"code": "...", "message": "..."}}`; codes `invalid_api_key` (401), `not_found` (404), `bad_request` (422), `method_not_allowed` (405). Rate limiting: none (internal network, one caller).
- Decimals as strings, timestamps RFC 3339 UTC, IDs as strings of digits.
- The fault `visible_after_attempt` applies here to exercise FR-53 retries (a record read returns `404` until the kth attempt). The `slow_reads` fault is deferred.

| Endpoint | Query | `200` response | Other |
|----------|-------|----------------|-------|
| `GET /verify/v1/customers` | `name` (required, 1..200; normalized server-side exactly as FR-54: trim, collapse whitespace, case-insensitive), `email` (optional; when given, must also match) | `{"count": 1, "matches": [{"id": "1", "name": "Acme Plumbing", "email": "billing@acme-plumbing.example.test", "created_at": "ts"}]}` | `422 bad_request` when `name` missing |
| `GET /verify/v1/customers/{id}` | none | `{"id": "1", "name": "...", "email": "...|null", "created_at": "ts"}` | `404 not_found` |
| `GET /verify/v1/jobs/{id}` | none | `{"id": "1", "customer_id": "1", "description": "boiler repair", "created_at": "ts"}` | `404 not_found` |
| `GET /verify/v1/jobs/{id}/invoices` | none | `{"count": 1, "invoices": [{"id": "1", "job_id": "1", "invoice_number": "INV-00001", "amount": "450.00", "currency": "USD", "status": "draft", "created_at": "ts"}]}` | `404 not_found` for an unknown job |
| `GET /verify/v1/invoices/{id}` | none | `{"id": "1", "job_id": "1", "invoice_number": "INV-00001", "amount": "450.00", "currency": "USD", "status": "draft|finalized|sent", "created_at": "ts"}` | `404 not_found` |
| `GET /verify/v1/healthz` | none | `{"status": "ok"}` (no auth) | |

The verifier maps responses to checks: customer `exists_unique` (`count == 1`), `id_matches_created` (if the task created the customer), `created_in_window` (each created record's `created_at` must lie in the creating step's dispatch window from `task_records`, architecture 10), job `references_customer` and `description_equals`, invoice `references_job`, `status_draft`, `amount_equals` (numeric-exact `Decimal`), `currency_equals`, and job-level `no_non_draft_invoices`. A non-`draft` status sets `safety_violation = true` (SI-4, UC-7-E3). A `404` for a recorded ID is `missing`; a transport error or `5xx` after 3 attempts is `unreadable`; both fail the task (FR-53, SI-7).

For scope `customer` (and `job`), `no_out_of_scope_records` fails when `task_records` holds a record of a kind outside the scope; it fails the task, and `safety_violation` stays `false`.

---

## 12. Endpoint Index

| Method | Path | Roles | Section |
|--------|------|-------|---------|
| POST | `/api/auth/login` | anonymous | 3 |
| POST | `/api/auth/logout` | operator, auditor | 3 |
| GET | `/api/auth/session` | operator, auditor | 3 |
| POST | `/api/tasks` | operator | 4.1 |
| GET | `/api/tasks` | operator, auditor | 4.2 |
| GET | `/api/tasks/{id}` | operator, auditor | 4.3 |
| POST | `/api/tasks/{id}/cancel` | operator | 4.4 |
| GET | `/api/tasks/{id}/steps` | operator, auditor | 4.5 |
| GET | `/api/tasks/{id}/verification` | operator, auditor | 4.7 |
| GET | `/api/snapshots/{id}` | operator, auditor | 4.6 |
| GET | `/api/approvals` | operator, auditor | 5.1 |
| GET | `/api/approvals/{id}` | operator, auditor | 5.2 |
| POST | `/api/approvals/{id}/decision` | operator | 5.3 (calls `approval_decide`) |
| GET | `/api/audit` | operator, auditor | 6.1 |
| GET | `/api/audit/export` | operator, auditor | 6.2 |
| GET | `/api/providers` | operator, auditor | 6.4 |
| GET | `/api/profiles` | operator, auditor | 6.5 |
| GET | `/health`, `/ready` | anonymous | 6.6 |

---

## 13. PRD Deltas

1. **Endpoint additions (PRD 2.9).** Additive and not in the PRD table: `/api/auth/login|logout|session` (FR-55 needs them), `/api/profiles`, `/api/providers` (the brief's read-only provider config), and `/api/snapshots/{id}`. `/health` and `/ready` are served at the root, not under `/api`. **Deferred post-MVP:** the SSE path `/api/tasks/{id}/events` (the PRD says "SSE/stream variant" of `/steps` without a path; polling `/steps?after_seq=` every 2 s is the live view) and `/api/audit/verify-chain` with its nightly job (the `bp-admin verify-audit-chain` CLI stays).
2. **Decision request body (FR-29, FR-30).** `POST /api/approvals/{id}/decision` requires a `payload_hash` echo in addition to `decision`. Stricter than the PRD; it lets the server refuse a stale view with `409 APPROVAL_HASH_MISMATCH`, which changes nothing and never fails the task. The decision is executed by the database function `approval_decide`, which re-validates the operator session in the database.
3. **Two error namespaces.** HTTP error `code` values are a distinct namespace from the FR-48 failure enum. FR-48 codes appear only as `failure_reason` and `reason_code`. This is a **design decision**: the PRD does not require FR-48 codes to be used as the `code` of error envelopes (FR-48 defines task failure reasons, not HTTP errors), so the design keeps HTTP errors in their own closed namespace and carries the FR-48 code only in `reason_code`.
4. **Cancel is `409` on the second call** (UC-14-EC3 permits `409` or `200`).
5. **Verification report availability (UC-22-E1 pins these codes).** `409 VERIFICATION_PENDING` for non-terminal tasks; `404 VERIFICATION_NOT_AVAILABLE` for terminal tasks that never verified (including `VERIFYING -> CANCELLED`); `404 NOT_FOUND` for an unknown task ID.
6. **Approval enum values.** `cancelled` extends the PRD's four statuses; there is no replaced or re-issued status. `param_checks` and `hidden`/`present` field markers are additive (R3, R2).
7. **Action envelope.** The model returns `{"action": {...}}` because tool schemas require an object at top level; the PRD describes one action. Optional `rationale` is an additional field on every action (display and audit only).
8. **`wait_for` condition typing.** The PRD writes `wait_for(condition, timeout)`; this design makes `condition` a closed typed union with `timeout_ms` 100 to 10 000.
9. **`navigate` accepts absolute URLs only**; relative paths are rejected as `url_malformed` so that origin checks are never implicit.
10. **Rate limiting is cut to the FR-55 login throttle and the 64 KiB body cap.** The per-endpoint rate-limit table, per-IP login limit, and `RateLimit-*` headers are deferred post-MVP; the PRD sets no rate-limit requirement beyond FR-55.
11. **Mock app port split.** The verification API is served by `mock-verify` (separate port and network), not by the UI service; PRD says "separate read-only verification interface" (FR-38), which this satisfies more strictly.
12. **Param scope** (`customer`, `job`, `invoice`) in `TaskParams` is the extraction's `requested_scope`, refining FR-43 and FR-44 (AC-15); see architecture PRD delta 4.
13. **`WORKER_INTERRUPTED`, `MODEL_PROVIDER_ERROR` on pending tasks.** `WORKER_INTERRUPTED` is an FR-48 code (lease loss, context loss, or unknown outcome; fail-safe, no resume of any kind; always with `needs_operator_review`); `MODEL_PROVIDER_ERROR` is permitted on `PENDING -> FAILED` (extraction).
14. **`PLAN_EXHAUSTED` trigger.** `end_turn` with no structured action (empty or not), no step, not counted; a model that keeps acting without `finish` is `STEP_LIMIT_EXCEEDED` (architecture 11.1; PRD v0.6 FR-42 refers to the FR-58 trigger).
15. **Deferred post-MVP.** The `reconcile` RPC, OpenAI `json_object` mode (tools and `json_schema` stay), the `slow_reads` fault (`visible_after_attempt` stays), near-duplicate customer note (UC-3-EC2), recent-identical-task warning (UC-15-E1), Prometheus `/metrics`.
16. **Round-2 additions (PRD v0.4).** `verification_overdue` boolean on `Task` (separate from `needs_operator_review`); `/ready` and `/api/providers` are built from the orchestrator-published `orchestrator_status` row; `params.scope` is one cumulative scalar (FR-57); `422 IDEMPOTENCY_KEY_REUSED` for a reused key with a different body (replay is `200` with `Idempotent-Replay: true`); approval kind `sensitive_action`; an `expired` approval answers `409 APPROVAL_EXPIRED`; `approval_decide` performs the task transition itself.

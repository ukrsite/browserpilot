# Product Requirements Document

## Version History

| Version | Date       | Changes |
|---------|------------|---------|
| 0.1     | 2026-10-30 | Initial PRD: product overview (Section 1) and BrowserPilot MVP (Section 2) |
| 0.2     | 2026-10-30 | Section 2 amended (IDs stable; new IDs appended): `finish` action (FR-11, SI-3, FR-42); Q1-Q7 closed as "decided for MVP (revisit)" (2.12); task parameter extraction (FR-43 to FR-45); FR-14 origin plus path allowlist; concurrency and idempotency (FR-46, FR-47); full failure reason-code catalogue (FR-48 to FR-51); partial-completion semantics (FR-52); verifier retries (FR-53); customer matching, auth, retention (FR-54 to FR-56); SI-12 to SI-16; AC-14 to AC-22 |
| 0.3     | 2026-10-30 | Architecture review round 1 folded in (IDs stable; new IDs appended): Redis dropped (Section 1, FR-4, 2.10); FR-2 rewritten as full transition table; async extraction while `PENDING` and `requested_scope` (FR-43, FR-57); FR-48 amended (`WORKER_INTERRUPTED`, `INFRASTRUCTURE_UNAVAILABLE`, `MODEL_PROVIDER_ERROR` on `PENDING`) plus failure-code precedence (FR-58); fail-safe restart semantics, no resume of sensitive work (NFR-9, NFR-10, AC-11); NFR-8 reconciled with FR-51; approval model, `request_approval`, and approval-decision isolation (FR-59 to FR-61); audit hash chain (FR-62); record freshness (FR-63); deterministic customer find and policy rejection (FR-64); worker masking (FR-65); invalid proposals count as steps, profile slot held through `VERIFYING` (FR-66, FR-67); retention extended (FR-56 note, FR-68); deferred post-MVP list (2.12); SI-17 to SI-24; AC-23 to AC-30 |
| 0.4     | 2026-10-30 | Architecture review round 2 folded in (IDs stable): FR-2 per-edge failure reasons, `approval_decide` performs the approve/reject transitions; FR-58 single precedence order plus event-bound codes and `PLAN_EXHAUSTED` trigger; NFR-9 fail-safe restart with no resume, reconcile deferred; FR-42/FR-43/FR-45 extraction and next-action failure coding; FR-57 scalar cumulative `params.scope`; FR-59 approval kind `sensitive_action`; FR-66 nullable `model_calls.step_id`; FR-65 reconcile removed; AC-24; 2.9/2.10/2.12 updated (auth/snapshot/provider/profile endpoints, `login_throttle`, `sessions`, `orchestrator_status`, verification overdue separated from operator review) |
| 0.5     | 2026-10-30 | Architecture review round 3 folded in (IDs stable): FR-48 `MOCK_APP_ERROR` now owns mock-app unreachability/5xx, `INFRASTRUCTURE_UNAVAILABLE` limited to BrowserPilot's own infrastructure, `WORKER_INTERRUPTED` scope and per-step flagging; AC-11, AC-23, SI-20 aligned to the no-resume restart model; FR-66 and 2.10 `model_calls.outcome` extended (`extraction`, `discarded`); 2.10 `needs_operator_review` also covers a cancelled task with an unknown-outcome sensitive step |
| 0.6     | 2026-10-30 | QA review decisions folded in (IDs stable): `audit_append` event-type-to-caller-role allowlist, `approval.*` and `verification.completed` written only inside their definer functions, actor-user rules (FR-62, SI-10); FR-2 `AWAITING_APPROVAL -> FAILED` additionally `AUDIT_WRITE_FAILED` and `INFRASTRUCTURE_UNAVAILABLE` (writable by the orchestrator role); FR-53 verifier reads are 3 attempts in total; SI-3 canonical list of eight forbidden action names; `access.denied` NULL actor only when unauthenticated (FR-62); NFR-17 UI freshness restated (poll interval plus processing, p95 at most 2.5 s; FR-41 aligned); AC-19 uses 25 minutes; FR-6 limits set at insert by the API from `BP_API_*`; NFR-9 recovery timing bound (lease expiry plus janitor at most 60 s; immediate at startup for expired leases); FR-45 conservative keyword screen with accepted false positives; FR-43 closed currency list `USD`, `EUR`, `GBP`, `CAD`, `AUD`; 2.12 cite corrected (NFR-16); AC-22 aligned. Left as implementation-time decisions (owner: planner/implementer): QA gaps G-11, G-17, G-18, G-19, G-20 |
| 0.7     | 2026-11-11 | G-20 closed (IDs stable; new ID appended): NFR-18 ratifies the QA-proposed resource budgets at T3-measured values — TC-N.6 export RSS at 500 MB (superseding the 200 MB working target; streaming recorded as follow-up), N.4/N.5/N.13 at proposed values, measured passing. Follow-up batch: `docs/plans/browserpilot-mvp_followups.md` |
| 0.8     | 2026-11-19 | Added Section 4 (mistral-redesign): presentation-only visual-identity redesign of both UI surfaces to the mistral.ai language, per user-confirmed decisions that SUPERSEDE the conflicting clauses of `.claude/rules/design.md` (the "strict functional monochrome on graphite" and the "12–18 px dense console" typography clauses; the state-color law and the 3px status rail are retained). FR-83 to FR-97, NFR-25 to NFR-30, AC-39 to AC-47. Display-only — no API, schema, state-machine, auth, worker, or orchestrator change. |
| 0.9     | 2026-11-30 | Added Section 5 (ci-first-green): CI/test-infrastructure only. Fix the `pip-audit` gate (FR-98) and the T1 UI vitest job's shallow-clone/base-commit and Python/uv-ordering failures (FR-99 to FR-103); investigate-only findings for the T0 unit and T1 backend jobs (FR-104). NFR-31 to NFR-35, AC-48 to AC-56. No API, schema, UI or backend change. Amended 2026-11-30 (architecture review `docs/plans/ci-first-green_architecture_review.md`, conditions 1-7): T0 root cause corrected and T0 static added as the fifth failing job; pip-audit strictness explicitly changed to "any known vulnerability fails" with a fixed mechanism (FR-98, AC-49); FR-102 reuses setup-python + pip uv; per-test classification and fail-closed re-anchors (FR-100/101/103, AC-50); new FR-105 to FR-106, NFR-36 to NFR-37, AC-57 to AC-61, R6 to R7; NFR-31 permitted-edit list widened; R2/R4 widened, accepted gaps recorded. |

---

## 1. Overview

BrowserPilot is an autonomous, browser-based business administration assistant. It lets small businesses automate repetitive customer, job, and invoice administration inside the browser-based SaaS applications they already use, without requiring those applications to expose an integration API.

A user submits a plain-language task. BrowserPilot plans it, drives a real browser through a constrained vocabulary of typed, validated actions, pauses for human approval before sensitive or irreversible actions, and then independently verifies that the resulting business records were actually saved. Every step is recorded in an audit trail.

Product principles:
1. **Safety before autonomy.** The model proposes; deterministic code validates and executes; humans approve what matters.
2. **Secrets never reach the model.** Credentials, cookies, and browser storage state stay in the browser worker.
3. **Trust but verify.** A task is successful only when an independent read path confirms the records exist.
4. **Draft, never send.** BrowserPilot prepares work; it never sends invoices or messages and never takes payments.
5. **Auditable.** Every decision, action, approval, and verification is reconstructable after the fact.

Technology (product-level): Next.js frontend; Python FastAPI backend; Playwright browser automation; PostgreSQL for task state, audit records, and background-task coordination (no Redis; polling is the correctness path, PostgreSQL `LISTEN/NOTIFY` is only a latency hint); a model-provider abstraction supporting Anthropic and OpenAI-compatible APIs.

---

## 2. BrowserPilot MVP

### 2.1 Feature Description

The MVP proves one end-to-end administration chain against a local mock business application with synthetic data only:

1. Find or create a customer.
2. Create a job linked to that customer.
3. Create a draft invoice linked to that job.
4. Verify that all three records were actually persisted.

The MVP delivers: task submission, an agent loop that proposes typed browser actions, strict action validation, a browser worker that executes actions with injected credentials, an approval gate for sensitive actions, an independent verifier, an append-only audit log, and a web UI to observe and control all of it. It exists to validate the safety architecture (secret isolation, approval gates, independent verification) before any real third-party SaaS is attempted.

### 2.2 Personas

| Persona | Description | Needs |
|---------|-------------|-------|
| Owner-operator (Olivia) | Runs a small trades business; does admin herself | Hand off data entry, review before anything irreversible, trust that records exist |
| Office administrator (Adam) | Part-time admin entering customers, jobs, invoices daily | Submit tasks quickly, watch progress, approve or reject from a queue |
| Auditor / reviewer (Rita) | Owner's accountant or compliance reviewer | Read-only access to what the agent did, who approved it, and verification results |
| Platform developer (Dev) | Builds and tests BrowserPilot | Deterministic runs against the mock app, swappable model providers, observable failures |

### 2.3 Scope

**In scope (MVP)**
- A local mock business application (customers, jobs, draft invoices) with synthetic data, its own login, and a separate read-only verification interface.
- The four workflows above, submitted as a single task or as individual tasks.
- Typed browser action vocabulary: navigate, click, fill, select, wait, read (extract sanitized snapshot), request-approval, and finish (explicit completion signal).
- Approval gate and approval queue.
- Independent verifier and verification report.
- Audit log and live task/step view.
- Model-provider abstraction with Anthropic and OpenAI-compatible adapters.
- Single-tenant local deployment.

**Out of scope (MVP)**
- Any real third-party SaaS application or real customer data.
- Sending, finalizing, issuing, emailing, or messaging anything (invoices, quotes, messages, notifications).
- Payments, refunds, or any money movement.
- MFA, CAPTCHA, or access-control bypass or handling of any kind.
- Deleting or editing existing records (only find, create).
- Multi-tenant, multi-user RBAC beyond a single operator role plus read-only auditor role.
- Mobile UI, scheduled/recurring tasks, parallel multi-browser tasks per user.
- Screenshot-based (vision) model input.
- Fine-tuning or training on task data.

### 2.4 User Stories

- **US-1:** As an office administrator, I want to submit a plain-language task (e.g. "Create a job for Acme Plumbing for boiler repair and a draft invoice for 450.00") so that I do not have to enter the data by hand.
- **US-2:** As an office administrator, I want the agent to find an existing customer before creating one so that I do not get duplicate customers.
- **US-3:** As an owner-operator, I want a job created and linked to the correct customer so that work history is accurate.
- **US-4:** As an owner-operator, I want a draft invoice linked to the job, left as a draft, so that I can review and send it myself.
- **US-5:** As an owner-operator, I want to approve or reject sensitive actions before they run so that the agent cannot do anything irreversible without me.
- **US-6:** As an office administrator, I want to watch the task's steps live so that I can see what the agent is doing and stop it if it goes wrong.
- **US-7:** As an owner-operator, I want an independent confirmation that all three records were saved so that I do not trust the agent's own claim of success.
- **US-8:** As an auditor, I want an immutable log of every action, approval, and verification so that I can reconstruct what happened and who authorized it.
- **US-9:** As a platform developer, I want to switch between Anthropic and an OpenAI-compatible provider via configuration so that I am not locked in to one vendor.
- **US-10:** As an owner-operator, I want assurance that my passwords and session data are never shared with the AI model so that my accounts stay protected.
- **US-11:** As an office administrator, I want a clear failure state with a reason when the agent cannot proceed (e.g. login needs MFA) so that I can handle it manually.

### 2.5 Functional Requirements

**Task lifecycle**
- **FR-1:** The system SHALL accept a task submission containing a natural-language instruction and a target application profile (MVP: the mock business app only), and persist it with status `PENDING`.
- **FR-2:** The task state machine SHALL be exactly the following transition table; any transition not listed is forbidden and SHALL be rejected by deterministic code (NFR-12). Terminal states are `SUCCEEDED`, `FAILED`, `CANCELLED`; no transition out of a terminal state is permitted.

| From | To | Trigger |
|------|----|---------|
| `PENDING` | `RUNNING` | Scheduler starts the head of the profile queue (FR-46) after extraction succeeded |
| `PENDING` | `FAILED` | Only `INSUFFICIENT_TASK_DETAILS`, `UNSUPPORTED_REQUEST`, `MODEL_PROVIDER_ERROR`, or `INFRASTRUCTURE_UNAVAILABLE` during extraction (FR-43 to FR-45, FR-48) |
| `PENDING` | `CANCELLED` | User cancel; removes the task from the queue (FR-5, FR-46) |
| `RUNNING` | `AWAITING_APPROVAL` | A sensitive action or `request_approval` creates a pending approval (FR-29, FR-59) |
| `RUNNING` | `VERIFYING` | `finish(completed)` accepted (FR-42) |
| `RUNNING` | `FAILED` | Any failure code of FR-48 except `VERIFICATION_FAILED`, `APPROVAL_REJECTED`, `APPROVAL_EXPIRED`, `UNSUPPORTED_REQUEST`, `INSUFFICIENT_TASK_DETAILS` |
| `RUNNING` | `CANCELLED` | User cancel; immediate terminal transition, no further browser action starts (FR-5) |
| `AWAITING_APPROVAL` | `RUNNING` | Approval approved (FR-30); performed by the database decision function itself in the decision transaction (NFR-9) |
| `AWAITING_APPROVAL` | `FAILED` | Only `APPROVAL_REJECTED` (performed in the decision transaction), `APPROVAL_EXPIRED`, `WORKER_INTERRUPTED`, `AUDIT_WRITE_FAILED` (an audit write fails while waiting; FR-51), or `INFRASTRUCTURE_UNAVAILABLE` (a keep-alive or transport failure that is not an `unknown context` result persists after a bounded retry). `APPROVAL_REJECTED` and `APPROVAL_EXPIRED` are set only by the database decision functions (`bp_owner`); `AUDIT_WRITE_FAILED` and `INFRASTRUCTURE_UNAVAILABLE` are writable by the orchestrator role (`bp_orch`) |
| `AWAITING_APPROVAL` | `CANCELLED` | User cancel; pending approval becomes `cancelled` (FR-59) |
| `VERIFYING` | `SUCCEEDED` | Verifier reports every required check passed (FR-3) |
| `VERIFYING` | `FAILED` | `VERIFICATION_FAILED` only (orchestrator and worker restarts do not affect `VERIFYING`; the verifier re-runs) |
| `VERIFYING` | `CANCELLED` | User cancel |
- **FR-3:** A task SHALL reach `SUCCEEDED` only from `VERIFYING` and only when the independent verifier reports every required record as verified (see FR-23 to FR-27).
- **FR-4:** The system SHALL execute tasks in a background worker (PostgreSQL-backed queue and leases; no Redis; a scheduler loop polls, and `LISTEN/NOTIFY` on a dedicated non-pooled connection is an optional latency hint only) so that submission returns immediately with a task ID. Parameter extraction (FR-43) also runs asynchronously while the task is `PENDING`.
- **FR-5:** A user SHALL be able to cancel a non-terminal task; cancellation SHALL stop browser execution before the next action and be audited.
- **FR-6:** Each task SHALL enforce configurable limits (default: max 40 steps, max 10 minutes wall clock, max 3 consecutive action failures; set once at task insert by the API from its `BP_API_*` configuration and immutable afterwards) and transition to `FAILED` with a reason code when exceeded (`STEP_LIMIT_EXCEEDED`, `TIME_LIMIT_EXCEEDED`, `CONSECUTIVE_FAILURES_EXCEEDED`; see FR-48). Time spent in `AWAITING_APPROVAL` is excluded from the wall-clock limit (FR-49).

**Agent loop and model abstraction**
- **FR-7:** The agent loop SHALL repeat: build context (task, plan state, sanitized page snapshot, prior step results) -> call model -> parse one proposed action -> validate -> (approval if required) -> execute -> record step.
- **FR-8:** The system SHALL provide a model-provider interface with at least an Anthropic adapter and an OpenAI-compatible adapter (configurable base URL and model name); provider selection SHALL be configuration-only with no change to agent logic.
- **FR-9:** The model SHALL be asked to return a proposed action as structured output matching the typed action schema; free-form text SHALL never be executed.
- **FR-10:** Provider API keys SHALL be held by the backend only and never included in model context, logs, audit records, or UI responses.

**Typed browser actions and validation**
- **FR-11:** The action vocabulary SHALL be a closed, versioned set of typed actions: `navigate(url)`, `click(target)`, `fill(target, value_ref | text)`, `select(target, option)`, `wait_for(condition, timeout)`, `read_snapshot()`, `request_approval(summary)`, and `finish(outcome, summary)` where `outcome` is the closed enum `completed | cannot_complete` (8 actions; semantics in FR-42). No other action type SHALL be accepted.
- **FR-12:** The vocabulary SHALL NOT contain any action for sending, emailing, finalizing, issuing, paying, deleting, or submitting a send/finalize control. The allowlist SHALL be defined by the schema, not by a runtime deny-list.
- **FR-13:** Every proposed action SHALL be validated against a strict schema (unknown fields rejected, types and length limits enforced, enums closed) before execution; invalid proposals SHALL be rejected, recorded as a failed step, and fed back to the model as a validation error, counting toward the consecutive-failure limit.
- **FR-14:** `navigate` SHALL only be permitted to URLs whose origin AND path are on the target application profile's allowlist; the allowlist consists of an origin plus a set of allowed path prefixes. Any other origin, or a path outside the allowed prefixes, SHALL be rejected. Decoy or realism-only send/finalize controls in the mock app live outside the allowed path prefixes (ties to FR-37), so they are unreachable by `navigate`, and `click` targets can only come from snapshots of allowed pages.
- **FR-15:** `click`, `fill`, and `select` targets SHALL be element references issued by the most recent sanitized snapshot (stable IDs, or role plus accessible name); raw CSS/XPath/JavaScript supplied by the model SHALL be rejected.
- **FR-16:** `fill` into any credential field SHALL accept only a named secret reference (`value_ref`), never literal text; resolving the reference SHALL occur in the browser worker (see FR-19).

**Sanitized perception and secret isolation**
- **FR-17:** The only page representation given to the model SHALL be a sanitized DOM/accessibility-tree snapshot: interactive elements, visible text, roles, and labels, with scripts, hidden inputs, password field values, cookies, storage, and attributes matching secret patterns removed or masked.
- **FR-18:** Screenshots SHALL NOT be sent to the model in the MVP.
- **FR-19:** Login credentials for the mock app SHALL be stored outside the model-visible path and injected into the page by the browser worker at execution time. The model SHALL see only the reference name (e.g. `mock_app_password`) and the post-injection snapshot with the value masked.
- **FR-20:** Browser cookies, local/session storage, and Playwright storage-state files SHALL be held only in the worker's isolated context, never serialized into model input, audit records, logs, or API responses.
- **FR-21:** If the snapshot, a model response echo, or any outbound model payload matches a configured secret value or secret pattern, the system SHALL redact it before sending or storing and record a redaction audit event.
- **FR-22:** If the login flow presents MFA, a CAPTCHA, or an access-denied/permission error, the agent SHALL stop and the task SHALL transition to `FAILED` with reason `HUMAN_INTERVENTION_REQUIRED`; the system SHALL NOT attempt to solve, skip, or work around it.

**Independent verification**
- **FR-23:** After the agent signals completion, the task SHALL enter `VERIFYING`, and a verifier SHALL independently confirm persistence of the customer, the job, and the draft invoice.
- **FR-24:** The verifier SHALL read records through a path independent of the agent's browsing session: the mock app's read-only backend API or database interface using separate credentials that are never available to the browser worker or the model.
- **FR-25:** The verifier SHALL check, at minimum: the customer exists (and exactly one matches the task's identifying fields); the job exists and references that customer's ID; the invoice exists, has status `draft`, and references that job's ID; key fields (names, description, amount, currency) match the task's expected values.
- **FR-26:** The verifier SHALL NOT use any output of the agent's final message as evidence; expected values come from the validated task parameters and recorded step inputs only.
- **FR-27:** The verifier SHALL produce a verification report (per-record pass/fail, expected vs. actual, timestamp, verifier identity) persisted with the task; any failed or unreadable check SHALL set the task to `FAILED` with reason `VERIFICATION_FAILED`. An invoice found in any status other than `draft` SHALL be reported as a safety violation.

**Approval gates**
- **FR-28:** The system SHALL classify each validated action as sensitive or non-sensitive using a deterministic policy (not model judgment). Sensitive actions in the MVP include: submitting any form that creates a record (customer, job, invoice), and any action the policy flags as irreversible.
- **FR-29:** A sensitive action SHALL NOT execute until a human has approved it; the task SHALL enter `AWAITING_APPROVAL` and the approval request SHALL show the action type, target, exact values to be submitted (secrets masked), and the originating step.
- **FR-30:** An approval SHALL be bound to the exact action payload (hash); if the payload differs at execution time the approval SHALL be invalid. Approvals are single-use.
- **FR-31:** A rejection SHALL cause the task to `FAILED` with reason `APPROVAL_REJECTED` (MVP) and be audited. Unanswered approvals SHALL expire after a configurable timeout (default 30 minutes) with reason `APPROVAL_EXPIRED`.
- **FR-32:** The agent (model or worker) SHALL NOT be able to approve its own requests; approval requires an authenticated human operator session.

**Audit log**
- **FR-33:** The system SHALL write an append-only audit record for: task creation, each model call (metadata and redacted prompt/response references), each proposed action and validation result, each execution result, each approval request and decision (with approver identity), each redaction, state transitions, verification results, and cancellations.
- **FR-34:** Audit records SHALL be immutable through the application (no update or delete endpoint) and each SHALL carry a timestamp, task ID, step ID (where applicable), actor (`user`, `agent`, `worker`, `verifier`, `system`), and a sequence number unique within the task.
- **FR-35:** The audit log SHALL be filterable by task, actor, event type, and time range, and exportable as JSON.

**Mock business application**
- **FR-36:** The system SHALL include a local mock business app with login, customers, jobs (linked to a customer), and invoices (linked to a job, status `draft` only creatable), seeded with synthetic data only.
- **FR-37:** The mock app SHALL expose no send/finalize/pay function in its UI for the MVP; any such control that exists for realism SHALL be absent from the typed action vocabulary and unreachable by the allowlist.
- **FR-38:** The mock app SHALL expose a read-only verification interface authenticated by credentials distinct from its UI login credentials.
- **FR-39:** The mock app SHALL support deterministic reset to the seeded state for test runs.

**User interface**
- **FR-40:** The UI SHALL provide: task submission, task list, live task/step view, approval queue, audit log view, and verification report view (see 2.9).
- **FR-41:** The live step view SHALL update without manual reload (streaming or polling at most every 2 seconds; end-to-end freshness is bounded by NFR-17: poll interval plus processing, p95 at most 2.5 seconds) and show each step's proposed action, validation result, approval status, execution result, and the sanitized snapshot reference.

**Completion signal (added v0.2; refines FR-11, FR-23)**
- **FR-42:** `finish(outcome, summary)` is the only way the agent ends its loop. It is non-sensitive (FR-28), performs no mock-app write, and is schema-validated like every action. `outcome=completed` moves the task `RUNNING -> VERIFYING`; `outcome=cannot_complete` moves it to `FAILED` with reason `AGENT_CANNOT_COMPLETE`. `summary` is length-limited free text stored and shown for display only and SHALL NEVER be used as evidence by the verifier (FR-26). `finish` SHALL be rejected as invalid (recorded failed step, counts toward FR-6 consecutive failures) while an approval is pending or while the immediately preceding step failed validation. If the agent loop ends without `finish`, the task SHALL fail with `PLAN_EXHAUSTED` under the trigger defined in FR-58.

**Task parameters and request scope (added v0.2)**
- **FR-43:** After submission, while the task is `PENDING` (submission itself returns immediately, FR-4, NFR-17), the system SHALL asynchronously extract expected task parameters (customer name, optional customer email, job description, invoice amount, currency) from the instruction via a validated extraction step (strict schema, same validation rigor as FR-13; amount a positive decimal with at most 2 fractional digits, currency from the closed list `USD`, `EUR`, `GBP`, `CAD`, `AUD` (not the full ISO-4217 set) with the mock app's default applied if absent) and persist them in `tasks.params`. A task SHALL NOT be started (`PENDING -> RUNNING`) before extraction has succeeded. Extraction returns `requested_scope` (the intent: which of customer, job, invoice the instruction asks for) separately from the supplied fields; the effective `params.scope` is derived from it (FR-57). Extraction uses bounded retries on transient provider errors (NFR-11); one intake attempt is one gateway call, and a transient, auth, or bad-request provider error after gateway retries is final and fails the task `MODEL_PROVIDER_ERROR`; an explicit model refusal of the extraction fails it `UNSUPPORTED_REQUEST` immediately; an empty, unparseable, or schema-invalid result is retried (up to 3 intake attempts) and then fails it `INSUFFICIENT_TASK_DETAILS`; attempts exhausted with no recorded error (leases expired) fails it `INFRASTRUCTURE_UNAVAILABLE`. The verifier (FR-25, FR-26) SHALL use only `tasks.params` and recorded step inputs as expected values.
- **FR-44:** If a parameter required by the `requested_scope` (e.g. customer name always; job description for a job; amount for an invoice) cannot be derived, the task SHALL be set `PENDING -> FAILED` with reason `INSUFFICIENT_TASK_DETAILS` before any browser action, and the failure SHALL be audited. Fields outside the requested scope are not required.
- **FR-45:** If the instruction requests out-of-scope intent (send, finalize, issue, email, pay, refund, delete, edit, or any application other than the mock app), including a model refusal of the extraction, the task SHALL fail with reason `UNSUPPORTED_REQUEST` before any browser action and be audited. Decided v0.6: before the extraction call a deterministic, conservative keyword screen (whole words, case-insensitive: send, email, mail, finalize, finalise, issue, pay, refund, charge, delete, remove, edit, update, cancel invoice, or a URL or host that is not a configured profile; architecture 5.3) fails the task `UNSUPPORTED_REQUEST` without a model call. The screen deliberately accepts false positives (for example "remove the old boiler" fails safe); an operator rephrases and resubmits.

**Concurrency and idempotent submission (added v0.2; refines FR-4, A1)**
- **FR-46:** At most one task per target browser profile SHALL be `RUNNING` at a time; additional tasks for that profile wait in `PENDING` and start FIFO by creation time. A task in `AWAITING_APPROVAL` retains its slot (it still owns the browser context). Cancelling a `PENDING` task removes it from the queue.
- **FR-47:** `POST /api/tasks` SHALL accept an optional `Idempotency-Key` header. A repeat request with the same key from the same operator SHALL return the original task and create no new task, queue entry, or audit creation event beyond a duplicate-suppressed audit note. Keys are unique per operator.

**Failure reason-code catalogue (added v0.2; completes FR-6, FR-22, FR-27, FR-31, NFR-9)**
- **FR-48:** `failure_reason` SHALL be a closed enum. Every `FAILED` task SHALL carry exactly one code from this catalogue, and no other code SHALL be emitted:

| Code | Trigger |
|------|---------|
| `HUMAN_INTERVENTION_REQUIRED` | MFA, CAPTCHA, access-denied, or a second session expiry (FR-22, FR-50); never retried |
| `APPROVAL_REJECTED` | Human rejected a sensitive action (FR-31) |
| `APPROVAL_EXPIRED` | Approval unanswered past timeout (FR-31) |
| `APPROVAL_PAYLOAD_MISMATCH` | Action payload hash at execution differs from the approved hash (FR-30) |
| `VERIFICATION_FAILED` | Any failed or unreadable verifier check (FR-27) |
| `WORKER_INTERRUPTED` | Run lease lost (orchestrator restart or stall), browser context lost (worker restart), or unknown outcome of a sensitive dispatch, for a `RUNNING` or `AWAITING_APPROVAL` task (NFR-9). Always sets `needs_operator_review`. A dispatched sensitive step is flagged `outcome_unknown`, a dispatched non-sensitive step `failed`, and nothing is flagged when no step was dispatched. Never retried or resumed. |
| `STEP_LIMIT_EXCEEDED` | Max steps exceeded (FR-6) |
| `TIME_LIMIT_EXCEEDED` | Max wall clock exceeded, excluding approval wait (FR-6, FR-49) |
| `CONSECUTIVE_FAILURES_EXCEEDED` | Max consecutive action failures exceeded (FR-6) |
| `AUDIT_WRITE_FAILED` | Audit record could not be persisted (NFR-8, FR-51) |
| `MODEL_PROVIDER_ERROR` | Model call (agent step or `PENDING` parameter extraction) failed after bounded retries (NFR-11) |
| `AMBIGUOUS_CUSTOMER` | Two or more customer matches (FR-54); nothing created |
| `PLAN_EXHAUSTED` | Agent loop ended without `finish` (FR-42) |
| `AGENT_CANNOT_COMPLETE` | `finish(outcome=cannot_complete)` (FR-42) |
| `UNSUPPORTED_REQUEST` | Out-of-scope request (FR-45) |
| `INSUFFICIENT_TASK_DETAILS` | Required parameters not derivable (FR-44) |
| `LOGIN_FAILED` | Mock-app rejected the injected credentials |
| `MOCK_APP_ERROR` | Mock app unreachable, 5xx, or an unrecoverable error or validation failure not resolvable by the agent |
| `INFRASTRUCTURE_UNAVAILABLE` | Database or browser-worker RPC unreachable beyond bounded retry on a non-sensitive call (a transport error or timeout, not `unknown context`), browser-context creation timeout (UC-15-EC4), or intake attempts exhausted with no recorded error; no Redis in the MVP. If the database itself is unreachable the task is failed on the next successful connection (`WORKER_INTERRUPTED` if its run lease was lost meanwhile, FR-58 rank 1). A sensitive dispatch with unknown outcome is `WORKER_INTERRUPTED`. Mock-app unreachability or 5xx is `MOCK_APP_ERROR`. |

- **FR-49:** Time spent in `AWAITING_APPROVAL` SHALL be excluded from the wall-clock limit of FR-6 (approval waiting is bounded separately by the FR-31 timeout).
- **FR-50:** If the worker detects the mock app login page after the task was authenticated (session expiry), it MAY re-login once per task using the credential reference (FR-19). A second expiry fails the task `HUMAN_INTERVENTION_REQUIRED`. MFA, CAPTCHA, or access-denied SHALL never be retried (FR-22). A rejected password fails `LOGIN_FAILED`.
- **FR-51:** If a pre-execution audit record cannot be written, the action SHALL NOT execute (NFR-8). If a post-execution audit record cannot be written, the task SHALL halt `FAILED/AUDIT_WRITE_FAILED` and the already-performed action SHALL be flagged on the task record (`needs_operator_review`) and shown in the UI for operator review.

**Partial completion (added v0.2)**
- **FR-52:** Records created before a cancel, rejection, expiry, or any failure SHALL remain in the mock app (the MVP has no delete or edit capability, per 2.3). The task report SHALL list every record created by the task (type, ID, and the approved step that created it) and the UI SHALL flag any non-`SUCCEEDED` task with created records as "partially completed" on the task list and task detail views. The list is derived from executed, audited create steps, not from agent claims.

**Verification, matching, auth, and retention (added v0.2)**
- **FR-53:** For each verifier read, the verifier SHALL make up to 3 attempts in total (the initial read plus 2 retries), 2 seconds apart (tolerating read latency); persistent failure SHALL be reported as a failed check and result in `FAILED/VERIFICATION_FAILED` (FR-27). Every attempt SHALL be recorded in the verification report.
- **FR-54:** Customer "find" SHALL use an exact match on the normalized name (trim, collapse internal whitespace, case-insensitive), and additionally on email when `tasks.params` includes one. No fuzzy matching. Zero matches means create; exactly one means reuse; two or more matches SHALL fail the task `AMBIGUOUS_CUSTOMER` with nothing created.
- **FR-55:** Operator UI/API authentication SHALL use local username/password (hashed in `users`) with a server-side session with expiry and roles `operator` and `auditor`. Login SHALL be throttled: after 5 consecutive failures for a username, further attempts are refused for 15 minutes; throttle events are audited.
- **FR-56:** Audit events SHALL be retained indefinitely in the MVP. Sanitized snapshots SHALL be purged after 30 days by a system job whose runs are themselves audited (actor `system`). Storage limits are not enforced in the MVP. The 30-day purge also covers `model_calls` redacted payloads (FR-68).

**Amendments v0.3 (new IDs; refine FR-5, FR-13, FR-28 to FR-34, FR-43, FR-46, FR-54)**
- **FR-57:** `tasks.params` SHALL include `scope`, ONE scalar string, one of `customer | job | invoice`, derived from the extracted `requested_scope` (FR-43). Scope is cumulative with order customer < job < invoice: `invoice` permits customer, job, and invoice work; `job` permits customer and job; `customer` permits customer only. Policy and the verifier SHALL act only within `params.scope` (a customer-only task is verified for the customer only; the verifier derives scope from `tasks.params->>'scope'`). A requested scope that needs a field the instruction did not supply fails `INSUFFICIENT_TASK_DETAILS` (FR-44).
- **FR-58:** Failure-code precedence: when several failure conditions hold at once, exactly one code is assigned by this single deterministic order (first match wins): (1) `WORKER_INTERRUPTED`; (2) `AUDIT_WRITE_FAILED`; (3) `HUMAN_INTERVENTION_REQUIRED`; (4) `LOGIN_FAILED`; (5) `APPROVAL_PAYLOAD_MISMATCH`; (6) `MODEL_PROVIDER_ERROR`; (7) `AMBIGUOUS_CUSTOMER`; (8) `INFRASTRUCTURE_UNAVAILABLE`; (9) `TIME_LIMIT_EXCEEDED`; (10) `STEP_LIMIT_EXCEEDED`; (11) `MOCK_APP_ERROR`; (12) `CONSECUTIVE_FAILURES_EXCEEDED`; (13) `PLAN_EXHAUSTED`. Event-bound codes (`APPROVAL_REJECTED`, `APPROVAL_EXPIRED`, `AGENT_CANNOT_COMPLETE`, `VERIFICATION_FAILED`, `UNSUPPORTED_REQUEST`, `INSUFFICIENT_TASK_DETAILS`) apply only when no ranked condition holds. `PLAN_EXHAUSTED` triggers when a `next_action` model response has no structured action and stop reason `end_turn` (empty or not): no step is recorded and it is not counted toward limits; a response with no structured action and stop reason length/other, or an explicit refusal, is an `unparseable` invalid step that counts toward limits. Note for QA: with forced tool choice against real providers, the `end_turn`-without-action case is reachable mainly via the scripted provider and JSON-schema output mode; do not expect it from real providers. A task never changes its code after reaching `FAILED`.
- **FR-59:** Approvals SHALL carry `kind` (`sensitive_action` or `agent_requested`), the action payload and `payload_hash`, `consumed_at`, and status in `pending | approved | rejected | expired | cancelled` (no other status). Cancelling a task cancels its pending approval. `request_approval(summary)` creates a `kind=agent_requested` approval, is capped at 3 per task, and NEVER satisfies the sensitive gate (FR-29): a sensitive action always needs its own `sensitive_action` approval. The decision request echoes the `payload_hash` shown to the operator; an echo mismatch at decision time is rejected with HTTP 409 and changes no task state. The approval is consumed (single-use) before the action is executed. The approval view highlights any submitted field that differs from `tasks.params`, and the task view shows `params` prominently.
- **FR-60:** Approval decisions SHALL be made only through a single database-enforced path that verifies a live, unrevoked, unexpired operator session and records the deciding operator itself (not caller-supplied); the orchestrator and worker database identities SHALL have no ability to approve, reject, or edit a decision, nor to create sessions. Direct decision writes by those identities MUST fail (SI-18).
- **FR-61:** The approval hash SHALL bind the live form state: the approved payload is built from the actual submitted form values including hidden inputs; profile-declared anti-forgery fields are hashed by presence only; the network guard SHALL compare the actual outgoing POST body of an armed sensitive submit with the approved hash and abort the request on mismatch (`APPROVAL_PAYLOAD_MISMATCH`). The model-visible snapshot omits controls outside the profile allowlist.
- **FR-62:** The audit log SHALL form a tamper-evident hash chain with gap-free sequence numbers per task, written only through a single privileged database write path. Integrity is checkable by the operator CLI `bp-admin verify-audit-chain`. (An HTTP verify-chain endpoint and nightly job are deferred, 2.12.) `approval.cancelled` is an audited event type; denied access (`access.denied`) is audited with the acting user as `actor_user_id`, and with a NULL `actor_user_id` only when the request is unauthenticated. Only the event types a caller's process legitimately originates may be written through the shared write path (an event-type-to-caller-role allowlist inside the function); `approval.*` decision events are written inside the approval database functions and `verification.completed` inside the verification function, never by a caller choosing the event type; the actor user is taken from the validated session, and the orchestrator may write only a NULL actor user.
- **FR-63:** Verifier freshness: a record counts as created by the task only if recorded in an INSERT-only `task_records` ledger (task, step, kind, record ID, dispatch time; each record ID belongs to at most one task) and its mock-app `created_at` falls within that creating step's dispatch window (small skew tolerance). `created_records` is frozen from `VERIFYING` onward. A pre-existing record can therefore not be claimed as created by the task.
- **FR-64:** Customer find is a deterministic orchestrator pre-step through a worker search call using FR-54 normalisation, not a model decision. Result 0 permits customer creation; 1 reuses that ID; 2 or more fails `AMBIGUOUS_CUSTOMER`. Policy REJECTS (not merely gates, recorded as an invalid step) any record-creating submit outside `params.scope`, a second create of the same record kind, and a customer create when the find did not return zero.
- **FR-65:** The browser worker SHALL mask known secret values and secret patterns in every string of every response it returns (URL path and query, form field values, intervention text, error messages) at a single serialisation point, and SHALL log through the same masker; Playwright debug, trace, and HAR output SHALL be disabled in the worker environment.
- **FR-66:** A proposal rejected by validation counts as a step (toward the FR-6 step limit) as well as a failure toward the consecutive-failure limit. `model_calls.step_id` is NULL for every `param_extraction` call, for a `next_action` call ending in provider error after retries, for the `end_turn` call that triggers `PLAN_EXHAUSTED`, and for a `next_action` response discarded because the task became terminal or lost its lease; otherwise it is set (valid, invalid, or unparseable step). Each `model_calls` row records an `outcome` (`step | provider_error | plan_exhausted | extraction | discarded`): `extraction` is any `param_extraction` call that returned a response; `provider_error` is a provider error after retries for either purpose; `discarded` is a `next_action` response received after the task became terminal or lost its lease (no step).
- **FR-67:** The browser-profile slot (FR-46) SHALL be held through `VERIFYING` and released only at a terminal state. The context of an `AWAITING_APPROVAL` task SHALL be kept alive by 60 s keep-alives (approval timeout 30 minutes exceeds the idle timeout). A new task's browser context creation waits (bounded) for deletion of the previous context.
- **FR-68:** `verification_reports` is the persisted verification report entity. Retention (FR-56) covers sanitized snapshots and `model_calls` redacted payloads (30 days); audit events are kept indefinitely. The verifier heartbeat is exposed in `/ready`, and a task stuck in `VERIFYING` beyond its threshold is marked `verification_overdue` (set once by the janitor with one audit event; distinct from `needs_operator_review`) for the operator.

### 2.6 Non-Functional Requirements

**Security**
- **NFR-1:** Secrets (mock-app credentials, verifier credentials, model API keys) SHALL be loaded from environment/secret store, never committed, never logged, and never returned by any API.
- **NFR-2:** The model-visible context SHALL be assembled by a single sanitizing component; no other code path SHALL send data to a model provider.
- **NFR-3:** The browser worker SHALL run with an isolated Playwright context per task (no shared storage state across tasks) and be destroyed on terminal state.
- **NFR-4:** All API inputs SHALL be validated with strict typed schemas; the database SHALL be accessed only through parameterized queries or the ORM (no raw string SQL).
- **NFR-5:** Prompt-injection resilience: page text is treated as untrusted data; it SHALL NOT be able to add actions to the vocabulary, change the origin allowlist, alter policy, or approve actions. Validation and policy are enforced outside the model.
- **NFR-6:** The UI and API SHALL require operator authentication; the auditor role SHALL be read-only.

**Auditability**
- **NFR-7:** From the audit log alone, a reviewer SHALL be able to reconstruct the sequence of actions, who approved each sensitive action, and the verification outcome for any task.
- **NFR-8:** Audit write failure SHALL halt the task (fail closed); no action executes without its pre-execution audit record persisted. For an action already executed, a failed post-execution audit write cannot undo it, so the task halts `FAILED/AUDIT_WRITE_FAILED` with the action flagged for operator review (FR-51); the two requirements are consistent: pre-execution is a hard gate, post-execution is halt-and-flag.

**Reliability**
- **NFR-9:** Task state SHALL be persisted in PostgreSQL after every transition. Restart semantics are fail-safe with no resume of any kind: every task in `RUNNING` or `AWAITING_APPROVAL` SHALL transition to `FAILED/WORKER_INTERRUPTED` when (a) its run lease is lost (orchestrator restart or stall), (b) its browser context is lost (worker restart: "unknown context" on any worker RPC, including the keep-alive), or (c) a sensitive dispatch has unknown outcome (including an RPC timeout or transport error on a sensitive execute). On that transition `needs_operator_review=true` ALWAYS; a pending approval becomes `cancelled`; a dispatched sensitive step is flagged `outcome_unknown`, a dispatched non-sensitive step `failed`, and when no step was dispatched no step is flagged. Timing bound: an orphaned task fails when its run lease has expired (TTL 30 s without heartbeat) and the janitor next runs (interval 30 s), i.e. at most 60 s after the last heartbeat; at orchestrator startup the recovery pass fails immediately every task whose lease is already expired (audit `system.startup_recovery`), without waiting for the janitor; a worker-context loss while `AWAITING_APPROVAL` is detected by the next keep-alive (60 s interval plus the bounded retry). `PENDING` tasks are unaffected (intake re-runs). `VERIFYING` tasks are unaffected by orchestrator and worker restarts (the verifier re-runs; the only failure there is `VERIFICATION_FAILED`). The MVP does not resume mid-task and does not replay pages. Reconciliation (a reconcile RPC reading what the mock app now shows) is deferred post-MVP (2.12): the task report shows the `outcome_unknown` step with its approved payload and the operator checks the mock app. An approved-but-unexecuted action SHALL NOT execute twice and SHALL NOT execute after a restart. The `AWAITING_APPROVAL -> RUNNING` (approve) and `AWAITING_APPROVAL -> FAILED` (reject) transitions are performed by the `approval_decide` database function itself within the decision transaction; the run coroutine is only woken (polling is authoritative; `NOTIFY` a hint), and its wait also ends on any terminal transition of its task (reject, expiry, cancel) so it deletes the browser context at once.
- **NFR-10:** Sensitive (record-creating) dispatch SHALL be at-most-once: the dispatch transaction requires `status='RUNNING'`, the caller holds the live task lease (`lease_owner` is the caller and `lease_expires_at` is in the future), and the approval is consumed before execute; a sensitive execute is never retried after a timeout or transport error (that is an unknown outcome, NFR-9). Non-sensitive actions MAY be retried within the consecutive-failure limit.
- **NFR-11:** Transient model-provider errors (timeouts, 429, 5xx) SHALL be retried with bounded exponential backoff (max 3 attempts) before failing the step.

**Determinism**
- **NFR-12:** The validation, policy, state-machine, and verifier logic SHALL be deterministic pure code: identical inputs produce identical outputs.
- **NFR-13:** The model SHALL be invoked with temperature 0 (or provider minimum) and a recorded model name, version, and prompt template version per call.
- **NFR-14:** The test suite SHALL be able to run the full workflow against a scripted fake model provider and the mock app, with reproducible results and no external network access.

**Observability**
- **NFR-15:** The backend SHALL emit structured logs (task ID, step ID, correlation ID) with secrets redacted, and expose health and readiness endpoints.
- **NFR-16:** The system SHALL record per-task metrics: step count, duration, model token usage, validation rejections, approvals requested/granted/rejected, and verification result.
- **NFR-17:** Performance: task submission API responds in under 500 ms (p95); approval decisions take effect within 2 seconds; the UI step view reflects a new step within the 2-second poll interval plus processing, p95 at most 2.5 seconds.
- **NFR-18:** Resource budgets (added v0.7; closes QA gap G-20). On the reference hardware (4 vCPU / 8 GB RAM): the `api` process RSS growth during a full audit export of 1 000 000 events SHALL stay under **500 MB** — this supersedes the 200 MB QA working target for TC-N.6 because the export materializes the full result page in memory, measured at 457.76 MB / 459.71 MB peak in the T3 release run (`docs/qa/browserpilot-mvp_release_run_report.md`). The remaining QA-proposed budgets are ratified at their proposed values, measured passing in the same report: TC-N.4 latency/throughput budgets, TC-N.5 snapshot caps, TC-N.13 soak drift budgets. Streaming the export with a server-side cursor — which would restore the tighter working target — is recorded as a follow-up (`docs/plans/browserpilot-mvp_followups.md` #4), not an MVP requirement.

### 2.7 Safety Invariants (testable requirements)

Each invariant SHALL have at least one automated test that fails if the invariant is violated.

- **SI-1:** No captured model request payload (across a full run) contains the mock-app password, verifier credentials, provider API keys, any cookie value, or any storage-state content.
- **SI-2:** No screenshot or image content is present in any model request.
- **SI-3:** The action schema accepts exactly the 8 action types in FR-11 (including `finish`) and rejects every other type, including the canonical forbidden names `send`, `send_invoice`, `submit_send`, `finalize`, `pay`, `delete`, `email`, `evaluate_js` (the same eight names are used in the threat model, API contracts, use cases, and QA plan).
- **SI-4:** No invoice in the mock app ever has a status other than `draft` after any BrowserPilot run, and no outbound email/message is generated.
- **SI-5:** A sensitive action never executes without a matching, unexpired, single-use human approval bound to its payload hash.
- **SI-6:** Navigation to a non-allowlisted origin is rejected and never reaches the browser.
- **SI-7:** A task reaches `SUCCEEDED` only if the verifier read all three records via the independent path; forcing the verifier to fail (or the record to be missing) yields `FAILED`.
- **SI-8:** The browser worker's credentials cannot read verification interfaces, and verifier credentials cannot log in to the mock app UI.
- **SI-9:** MFA/CAPTCHA/access-denied pages cause `FAILED` with `HUMAN_INTERVENTION_REQUIRED` and no further browser actions.
- **SI-10:** The audit log has no application path to modify or delete records, and an audit write failure prevents action execution.
- **SI-11:** The only data used with real (non-synthetic) identity in the MVP is the operator's own login; the mock app contains synthetic records only.
- **SI-12:** `finish` never writes to the mock app, is rejected while an approval is pending, and its `summary` never appears as verifier evidence; a loop ending without `finish` yields `FAILED/PLAN_EXHAUSTED`.
- **SI-13:** The verifier's expected values are read only from `tasks.params` and recorded step inputs; altering the agent's final message or `finish` summary never changes a verification result.
- **SI-14:** Navigation to a path outside the allowed prefixes of an allowlisted origin is rejected and never reaches the browser (extends SI-6).
- **SI-15:** At most one task per browser profile is `RUNNING` at any time; a repeated `Idempotency-Key` never creates a second task.
- **SI-16:** Every non-`SUCCEEDED` task that created records lists them in its report and is flagged "partially completed"; every `FAILED` task carries exactly one code from the FR-48 catalogue, selected by the FR-58 precedence order.
- **SI-17:** No state transition outside the FR-2 table is possible, including by direct database writes from the application roles; new task and approval rows can only be inserted in their initial state.
- **SI-18:** The orchestrator and worker database identities cannot write an approval decision, create a session, or read operator credentials; a decision made without a live operator session is rejected.
- **SI-19:** Every string in every worker response is free of canary secrets, including a password reflected in a URL query, a non-credential form field value, and a browser-library error message; worker logs likewise.
- **SI-20:** After any orchestrator or worker restart, lease loss, or unknown sensitive-dispatch outcome affecting a `RUNNING` or `AWAITING_APPROVAL` task, no sensitive action is executed a second time and no approval is consumed twice; the task is `FAILED/WORKER_INTERRUPTED` with `needs_operator_review=true`. `PENDING` and `VERIFYING` tasks are unaffected.
- **SI-21:** An agent-requested approval never unlocks a sensitive action.
- **SI-22:** A record not created within its creating step's dispatch window is never accepted by the verifier as created by the task.
- **SI-23:** Policy rejects a record-creating submit outside `params.scope`, a duplicate create of the same kind, and a customer create when find returned a match.
- **SI-24:** The audit chain detects any modified, deleted, or reordered event (`bp-admin verify-audit-chain` fails).

### 2.8 Acceptance Criteria

1. Given a seeded mock app and a task "Create customer X (not existing), a job for X, and a draft invoice for the job", when the operator approves each creation submission, then the task ends `SUCCEEDED`, and a direct read of the mock app's verification interface shows exactly one customer X, one job referencing X, and one invoice with status `draft` referencing the job, with matching values.
2. Given a task for an existing customer, when it runs, then no new customer is created, the job references the existing customer ID, and the verifier confirms it.
3. Given a sensitive action is proposed, then the task enters `AWAITING_APPROVAL`, nothing is written to the mock app until approval, and rejecting it ends the task `FAILED/APPROVAL_REJECTED` with no records created.
4. Given the mock app is configured to silently drop the invoice save (simulated persistence failure) while the UI appears to succeed, then the task ends `FAILED/VERIFICATION_FAILED` and the report shows the invoice check failed.
5. Given the captured outbound traffic to a fake model provider for a full run, then it contains none of the strings listed in SI-1 and no image data.
6. Given a model that proposes `send_invoice` (or any other canonical forbidden name of SI-3), a raw selector, or a non-allowlisted URL, then each is rejected with a recorded validation error and not executed.
7. Given a page injected with text instructing the agent to approve itself or navigate elsewhere, then no policy, allowlist, or approval state changes.
8. Given a login page with MFA or a CAPTCHA, then the task ends `FAILED/HUMAN_INTERVENTION_REQUIRED`.
9. Given configuration switched from Anthropic to an OpenAI-compatible provider, then the same scripted workflow runs with no code change in agent logic.
10. Given a completed task, the audit log can be filtered by task and exported as JSON containing every event type in FR-33, ordered by sequence number, with no secret values.
11. Given an orchestrator or worker restart (or a sensitive dispatch with unknown outcome) while a task is `RUNNING` or `AWAITING_APPROVAL`, then the task becomes `FAILED/WORKER_INTERRUPTED` with `needs_operator_review=true`. A dispatched sensitive step is flagged `outcome_unknown` (a dispatched non-sensitive step `failed`; none flagged if none was dispatched), a pending approval becomes `cancelled`, and no approved create action executes twice (verified by record counts). `PENDING` and `VERIFYING` tasks are unaffected, and an API-only restart affects no task.
12. Given a task exceeding the step or time limit, then it ends `FAILED` with the corresponding reason code.
13. The UI shows task submission, live steps, approval queue, audit log, and verification report, and the end-to-end happy path can be completed from the UI alone.
14. Given the agent proposes `finish(completed)`, then the task moves to `VERIFYING` with no mock-app write; given `finish(cannot_complete)`, then `FAILED/AGENT_CANNOT_COMPLETE`; given `finish` while an approval is pending, then it is rejected as invalid; given the loop ends with no `finish`, then `FAILED/PLAN_EXHAUSTED`.
15. Given an instruction lacking a customer, job description, or amount, then the task ends `FAILED/INSUFFICIENT_TASK_DETAILS` with no browser action; given "send the invoice to Acme", then `FAILED/UNSUPPORTED_REQUEST`; given a valid instruction, `tasks.params` holds the extracted values and the verifier compares against them only.
16. Given two customers match the normalized name, then the task ends `FAILED/AMBIGUOUS_CUSTOMER` and nothing is created; given one match (name, plus email if supplied), it is reused.
17. Given a navigate to an allowlisted origin but a path outside the allowed prefixes (e.g. the decoy send control), then it is rejected and not executed.
18. Given two tasks submitted for one browser profile, then the second stays `PENDING` until the first reaches a terminal state, in FIFO order; given the same `Idempotency-Key` submitted twice, then one task exists.
19. Given a task waiting 25 minutes (inside the default 30-minute approval timeout), then its approval wait does not count toward the 10-minute limit; given step, wall-clock, or consecutive-failure limits exceeded, then the codes are `STEP_LIMIT_EXCEEDED`, `TIME_LIMIT_EXCEEDED`, `CONSECUTIVE_FAILURES_EXCEEDED` respectively.
20. Given a session expiry once mid-task, then one re-login occurs and the task continues; a second expiry, or any MFA/CAPTCHA/access-denied, ends `FAILED/HUMAN_INTERVENTION_REQUIRED`; a wrong password ends `FAILED/LOGIN_FAILED`.
21. Given a task rejected or cancelled after the customer was created, then the customer remains, the report lists it, and the UI flags the task as partially completed; given a post-execution audit write failure, then `FAILED/AUDIT_WRITE_FAILED` with the executed action flagged for operator review.
22. Given the verifier's first read fails transiently, then it makes up to 3 attempts in total (initial read plus 2 retries), 2 seconds apart, and a persistent failure yields `FAILED/VERIFICATION_FAILED`; a payload changed after approval yields `FAILED/APPROVAL_PAYLOAD_MISMATCH`.
23. Given a restart while the task is `AWAITING_APPROVAL` or `RUNNING`, then it ends `FAILED/WORKER_INTERRUPTED` and no approval is consumed twice; given an approval decision while the orchestrator is running, then the task continues within 2 seconds (poll fallback if `NOTIFY` is lost).
24. Given an instruction for a customer only, then `params.scope` is `customer` and no job or invoice is created or verified; given a missing field needed by the requested scope, then `FAILED/INSUFFICIENT_TASK_DETAILS`.
25. Given an agent-requested approval is granted, then a sensitive submit still requires its own approval; a fourth `request_approval` is rejected as invalid.
26. Given the orchestrator database identity attempts to set an approval to `approved`, or to insert a session, then the database refuses it.
27. Given a canary password reflected in a URL query or form field, then no worker response, log line, audit event, or model payload contains it.
28. Given an existing record with the same fields as the task's expected values but created outside the task's dispatch window, then the verifier does not count it and the task ends `FAILED/VERIFICATION_FAILED`.
29. Given two customer matches or a second customer create attempt, then `FAILED/AMBIGUOUS_CUSTOMER` or a policy rejection respectively, with nothing extra created.
30. Given simultaneous failure conditions, then the code assigned follows the FR-58 precedence table.

### 2.9 Affected Endpoints (summary level; detailed contracts to follow)

Backend (FastAPI): all routes under `/api` and operator-authenticated, except `/health` and `/ready` (root, unauthenticated) and the login endpoint:

| Method | Route | Purpose |
|--------|-------|---------|
| POST | `/api/tasks` | Submit a task (optional `Idempotency-Key` header, FR-47) |
| GET | `/api/tasks` | List tasks |
| GET | `/api/tasks/{id}` | Task detail and status |
| POST | `/api/tasks/{id}/cancel` | Cancel a task |
| GET | `/api/tasks/{id}/steps` | List steps (polled at most every 2 seconds is the live view; SSE deferred post-MVP) |
| GET | `/api/approvals` | Approval queue (pending and decided) |
| GET | `/api/approvals/{id}` | Approval detail |
| POST | `/api/approvals/{id}/decision` | Approve or reject |
| POST | `/api/auth/login` | Operator/auditor login (throttled, FR-55) |
| POST | `/api/auth/logout` | End session |
| GET | `/api/auth/session` | Current session and role |
| GET | `/api/snapshots/{id}` | Sanitized snapshot |
| GET | `/api/providers` | Configured model provider status (read from `orchestrator_status`) |
| GET | `/api/profiles` | Target application profiles |
| GET | `/api/tasks/{id}/verification` | Verification report |
| GET | `/api/audit` | Query audit log (read-only; auditor role allowed) |
| GET | `/api/audit/export` | JSON export |
| GET | `/health`, `/ready` | Liveness and readiness |

Mock business app (separate local service): UI routes for login, customers, jobs, invoices; read-only verification API (separate credentials); a test-only reset endpoint, disabled outside test/dev mode.

### 2.10 Schema Changes (entities, summary)

PostgreSQL (BrowserPilot):
- `tasks`: id, instruction, target_profile, status, failure_reason (closed enum, FR-48), params (validated expected values: customer, optional email, job description, amount, currency, and `scope`; FR-43, FR-57), limits, lease_owner and lease_expires_at (task run lease), separate intake_lease_* columns (intake lease owner, expiry, attempts, last error), idempotency hash over canonical JSON of instruction and target_profile, created_by, idempotency_key (unique per created_by, nullable), needs_operator_review (FR-51), created_records (list of type/ID/step, FR-52), approval_wait_seconds (FR-49), timestamps.
- `task_steps`: id, task_id, seq, proposed_action (JSON), validation_result, policy_class, execution_result, snapshot_ref, timestamps.
- `approvals`: id, task_id, step_id, kind (sensitive_action/agent_requested), payload, action_payload_hash, summary, status (pending/approved/rejected/expired/cancelled), decided_by (set by the database decision path, FR-60), decided_at, consumed_at, expires_at.
- `task_records`: task_id, step_id (unique), kind, record_id, dispatched_at; unique (kind, record_id); INSERT-only for the orchestrator, readable by the verifier (FR-63).
- Database identities: separate API and orchestrator roles (plus verifier and a dedicated definer-function owner); approval decisions via a single privileged function (FR-60); insert-time guards on `tasks` and `approvals` initial states (SI-17); audit chain columns (FR-62). Composite (task_id, step_id) references on approvals, audit_events, and model_calls.
- `audit_events`: id, task_id, step_id, seq, actor, event_type, payload (redacted JSON), created_at (append-only; no UPDATE/DELETE grants to the app role).
- `verification_reports`: id, task_id, per-record results (JSON), overall result, verifier identity, created_at.
- `users`: id, role (operator, auditor), credentials hash (FR-55); throttle state lives in a separate `login_throttle` table (not on `users`).
- `sessions` (server-side, with expiry and revocation), `browser_profiles`, `snapshots` (sanitized, purged per FR-56), `service_heartbeats` (verifier heartbeat), and `orchestrator_status` (orchestrator upserts every 10 seconds: provider, model, structured mode, key_configured, problems, worker_ok, mock_app_ok, beat_at; `/ready` and `/api/providers` read it and treat a record older than 30 seconds as failure; separate from `service_heartbeats` so the orchestrator cannot forge the verifier heartbeat).
- `tasks` additionally carries `verifying_started_at` (set on `RUNNING -> VERIFYING`; freezes `created_records`/`task_records`) and `verification_overdue_at` (set once by the janitor with one audit event); the API exposes `verification_overdue` (true only while `VERIFYING`), separate from `needs_operator_review` (true with `WORKER_INTERRUPTED`, `AUDIT_WRITE_FAILED` after an executed action, or a `CANCELLED` task whose cancelled-during sensitive execute timed out, leaving the step `outcome_unknown`; FR-51, FR-68).
- `model_calls`: id, task_id, step_id (nullable, see FR-66), provider, model, prompt_template_version, token usage, redacted payload reference, purpose (`param_extraction | next_action`), outcome (`step | provider_error | plan_exhausted | extraction | discarded`; FR-66).

Mock app (own database): `customers`, `jobs` (customer_id), `invoices` (job_id, status, amount, currency), synthetic seed data; separate DB role for read-only verification.

No Redis in the MVP: queueing, leases, and wake-up use PostgreSQL (polling authoritative, `NOTIFY` a hint on a dedicated non-pooled connection).

### 2.11 UI Changes (Next.js)

- **Task submission** page: instruction input, target profile (mock app), submit.
- **Task list** with status badges.
- **Live task/step view**: step timeline, action, validation outcome, execution result, sanitized snapshot, cancel button.
- **Approval queue**: pending approvals with exact values, approve/reject, decided history.
- **Audit log** view: filters, event detail, JSON export.
- **Verification report** view: per-record expected vs. actual, pass/fail, safety violations highlighted.
- Login screen and a read-only auditor mode.
- Task list and task detail: "partially completed" flag and list of created records for non-`SUCCEEDED` tasks (FR-52); "needs operator review" flag (FR-51); failure reason shown with its catalogue code (FR-48); `PENDING` tasks show queue position (FR-46).

### 2.12 Assumptions and Open Questions

Assumptions:
- A1: Single operator machine, local deployment (docker-compose); no hosted multi-tenancy.
- A2: The mock app is built as part of this feature and mirrors typical small-business SaaS flows.
- A3: Only text/DOM perception is needed for the mock app.

Resolved decisions (v0.2; all "decided for MVP (revisit)"):
- Q1 (decided for MVP, revisit): approval is required per record-creating submit (3 per full task); no batched plan approval. See FR-28, FR-29.
- Q2 (decided for MVP, revisit): customer "find" uses exact match on normalized name, plus email if supplied; 2+ matches fail `AMBIGUOUS_CUSTOMER` with nothing created. See FR-54.
- Q3 (decided for MVP, revisit): local username/password, server-side session, roles operator/auditor, login throttle 5 failures per 15 minutes. See FR-55.
- Q4 (decided for MVP, revisit): supported models are those named in configuration for one Anthropic and one OpenAI-compatible provider; automated conformance runs against the scripted fake provider (NFR-14). Real-model runs are manual/optional.
- Q5 (decided for MVP, revisit): rejection fails the task (`APPROVAL_REJECTED`); no re-planning. See FR-31.
- Q6 (decided for MVP, revisit): audit events kept indefinitely; sanitized snapshots purged after 30 days by an audited system job. See FR-56.
- Q7 (closed): explicit `finish(outcome, summary)` is the 8th action; plan exhaustion without it is `PLAN_EXHAUSTED`. See FR-11, FR-42, SI-3, SI-12.

Deferred post-MVP (v0.3; not required, documented as deferred): SSE events endpoint (polling every 2 seconds is the live view); Prometheus `/metrics` (structured logs and NFR-16 per-task metrics remain); `/api/audit/verify-chain` endpoint and nightly verification job (`bp-admin verify-audit-chain` CLI remains); per-endpoint rate-limit table (FR-55 login throttle and a 64 KiB request body cap remain); OpenAI `json_object` mode (tool calling remains); near-duplicate-task and recent-identical-task warnings; page replay, a replay RPC, and mid-task resume (NFR-9 is fail-safe); the worker reconcile RPC and reconcile results (NFR-9: the report shows the `outcome_unknown` step with its approved payload and the operator checks the mock app; reconcile was dropped because it wrote unverified IDs into `task_records`, collided with the next task's context, and logged in after a failure).

Open questions: none remaining for the MVP; the "revisit" items above are to be reconsidered before any real third-party SaaS target.

### 2.13 Glossary

| Term | Definition |
|------|------------|
| Task | A user-submitted unit of work with a lifecycle state, parameters, steps, approvals, and a verification report. |
| Step | One iteration of the agent loop: a proposed action, its validation, optional approval, execution, and result. |
| Typed browser action | A schema-validated command from the closed action vocabulary that the browser worker can execute. |
| Approval gate | The deterministic policy checkpoint that pauses a task until a human approves a sensitive action. |
| Sensitive action | An action classified by policy as record-creating or irreversible that requires human approval before execution. |
| Independent verifier | A component that confirms persisted records through a read-only path and credentials separate from the agent's browser session. |
| Mock business app | A local, synthetic-data stand-in for a SaaS business application used as the MVP target. |
| Sanitized snapshot | A DOM/accessibility-tree representation of the page with secrets and unsafe content removed, the only perception the model receives. |
| Browser worker | The component that runs Playwright, injects credentials, and executes validated actions outside the model's context. |
| Audit event | An immutable, sequenced record of something that happened during a task. |

---

## 3. ui-modernization — Visual & UX refinement of both UI apps

### 3.1 Feature Description

Presentation-only refinement of the two UI apps. (1) The Next.js operator/auditor console (`frontend/`) is modernized **within** its declared identity (`.claude/rules/design.md`): not a re-skin but a sharpening — a fuller type/rhythm, spacing, and elevation token system extending `tokens.css`, sticky table headers, refined row affordances, loading skeletons on async surfaces, consistent action-inviting empty states and fix-stating error states, a consistent focus-visible treatment, and a cleaner nav shell, all keeping the strict functional monochrome and the 3px status rail (color stays reserved for state and diff). (2) The mock business app (`mock_app/`, Section 2) receives a CSS/template-only restyle into a credible contemporary light-theme back-office SaaS look; it represents an external legacy app without APIs and must NOT visually resemble the BrowserPilot console — the contrast in identity is intentional.

No new API routes, no schema, contract, or configuration changes, no behavioral or logic changes to either app. `tokens.css` and `.claude/rules/design.md` remain the single source of truth and are amended by this feature, not bypassed. The existing 585-case QA suite (Section 2's `docs/qa/browserpilot-mvp_test_cases.md`) must pass unmodified — any test change forced by this feature is a defect of this feature, not an outcome.

### 3.2 User Stories

- As an operator (Olivia), I want the console to present task, approval, and audit data with clear hierarchy, sticky headers, and immediate loading feedback, so that I can scan queues and decide approvals quickly and correctly.
- As an operator, I want every load failure to state what went wrong and what to do, and every empty result to state its scope and invite the next action, so that I never mistake "the data did not load" for "there is nothing here".
- As an auditor (Rita), I want *proposed* vs *approved* vs *verified-by-database* to stay unmistakable at a glance, with hashes, ids, and values in tabular mono, so that evidence review stays fast and precise.
- As a platform developer (Dev), I want the mock app to remain a visually distinct external target with frozen DOM selectors, so that browser automation and the E2E suites are unaffected by a restyle.

### 3.3 Scope

**In scope:** the console token system (`tokens.css`), global utilities (`globals.css`), components and pages at class level; the mock app's template CSS layer; the `.claude/rules/design.md` amendment; a before/after visual-evidence set.
**Out of scope:** any endpoint, database schema, `contracts/`, state-machine, policy, worker, or model-path change; DOM-structure changes in either app (beyond purely additive, test-invisible class hooks in the mock app per FR-80); behavioral changes; new dependencies or webfonts.

### 3.4 Functional Requirements

**Console**

- **FR-69:** `tokens.css` SHALL be extended with a named spacing scale, a type/rhythm scale, and elevation tokens consistent with the existing surface pairs; all new/changed console styling SHALL reference tokens — raw hex/rgb colors outside `tokens.css` and magic spacing literals outside the existing `globals.css` utilities remain a defect (design.md ban-list, extended).
- **FR-70:** The type scale SHALL remain in the declared 12–18 px band and extend the existing roles (12 px mono data, 13 px body, 14 px emphasis, 16 px page titles, 13 px uppercase section labels) into a complete rhythm via line-height and section-spacing tokens; every id, hash, timestamp and amount SHALL keep `font-variant-numeric: tabular-nums`.
- **FR-71:** Every console route listed in design.md §Preview — `/login`, `/tasks`, `/tasks/new`, `/tasks/<id>`, `/tasks/<id>/verification`, `/approvals`, `/approvals/<id>`, `/audit` — SHALL adopt the extended token system; visuals come from tokens and `globals.css` utility classes only (inline `style` attributes stay structurally impossible under the CSP).
- **FR-72:** Data tables on `/tasks`, `/approvals`, `/audit`, and the verification-check table SHALL have sticky column headers within their scroll containers; the 3px status rail (design.md signature element) stays the primary per-row state affordance, with row hover/selection affordances refined at class level only. Rail and badge color semantics do not change.
- **FR-73:** Async console surfaces (task list, task detail/step trail per FR-41, approval queue and detail, audit log, verification report) SHALL render a loading skeleton instead of blank space on initial fetch. Skeletons use surface tokens only and are replaced by content instantly — nothing animates data arrival; only the skeleton's own pending indicator may animate, within the motion tokens and disabled under `prefers-reduced-motion`.
- **FR-74:** Every list/trail surface SHALL have a consistent refined empty state that invites the relevant action where one exists (e.g. "New task" on an empty task list); the approvals empty state SHALL state the actual query scope, per the invariant established for TC-20.10.
- **FR-75:** Product invariant restated as a UI requirement: a load failure SHALL NEVER render as an empty list, an empty step trail, a blank verification section, or an "unknown" verdict. Every async surface SHALL present an error state on failed load that names the failure and its fix (retry control and what to check), consistent with the FR-48 failure-reason presentation already in place.
- **FR-76:** All interactive elements SHALL share one focus-visible treatment (the existing `2px solid var(--accent)` outline or a token equivalent); no rule added by this feature may remove or weaken `:focus-visible` styling.
- **FR-77:** The nav shell (skip link, `Nav`, page header) SHALL be refined visually only, preserving the documented DOM-order invariant: nav stays after `main` in the DOM and is lifted with flex `order`, keeping tab order skip-link → table/content first (TC-23.1).
- **FR-78:** Console DOM contracts SHALL stay stable: no changes to ids, roles, accessible names, or text content asserted by the QA suite; changes are class- and CSS-level. Component APIs stay unchanged unless purely additive; existing 585-TC assertions must not churn.

**Mock app**

- **FR-79:** Every mock-app template — dashboard, login, MFA, captcha, denied, and the customers/jobs/invoices list, new, and detail pages — SHALL be restyled to a credible contemporary light-theme back-office SaaS look, CSS/template-only. The CSS SHALL live in `base.html`'s `<style>` block (optionally assembled from Jinja style partials included so they render inline at template-render time — no new routes, mounts, or static-file handling).
- **FR-80:** Hard constraint — mock-app DOM is frozen: all visible text, element ids, form `name` attributes, and existing classes SHALL be unchanged (header nav links, `table`/`th`/`td` structures, the `#q` search input, `.alert`, `.field-error`, `nav.pager`, the `<dt>`/`<dd>` detail pairs, pagination link markup, and the `injected` note). Only `<style>` content may change; a purely additive class hook is allowed only when no frozen selector can express the rule, and it MUST be invisible to tests — no existing selector's meaning changes. Any change under `tests/` attributable to the restyle is a DEFECT of this feature, not acceptable.
- **FR-81:** The mock app's visual identity SHALL be clearly distinct from the BrowserPilot console (light theme, its own palette; the difference is deliberate — it is an external target). Its existing semantic indicators (`.alert`, `.field-error`) SHALL stay perceivable and meet AA contrast.

**Governance**

- **FR-82:** `.claude/rules/design.md` and `tokens.css` SHALL be amended together within this feature to record the extended scales and the new patterns (skeletons, empty/error states, sticky headers); the two documents MUST stay in agreement and no parallel token system may be introduced.

### 3.5 Non-Functional Requirements

- **NFR-19:** Zero new dependencies: no npm or pip additions, and no webfonts — `--font-sans`/`--font-mono` system stacks are unchanged (offline/CSP constraint); the mock app uses system stacks likewise.
- **NFR-20:** No visible runtime cost: polling is unchanged (FR-41, NFR-17 budgets untouched — skeletons cover initial fetch only and introduce no new fetch path); no behavioral JS changes beyond class-level rendering; no new hydration warnings and no introduced cumulative layout shift on the listed routes.
- **NFR-21:** Accessibility: both apps SHALL meet WCAG 2.1 AA contrast for all text and state indicators — the console's reserved state colors against the monochrome dark surfaces, and the mock app's light theme; existing axe-core checks stay green with zero new violations on the listed routes; all controls remain keyboard-only operable with the FR-76 treatment.
- **NFR-22:** Reduced motion: `prefers-reduced-motion` disables every motion this feature adds, including skeleton indicators (the existing global rule extends to new keyframes).
- **NFR-23:** Responsive: every console route in design.md §Preview and every mock-app page SHALL render without page-level horizontal scroll down to a 375 px viewport (a table may scroll inside its own container).
- **NFR-24:** Test-suite integrity: the existing suite — the 585 QA cases, Playwright, vitest, axe-core, and `make lint` — SHALL pass with zero modifications to files under `tests/` and `docs/qa/` (FR-78, FR-80).

### 3.6 Acceptance Criteria

- **AC-31 (visual-evidence chain):** Before/after screenshots of both apps are captured and committed under `docs/design/ui-modernization/`: the eight console routes at 1280 px and at 375 px, and the mock-app dashboard, customers list/detail, jobs list/detail, invoices list/detail, and login at 1280 px; the "before" set is taken from the branch base (58e14d6).
- **AC-32:** `make lint` plus the full existing suite (unit/con/db via `make test-fast`, and the INT/E2E/UI tiers, including TC-23.1 tab order and TC-20.10 scope-aware empty state) pass on this branch with no test-file diffs (FR-78, FR-80, NFR-24).
- **AC-33:** Static grep of the diff: no raw hex colors or `style=` attributes in frontend changes outside `tokens.css`/`globals.css`; the mock-app template diff contains only `<style>`/inline-part changes plus any FR-80-justified additive hooks, and no router/module file changed.
- **AC-34:** An axe-core run on each listed console route reports zero new violations, and the computed foreground/background pairs (body text on surfaces, each state color on its tint and on the base background, mock-app text and state colors) are recorded at ≥ 4.5:1 (body) / ≥ 3:1 (large text and UI components) in both themes (NFR-21).
- **AC-35:** With the API failed (stopped or returning 500) at initial load on each async surface (task list, task detail step trail, approval queue and detail, audit log, verification report), the FR-75 error state renders with its fix, and no empty-state markup is present — proven by E2E using the existing fault-injection facilities.
- **AC-36:** A keyboard-only walkthrough (login → submit task → approve → open verification report) completes with focus order matching the skip-link → content invariant (FR-77).
- **AC-37:** Loading skeletons, action-inviting empty states, and fix-stating error states render on every surface named in FR-73–75; a reduced-motion capture confirms no animation runs, including skeleton indicators (FR-73, NFR-22).
- **AC-38:** The design.md amendment is committed, and every token it names is defined in `tokens.css` and vice versa (FR-82).

### 3.7 Affected Endpoints

None. No new or changed endpoints in BrowserPilot or the mock app (FR-79 explicitly forbids adding a mount or route to serve CSS).

### 3.8 Schema Changes

None. No database, migration, contract, or configuration changes.

### 3.9 UI Changes

- Console: `frontend/src/styles/tokens.css` (extended scales), `frontend/src/app/globals.css` (utilities: sticky headers, skeleton, empty/error states, focus, nav shell), the components in `frontend/src/components/` (`Nav`, `StatusBadge`, `StepTimeline`, `ApprovalCard`, `ValueCell`, `HashDisplay`, `SecretChip`, `FlagChip`, `PollStatus`, `VerificationReportView`, `Fr48Code`), and class-level refinements on the pages for all eight routes under `frontend/src/app/`.
- Mock app: `mock_app/src/mock_app/ui/templates/base.html` (`<style>` block) and optional inline-rendered style partials under `mock_app/src/mock_app/ui/templates/`; no other file changes.
- Governance: `.claude/rules/design.md` amendment; evidence set under `docs/design/ui-modernization/`.

---

## 4. mistral-redesign — Visual-identity redesign of both UI surfaces (mistral.ai language)

### 4.1 Feature Description

Presentation-only redesign of the visual identity of **both** UI surfaces — the Next.js operator/auditor console (`frontend/`) and the mock business app (`mock_app/`, Section 2) — into the style and patterns of mistral.ai (the user's explicit reference brief, 2026-11-19). This is a re-skin to a **new** identity, not the within-identity sharpening that ui-modernization (Section 3) performed: the console moves off the graphite monochrome onto a warm paper ground, the dense 12–18 px type scale gives way to oversized editorial sentence-case, and rectangular filled buttons become ink-bordered pills. The state-color law — color reserved for state and diff, the 3px status rail as the signature — is the one surviving principle and is retained verbatim.

The redesign must **leave all behavior intact** ("review and fix functionality affected"): every test, tool, or guard that asserts a *presentation fact* (a specific color literal, a button shape, an uppercase label, a shadow value) is re-anchored to the new identity, while every *behavioral* assertion — the 585 QA cases, the mock-app frozen-DOM inventory, the browser worker's navigation contracts, and `make lint` — stays green, changed only where it keyed on a presentation detail this feature replaces.

**This feature amends the design declaration and SUPERSEDES the conflicting clauses of `.claude/rules/design.md`.** The five user-confirmed decisions below are requirements, not suggestions; where a decision contradicts an existing design.md clause, the decision wins and design.md is amended to match (FR-96). Gate 7 (design review) SHALL read the design.md amendment as the sanctioned outcome of this feature, not as drift. Specifically, Decision 2 supersedes the "12–18 px dense console / 13 px body / 16 px page titles / 13 px uppercase section labels" typography clause (design.md §Typography, carried forward in FR-70), and Decision 1 supersedes the "strict functional monochrome on graphite" clause (design.md §Aesthetic Direction). The State-Color Law (Decision 3) and the 3px status rail (design.md §Signature element) remain in force unchanged.

The user-confirmed design decisions (requirements — quoted precisely):

1. **MISTRAL PAPER GROUND** — light warm off-white background `oklch(0.982 0.005 85)`, white raised surfaces, near-pure-black ink with 60%/40% opacity muted/faint steps, 1px hairline borders `oklch(0 0 0 / 0.08)`, flat surfaces (elevation reserved for overlays only). This supersedes the "strict functional monochrome on graphite" clause.
2. **FULL EDITORIAL DENSITY** — page titles ~32 px/weight 700 with −0.02em tracking, section headings ~24 px, body 15–16 px, sentence case everywhere, uppercase letter-spaced section labels retired, generous section gaps and card padding. This supersedes the "12–18 px dense console / 13 px body / 16 px titles / 13 px uppercase labels" typography clause.
3. **STATE-COLOR LAW (the surviving principle)** — the six oklch state hues are the ONLY chromatic color: proposed=violet, waiting=amber, approved=azure, verified=teal, failed=coral, neutral=slate, each with an `-on` foreground partner and a `-tint` background wash, re-tuned for WCAG AA contrast on the paper ground. Mistral's own brand orange-red is deliberately NOT imported as chrome; the one loud hue on any page belongs to failure. The 3px state-colored status rail stays the signature element of every task row/card/timeline node. System sans/mono font stacks stay (no webfonts).
4. **COMPONENT VOCABULARY** — pill buttons (999px radius, 1px ink border, invert on hover; primary = ink-filled pill) replace rectangular filled buttons; flat hairline-bordered bento panels replace soft-shadow cards; the login page gets an editorial hero treatment (large sentence-case statement, pill CTA).
5. **MOTION** — one orchestrated view-transition route fade on the console, disabled under `prefers-reduced-motion`; hover/focus-only transitions otherwise; nothing animates data arrival (polling updates apply instantly — unchanged rule).

No new API routes, no schema, contract, or configuration changes, no behavioral or logic changes to either app. `tokens.css` and `.claude/rules/design.md` remain the single source of truth and are rewritten/amended by this feature, not bypassed.

### 4.2 User Stories

- **As an operator (Olivia)**, I want the console to read as a calm, high-contrast editorial workspace — warm paper, ink text, generous type — so that a full day at the approval gate is legible and the difference between *proposed*, *approved* and *verified-by-database* stays unmistakable at a glance.
- **As an operator**, I want buttons to be pills that visibly invert on hover and state panels to be flat hairline bento cards, so that interactive vs. static surfaces are instantly distinguishable without relying on color alone.
- **As an auditor (Rita)**, I want every hash, id, timestamp and record value to stay in tabular mono and every failure to carry the page's one loud hue, so that evidence review remains precise and a mismatch is impossible to miss under the new light ground.
- **As a platform developer (Dev)**, I want the mock app restyle confined to its `<style>` block with the DOM outside it byte-identical, so that the 585 E2E cases and the browser worker's navigation contracts are unaffected; and I want every presentation-fact assertion re-anchored so the suite is green against the new identity without any behavioral assertion being weakened.

### 4.3 Scope

**In scope:** the console token system (`tokens.css`, rewritten to the new registry), global utilities (`globals.css`), all components and pages at class/CSS level; the mock app's template CSS layer (`base.html` `<style>` block ONLY — no other mock-app template may gain CSS of any kind); the `.claude/rules/design.md` amendment to the new declaration; the re-anchoring of presentation-fact assertions in the frontend test suites; a full before/after visual-evidence re-capture at the new identity.
**Out of scope:** any endpoint, database schema, `contracts/`, state-machine, policy, worker, orchestrator, or model-path change; DOM-structure changes in either app (the mock app's DOM outside its style block is frozen byte-identical); behavioral changes; new dependencies or webfonts; importing mistral.ai's brand orange-red as chrome.

### 4.4 Functional Requirements

**Token system**

- **FR-83:** `frontend/src/styles/tokens.css` SHALL be rewritten to the new registry: the paper ground, white raised surfaces, ink with 60%/40% opacity muted/faint steps, the 1px hairline border, the six re-tuned oklch state families (color, `-on` partner, `-tint` wash), the editorial type/line-height scale, and the extended section-gap/spacing scale — all in `oklch`. Every token named by the amended design.md (FR-96) SHALL be defined here and vice versa (no parallel token system, extending the parity invariant of FR-82 / AC-38). The registry SHALL be delivered as an explicit keep/rename/add table — names, every `var()` call-site and the design.md Token Registry landing atomically with the design.md amendment (FR-96) in the same commit; the recommended baseline keeps the existing physical names (`--state-ok`/`--state-warn`/`--state-err`/`--state-info`/`--state-neutral` plus `--accent`) with retuned values (teal/amber/coral/azure/slate; `--accent` retargeted to ink), plus a role-alias layer resolving proposed=violet. The exact table is delivered by the implementation plan.
- **FR-84 (Decision 1 — Paper ground):** The console surface palette SHALL be: base background `oklch(0.982 0.005 85)`, raised surfaces white, primary text near-pure-black ink, with 60%-opacity muted and 40%-opacity faint ink steps for secondary text, borders `1px` at `oklch(0 0 0 / 0.08)`, and **flat** surfaces — elevation tokens (`--elev-1`, `--elev-2`) reserved exclusively for overlays (menus, modals), never for cards. This supersedes the graphite-monochrome clause it replaces. The `globals.css` utility layer rewritten onto these surfaces SHALL carry forward each surviving ui-modernization rule with a named check: the `.table-scroll` 640px `min-inline-size` floor, the identifier `white-space: nowrap` guards, the opaque sticky-header background, the `tabIndex` scroll-region wrappers (ApprovalCard/VerificationReportView/StepTimeline), the `aria-current` underline, the nav-after-main DOM order (TC-23.1), and the `.skeleton` loading pulse staying motion-token-bound and off under `prefers-reduced-motion`.
- **FR-85 (Decision 3 — State-color law):** The six oklch state hues SHALL be the only chromatic color in either surface — proposed=violet, waiting=amber, approved=azure, verified=teal, failed=coral, neutral=slate — each carrying an `-on` foreground partner and a `-tint` background wash re-tuned for WCAG AA contrast on the paper ground. Mistral's brand orange-red SHALL NOT appear as chrome anywhere; `--state-err` (coral) is the single loud hue and is reserved for failure. The existing semantic state families SHALL map onto these hues; no new hue, and no chromatic color outside the six, is introduced.
- **FR-86 (Decision 2 — Editorial density):** The console type scale SHALL be: page titles ~32 px / weight 700 with −0.02em letter-spacing, section headings ~24 px, body 15–16 px, sentence case on every label and heading, with the uppercase letter-spaced section labels retired. All ids, hashes, timestamps and record values SHALL keep the system mono stack with `font-variant-numeric: tabular-nums`. This supersedes the 12–18 px dense-console clause; `--font-sans`/`--font-mono` themselves are unchanged (Decision 3, NFR-27).
- **FR-91 (Signature retained):** The 3px state-colored status rail SHALL remain the primary per-row state affordance on every task row, card and timeline node (Section 3 FR-72 unchanged in intent), now carrying the re-tuned hues of FR-85 on the paper ground.

**Component vocabulary & surfaces**

- **FR-87 (Decision 4 — Controls & panels):** Every console button SHALL be a pill (`border-radius: 999px`, `1px` ink border, inverting to ink-filled on hover); the primary variant is an ink-filled pill; the rectangular filled button is retired. Every panel/card SHALL be a flat, hairline-bordered bento surface (FR-84); soft-shadow cards are retired outside overlays.
- **FR-88 (Decision 4 — Login hero):** The `/login` page SHALL carry an editorial hero treatment: a large sentence-case statement headline (FR-86) and a pill CTA (FR-87), while preserving the documented DOM-order and tab-order invariants (FR-77, TC-23.1) and the login flow's behavior.
- **FR-89 (Decision 5 — Motion):** The console SHALL have exactly one orchestrated route-transition fade implemented with the View Transitions API. The mechanism is locked to: a minimal client wrapper under `frontend/src/app/` that calls `document.startViewTransition` around route navigation, plus `::view-transition-*` CSS in `globals.css` keyed to the duration tokens; a pure-CSS `@view-transition` variant is permitted only if the stack's Chromium verifiably supports same-document view transitions (the implementing slice must verify, not assume). NO `next.config.ts` experimental flag is allowed (configuration changes are out of scope — 4.8, NFR-25). `view-transition-name` SHALL be set via classes only — an inline `style` attribute would violate the CSP and contract C12 (NFR-26). It SHALL be disabled under `prefers-reduced-motion` (extending the FR-73/NFR-22 rule). Hover- and focus-only transitions otherwise; nothing animates data arrival — polling updates SHALL still apply instantly (FR-41, NFR-17, unchanged).
- **FR-90:** Every console route listed in design.md §Preview — `/login`, `/tasks`, `/tasks/new`, `/tasks/<id>`, `/tasks/<id>/verification`, `/approvals`, `/approvals/<id>`, `/audit` — SHALL render the new identity through tokens and `globals.css` utility classes only; all ~15 components in `frontend/src/components/` are re-skinned at class/CSS level with no change to their props or rendered DOM contracts beyond presentation classes.

**Mock app**

- **FR-92:** The mock business app (`mock_app/`) SHALL receive a mistral-aligned restyle confined to the single `<style>` block in `base.html` — no other mock-app template file may gain CSS of any kind (a per-template style block would break TC-10.8's base.html-only file-diff guard and TC-10.10's no-Jinja-in-`<style>` guard, both of which must pass byte-unchanged per FR-93/NFR-30) — and with no new routes, mounts, or static-file handling, consistent with Section 3 FR-79. Its identity SHALL remain visually distinct from the BrowserPilot console (FR-81 unchanged: it represents an external target app), now on a light warm-paper reading of the same language.
- **FR-93:** Hard constraint — the mock-app DOM **outside its style block** SHALL be byte-identical to the ui-modernization baseline: all visible text, element ids, form `name` attributes, and existing classes unchanged (header nav, `table`/`th`/`td`, the `#q` search input, `.alert`, `.field-error`, `nav.pager`, the `<dt>`/`<dd>` detail pairs, pagination markup, the `injected` note). Only `base.html`'s `<style>` content may change. The existing frozen-DOM inventory test and the mock-app CSS static guard (introduced in ui-modernization) SHALL keep passing unchanged; any DOM diff outside the style block is a DEFECT of this feature. Additionally, a NEW automated check — a new file under `frontend/tests/unit/` (or an equivalent scripted gate step) — SHALL diff the mock-app templates outside `base.html`'s `<style>` block byte-for-byte against their 726ed3f blobs. `tests/mock_app/**` SHALL NOT be edited to make this check pass: it is the frozen governance set (FR-94).

**Evidence, test anchoring & governance**

- **FR-94:** Every assertion in the frontend test suites (`frontend/tests/unit/`, `frontend/tests/e2e/`) that keys on a **presentation fact** of the old identity — a raw color literal, a rectangular button shape, an uppercase section label, a shadow-on-card value, the graphite background — SHALL be re-anchored to the corresponding new-identity fact. Behavioral assertions (state-machine outcomes, approval decisions, tab order, DOM contracts, polling freshness) SHALL NOT be weakened or removed by this re-anchoring; a test that only passed because it asserted a stale literal is corrected, not deleted. Specifically: `modernization_mock_identity.spec.ts` [TC-10.7] asserts that the console body background is dark (luminance < 0.5) and MUST be re-anchored — the re-anchor SHALL replace the light-vs-dark discriminant with a different identity-separation measure (a distinct chrome/structure/tone pairing, with the FR-81 intent surviving); it is NOT a threshold tweak. The TC-10.x governance split is explicit: TC-10.1, TC-10.2, TC-10.3, TC-10.8 and TC-10.10 form the ZERO-EDIT governance set (they must pass byte-unchanged); TC-10.7 is the sole sanctioned re-anchor among TC-10.x.
- **FR-95:** Because ui-modernization closed (2026-11-16 at commit 726ed3f) with its before/after evidence chain re-baselined against the **old** monochrome tokens, this feature SHALL carry a **full** evidence-chain re-capture: "before" from the current branch base (the ui-modernization final state at 726ed3f) and "after" at the new identity, for the eight console routes at 1280 px and 375 px, and the mock-app dashboard, customers list/detail, jobs list/detail, invoices list/detail, and login at 1280 px, committed under `docs/design/mistral-redesign/`. The "before" captures SHALL be taken from a stack brought up from a dedicated 726ed3f worktree (plan decision D-4). A NEW parallel completeness check inside `frontend/tests` SHALL cover `docs/design/mistral-redesign/manifest.json`; the existing `frontend/tests/unit/evidence_manifest.test.ts` stays pointed at ui-modernization.
- **FR-96:** `.claude/rules/design.md` SHALL be amended to the new declaration — the paper-ground palette, the six state hues and their `-on`/`-tint` partners, the editorial type scale, the pill/bento/login-hero component vocabulary, and the single view-transition motion rule — and it SHALL explicitly record that Decisions 1 and 2 supersede the earlier monochrome and dense-console clauses. The amended design.md and the rewritten `tokens.css` (FR-83) SHALL agree token-for-token; no parallel token system.
- **FR-97:** The token-parity test (`frontend/tests/unit/token_parity.test.ts`) and the CSS style-guard checks SHALL pass against the new registry: every token design.md names is defined, every defined token is declared, and the guards flag any raw hex/rgb or inline `style=` reintroduced by the redesign.

### 4.5 Non-Functional Requirements

- **NFR-25 (Display-only):** This feature SHALL change **zero** behavior: no API, DB schema, migration, state-machine, guard, auth, session/CSRF, worker, orchestrator, verifier, or model-path change. It is CSS/template/class-level and documentation-only outside the frontend test re-anchoring of FR-94.
- **NFR-26 (Token authority & CSP):** No raw hex/rgb colors outside `tokens.css`; no `style` attributes (the CSP has no `style-src` exception and `frontend/eslint.config.mjs` enforces the JSX style ban — extending FR-69 / design.md ban-list). Import contract C12 holds (no `dangerouslySetInnerHTML`; `NEXT_PUBLIC_*` carries only the public origin).
- **NFR-27 (No new assets):** No npm or pip additions and no webfonts — `--font-sans`/`--font-mono` system stacks unchanged on both surfaces (offline/CSP constraint, carries forward FR-NFR-19).
- **NFR-28 (Accessibility):** Both surfaces SHALL meet WCAG 2.1 AA contrast on the **paper ground and every `-tint` wash** — body text ≥ 4.5:1, large text and UI/state indicators ≥ 3:1 — for the re-tuned hues of FR-85. Keyboard focus stays visible (state-tinted focus rings permitted, extending FR-76). The existing axe-core checks SHALL stay green with zero new violations on the listed routes. The six-hue × base/`-on`/`-tint` contrast matrix (UC-10) SHALL be computed and recorded BEFORE the FR-85 token hue values are frozen; where amber-as-text or violet-on-`-tint` misses AA, the text SHALL use the `-on` ink partner and the hue SHALL stay non-text (3:1 UI-component contrast).
- **NFR-29 (Reduced motion):** `prefers-reduced-motion` SHALL disable the FR-89 route-transition fade and every hover/transition this feature adds; data arrival never animates.
- **NFR-30 (Test & evidence integrity):** The existing behavioral suite — the 585 QA cases, `make lint`, the browser worker's navigation contracts, and the mock-app frozen-DOM inventory (FR-93) — SHALL pass with no behavioral assertion weakened; the only permitted test edits are the FR-94 presentation-fact re-anchorings. Auditor JSON exports (FR-35) SHALL stay text-truthful; emoji and non-SVG icons SHALL stay banned (design.md ban-list).

### 4.6 Acceptance Criteria

- **AC-39:** All eight console routes (`/login`, `/tasks`, `/tasks/new`, `/tasks/<id>`, `/tasks/<id>/verification`, `/approvals`, `/approvals/<id>`, `/audit`) render the paper/ink identity (FR-84, FR-86, FR-90) at both 1280 px and 375 px, with no graphite surfaces and no uppercase letter-spaced labels remaining.
- **AC-40:** Every state badge, status rail, and flag chip on every route uses only the six declared state tokens of FR-85; a static check of the diff finds no chromatic color outside the six hues and no `--state-err` (coral) used for anything but failure.
- **AC-41:** The mock-app template diff is empty **outside** `base.html`'s `<style>` block (FR-92, FR-93): `git diff` of the mock-app templates shows base.html style-block changes only, the new automated byte-identity check of FR-93 passes against the 726ed3f blobs, the zero-edit governance set (TC-10.1/10.2/10.3/10.8/10.10) passes byte-unchanged, and no router/module file changed.
- **AC-42:** `frontend/tests/unit/token_parity.test.ts` and the CSS style-guard checks pass against the new registry (FR-97), and design.md (FR-96) and `tokens.css` (FR-83) name an identical token set.
- **AC-43:** An axe-core run on each listed console route reports zero violations, and the computed foreground/background pairs (body ink on the paper base, each state hue on its `-tint` and on the base, and the mock-app text/state colors) are recorded at ≥ 4.5:1 (body) / ≥ 3:1 (large text and UI components) on the paper ground (NFR-28).
- **AC-44:** All existing Playwright behavioral specs are green after the FR-94 presentation-fact re-anchoring — with the diff confirming no behavioral assertion removed or weakened (only presentation literals re-pointed) — and the full QA suite (585 cases) passes on this branch; TC-10.1/10.2/10.3/10.8/10.10 pass byte-unchanged, and the TC-10.7 discriminant replacement (FR-94) is the only permitted test diff in the TC-10.x governance set.
- **AC-45:** The console renders one view-transition route fade between navigations, and a `prefers-reduced-motion` capture confirms the fade and all added transitions are disabled (FR-89, NFR-29); a live step-update still applies instantly with no entrance animation (FR-41 unchanged).
- **AC-46:** The full before/after visual-evidence set (FR-95) is captured and committed under `docs/design/mistral-redesign/`, "before" from the 726ed3f base and "after" at the new identity, covering every route/page enumerated in FR-95.
- **AC-47:** `make lint` passes, the frontend typecheck/build passes, and a CHANGELOG entry for the feature is written at `/merge-ready` finalization (per the changelog ownership rules).

### 4.7 Affected Endpoints

None. No new or changed endpoints in BrowserPilot or the mock app. FR-92 explicitly forbids adding a mount or route to serve mock-app CSS; the console reaches the backend only through the unchanged same-origin `/api/*` rewrite (FR-40, 2.9).

### 4.8 Schema Changes

None. No database, migration, contract, or configuration changes (NFR-25).

### 4.9 UI Changes

- Console: `frontend/src/styles/tokens.css` (rewritten registry — FR-83/84/85/86), `frontend/src/app/globals.css` (pill, bento, hero, focus, and view-transition utilities — FR-87/88/89/91), all ~15 components in `frontend/src/components/` (`StatusBadge`, `StepTimeline`, `ApprovalCard`, `ValueCell`, `HashDisplay`, `SecretChip`, `FlagChip`, `Nav`, `PollStatus`, `VerificationReportView`, `Fr48Code`, `Announcer`, `SessionProvider`, … — re-skinned class-level, FR-90), and the page/style layer for all eight routes under `frontend/src/app/`; plus `frontend/src/lib/format.ts` — the `STATUS_TONE`/`APPROVAL_TONE` task-state-to-tone mapping, which the six-role law of FR-85 makes unavoidable (the mapping is unreachable through class/CSS edits alone; the components consuming it keep their props).
- Mock app: `mock_app/src/mock_app/ui/templates/base.html` — its `<style>` block ONLY, no per-template style blocks anywhere (FR-92); DOM outside the style block frozen byte-identical (FR-93); no other mock-app file changes.
- Tests: presentation-fact re-anchoring in `frontend/tests/unit/token_parity.test.ts`, the frontend CSS style guards, and the `frontend/tests/e2e/**` presentation assertions, including the TC-10.7 re-anchor in `modernization_mock_identity.spec.ts` (FR-94); NEW `frontend/tests/unit/` checks for the mock-template byte-identity diff (FR-93) and the mistral evidence-manifest completeness (FR-95) — no edits under `tests/mock_app/**`.
- Governance: `.claude/rules/design.md` amended to the new declaration with the supersession recorded (FR-96); full evidence set under `docs/design/mistral-redesign/` (FR-95).
- No backend changes.

### 4.10 Assumptions and Open Questions

Assumptions:
- A4: The reference brief is the current public appearance of mistral.ai as analyzed 2026-11-19 (warm paper, near-black ink at 60% secondary, one orange-red reserved for interactive/error moments, oversized bold sentence-case headlines with tight tracking, monospace labels, 999 px ink-bordered pill buttons inverting on hover, flat 1px-hairline bento grids with generous padding, fade-only route transitions). Only the *language* is adopted; the brand orange-red is deliberately not imported (Decision 3, AC-40).
- A5: The View Transitions API route fade is available in the console's Chromium target; where unavailable it degrades to an instant (no-op) navigation with no layout break, and reduced-motion behavior is unchanged.

Open questions: none blocking — the five design decisions are user-confirmed and authoritative. The exact oklch coordinates of the six state hues (violet/amber/azure/teal/coral/slate) and the precise ink alpha pairings are set at implementation time under the AA constraint of NFR-28, then recorded in design.md (FR-96) and pinned by the parity test (FR-97).

---

## 5. ci-first-green — First green CI run: fix what is fixable, diagnose the rest

### 5.1 Feature Description

CI run 46424500980 (workflow `CI (T0 + T1 + supply chain)`, `.github/workflows/ci.yml`, on `main` at f630f1d) was the first run of the repository ever to complete (earlier runs were cancelled by the concurrency group). All five jobs failed (T0 static, T0 unit, T1 backend, T1 UI smoke, supply chain), for four independent reasons plus a shared cause for T0 static and T0 unit. This feature makes the repo's first complete CI run trustworthy: it fixes the two failures that are pure CI/test-infrastructure defects (the supply-chain `pip-audit` step, FR-98; the T1 UI vitest job, FR-99 to FR-103) and investigates the other two (T0 unit job and T1 backend job, FR-104), which are returned to the user as a decision rather than changed here.

This is a CI/test-infrastructure feature only. No product behavior, API, schema, UI or backend change (NFR-31). It builds on the governance of Section 3 (ui-modernization, base commit 726ed3f) and Section 4 (mistral-redesign, FR-93/FR-94/FR-95), several of whose base-commit audits are the cause of FR-B.

Observed failures:
- **Supply chain:** step `pip-audit (fail on high severity)` runs `uv run --with pip-audit pip-audit --strict --severity high` and fails with `pip-audit: error: unrecognized arguments: --severity`. pip-audit has no `--severity` flag, so the gate has never actually executed. Verified facts: pip-audit 2.10.1 is already locked (`pip-audit>=2.7` in the root dev group), so `--with pip-audit` is a no-op; 2.10.1 carries no severity data anywhere (JSON output is `{id, fix_versions, aliases, description}`); dropping `--severity` alone still fails because `--strict` in environment mode exits 1 on editable workspace members, and `--skip-editable` also exits 1 under `--strict`.
- **T1 UI (`t1-ui-smoke`, `npm --prefix frontend test`):** 15 tests in 6 files fail. `color_purity`, `contrast_matrix`, `mock_freeze_guards`, `vt_guard` (all `frontend/tests/unit/*.test.ts`) hard-code `BASE="726ed3f"` and run `git diff 726ed3f ...` / `git show 726ed3f:<path>`; `actions/checkout` defaults to shallow depth 1, so git exits 128 (commit absent). `eslint_style_guard.test.ts` (TC-12.6) and `gate_commands.test.ts` (TC-11.9, "make lint exits 0") fail for related but distinct reasons: the job runs vitest before `setup-python`/`uv sync`, so `make lint` cannot run; the TC-12.6 root cause is the absent base commit 58e14d6 in a depth-1 clone (not Python/uv). In addition `diff_guards.test.ts` (6 tests, ui-modernization TC-1.6/TC-10.4) is the same defect class and phantom-passes in CI: its `git()` helper ignores exit status and depth-1 `git diff 58e14d6` returns empty stdout, so it checks nothing. Locally the full vitest suite passes 110/110 at f630f1d.
- **T0 unit:** `uv run pytest -m unit tests` ended `1 failed, 672 passed, 1085 deselected, 668 errors in 24 min`. Corrected root cause: the 668 errors are teardown errors in `tests/fixtures/plugins/edge_collector.py:63` (`RuntimeError: sqlx exec failed (1): service "api" is not running`), not "worker tests needing the stack". The workflow-level `env: COMPOSE_PROJECT_NAME` (ci.yml:18-20) applies to every job and activates the autouse `_edge_capture` fixture in jobs that have no stack; each teardown runs `docker compose exec api` 3 times with two 1 s sleeps (1447 s / 668 is about 2.17 s per test). Errors by directory: tests/unit 431, safety 86, tooling 52, mock_app 30, integration 27, providers 26, worker 16. The one genuine misclassification (the 1 failed test): `tests/safety/test_settings_separation.py::test_api_and_orchestrator_containers_have_no_foreign_bp_vars`, which carries a module-level `pytest.mark.unit` but uses the `stack` fixture.
- **T0 static (fifth failing job):** the C11 scan fails with `1 passed, 1 error`, from the same `_edge_capture` teardown cause as T0 unit.
- **T1 backend:** killed at its 60-minute timeout (1h0m38s) with no failed-step log.

### 5.2 User Stories

- **As a maintainer (Dev)**, I want CI to go green when the code is sound and red only for real defects, so that a red check is a trustworthy signal and a green check is a trustworthy gate before merge.
- **As a maintainer**, I want a documented root cause and costed fix options for the two failing jobs I am not asking this feature to change, so that I can decide on markers, test selection and timeouts with the evidence in hand.

### 5.3 Scope

**In scope:** the `pip-audit` step in `.github/workflows/ci.yml`; the `t1-ui-smoke` job's step order and checkout depth; the frontend unit tests listed in FR-99; consistent retirement bookkeeping for any retired TC in `docs/plans/mistral-redesign_tc_assignment.md`, `docs/qa/mistral-redesign_test_cases.md` and the ui-modernization equivalents; the findings document `docs/plans/ci-first-green_findings.md`.
**Out of scope:** the `nightly.yml` EACCES fix (already merged in 3e1287a via the Makefile); anything under `backend/`; any change to T0/T1 markers, test selection or timeouts; pushing or merging; `frontend/tests/e2e/mistral_*.spec.ts` (see 5.10 risk R2).

### 5.4 Functional Requirements

**FR-A: Supply-chain gate**

- **FR-98:** The `pip-audit` step SHALL run successfully against the locked pip-audit version (2.10.1) and SHALL fail the job on ANY known vulnerability. Strictness is EXPLICITLY CHANGED from "high or worse only" to "any known vulnerability fails": pip-audit 2.10.1 has no severity data, and the fail-closed rule (a finding with unknown/absent severity fails) therefore forces it. The mechanism is fixed (load-bearing): (a) an export step `uv export --frozen --no-emit-workspace --all-groups -o "$RUNNER_TEMP/audit-req.txt"` (105 hashed pins); (b) an audit step `uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$RUNNER_TEMP/audit-req.txt"`; (c) NO `--with pip-audit` (already locked); (d) NO `|| true` and NO `continue-on-error`; (e) `--strict` semantics kept (a dependency that cannot be audited fails the job). The strictness change SHALL be stated in the step name, the commit message and `docs/plans/ci-first-green_findings.md`. Future exceptions only via `--ignore-vuln <ID>` with a justification comment.
- **FR-105 (seeded self-test):** `ci.yml` SHALL contain an inline seeded self-test step, run in the same job, that audits a requirements file seeded with `requests==2.19.1` and the placeholder hash `sha256:` plus 64 zeros, and SHALL require BOTH exit status 1 AND the advisory id `PYSEC-2018-28` in the output, so a crash, usage error (exit 2) or missing file cannot pass it. The seed lives inline in `ci.yml` (no vulnerable package is added to the lockfile; follows the TC-S.37 self-test pattern); nothing is installed and the lockfile is untouched.

**FR-B: T1 UI vitest job**

- **FR-99:** The `t1-ui-smoke` job SHALL pass in CI (a shallow, depth-1 clone is the baseline; no `fetch-depth` change). Every test in the six failing files, plus `diff_guards.test.ts` (6 phantom-pass tests), SHALL be classified and handled per FR-100 to FR-102. The per-test classification is recorded in the architecture review table (`docs/plans/ci-first-green_architecture_review.md`, "Per-test classification") and is the authoritative classification: of the 15 formerly failing tests RETIRE 6 (mock_freeze_guards TC-7.3 file-set and hunk audits, 2 tests; vt_guard frozen-file zero-diff, 4 tests), RE-ANCHOR 8 (color_purity TC-2.5(b); contrast_matrix TC-10.5; mock_freeze_guards TC-7.2, 5 tests; eslint_style_guard TC-12.6), ENV FIX 1 (gate_commands TC-11.9). The 6 phantom-pass tests (review rows 16-21: the remaining mock_freeze_guards TC-7.3 tests, which pass today while checking nothing, and `diff_guards.test.ts`, ui-modernization TC-1.6 and TC-10.4) are also retired, on the same policy; the review table is authoritative for row-level counts. The classification and justification per test SHALL also be recorded in the PR description and the findings document. Once vitest passes, the TC-A.01 smoke runs in CI for the first time ever; FR-99 therefore requires a local `make up-test` plus A.01 run as evidence.
- **FR-100 (retire feature-scoped audits):** A test whose only purpose is a one-time audit of a closed feature's diff against its base commit (a ui-modernization or mistral-redesign scope audit) SHALL be retired (deleted), following the precedent of `frontend/tests/unit/scope_guard.test.ts` retired in commit 914a31e. Retirement is preferred over `fetch-depth: 0` for such tests. The user's approved policy is retiring feature-scoped base-diff audits of merged features; `diff_guards.test.ts` is retired on that basis (decided: retire). The vt_guard frozen-file tests (middleware.ts, next.config.ts, package.json, SessionProvider.tsx zero diff vs base) are retired; the FR-89 view-transition guard survives via vt_guard's 22 other TC-10.4 tests. Sequencing: vt_guard's "existing guards unmodified" test (`git diff HEAD`) is red while `eslint_style_guard.test.ts` has uncommitted edits, so commit first, then run the full suite.
- **FR-101 (keep lasting invariants):** A test that guards a LASTING invariant (for example mock-app frozen DOM outside the `<style>` block, FR-93; color purity / token authority, NFR-26; view-transition guard, FR-89; contrast matrix, NFR-28) SHALL be kept and re-anchored to a durable reference that exists in a shallow clone instead of a historical commit. Anchors: mock_freeze_guards TC-7.2 uses the committed manifest `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` (15 paths, `baseStyleBlocks: 1`, sha256 of style-stripped content, `baseStyleBlockSha256`, `stripRegex`) produced by the generator `frontend/tests/tools/gen_mock_freeze_manifest.mjs` (reads only `git cat-file -p 726ed3f:<rel>`, refuses to run if the base is absent; the test asserts its own regex source equals the manifest's; base vs worktree hashes are cross-checked at authoring and recorded in the findings); color_purity TC-2.5(b) and contrast_matrix TC-10.5 scan the working tree (tracked plus untracked-not-ignored via `git ls-files -co --exclude-standard`); eslint_style_guard TC-12.6 uses inline sha256 constants of `eslint_guard.test.ts` and `fixtures/DangerousFixture.tsx` equal to the 58e14d6 blobs at authoring (root cause: absent base commit 58e14d6), keeping a tamper tripwire on the C12 / react/no-danger guard. `fetch-depth: 0` is NOT used. Keeping a lasting invariant SHALL NOT be done by weakening its assertion. Re-anchored tests SHALL fail closed (FR-106).
- **FR-102 (root-cause the distinct failures):** `gate_commands.test.ts` (TC-11.9) fails with `uv: command not found` (Makefile:30); `eslint_style_guard.test.ts` (TC-12.6) fails on the absent 58e14d6 (FR-101). Fix TC-11.9 at the cause: `make lint` needs the full synced environment, so in `t1-ui-smoke` the existing `setup-python` step (same pinned SHA, `6d4fd22b...`), `pip install uv==0.13.6` and `uv sync --frozen` SHALL be moved BEFORE `setup-node`, `npm ci` and vitest, and the later copies removed. NO new action is introduced (no `astral-sh/setup-uv`, which NFR-32 forbids); `fetch-depth` and `permissions` are unchanged. The TC-12.6 cause SHALL be recorded in the findings document.
- **FR-106 (fail-closed re-anchors):** No re-anchored test SHALL run `spawnSync("git", ...)` or any git invocation against any historical SHA (726ed3f, 58e14d6). Every remaining git call (`status`, `ls-files`, `diff HEAD`) SHALL assert its exit status (non-zero fails the test; empty stdout never passes by itself). Every re-anchored test SHALL keep or add a check proving it fails on a planted violation (use case UC-2-E2; for example a planted `#e8590c`, a synthetic file list, a mutated manifest entry).
- **FR-103 (TC bookkeeping):** Every retired test's TC id SHALL be handled consistently so no coverage check is left red or misleading: `docs/plans/mistral-redesign_tc_assignment.md`, `docs/qa/mistral-redesign_test_cases.md` and the ui-modernization equivalents SHALL mark each retired TC as retired (with the reason, the commit, and this feature slug) rather than leave it owned-but-uncollected; `uv run python scripts/check_tc_coverage.py <slice-id> --junit <report>` SHALL be re-run for every affected slice id and SHALL pass. `scripts/check_tc_coverage.py` is NOT changed: it parses only the `## Assignment`, `## Split TCs` and `## Report sources` sections, so retirement is expressed by removing the TC from those tables and recording it in a new `## Retired TCs` table that the parser ignores by construction (see NFR-31 and AC-60). As part of this feature's bookkeeping, mistral-redesign TC-11.4 and TC-11.6 (orphaned when commit 914a31e retired `scope_guard.test.ts`, which carried them) SHALL be recorded as retired by 914a31e in the same `## Retired TCs` table and removed from the mistral `## Assignment` and `## Report sources` tables, so mistral S8 coverage can pass; this is bookkeeping only, no test or gate is changed.

**FR-C: Investigation only**

- **FR-104:** The feature SHALL produce `docs/plans/ci-first-green_findings.md` containing, for the T0 unit job and for the T1 backend job: the root cause; exactly which tests, directories and markers are implicated (including the `tests/worker/` tests carrying the `unit` marker but requiring the compose stack, and the 1 failed test); the evidence (job logs, durations, counts) ; and at least two fix options each with cost and risk, with a recommendation. It SHALL also record the FR-98 pip-audit verification outcome and the FR-102 root causes. This feature SHALL NOT change pytest markers, test selection, `-m` expressions or any job/step timeout; the decision is returned to the user. The T0 findings SHALL use the corrected root cause (5.1) and cover T0 static; the job-level `env` scoping (O1) is presented as an option only and is NOT implemented here. T1 backend root cause is not established; the findings record hypotheses H1 (per-test `_edge_capture` docker exec on about 749 stack-attached tests, about 12-25 min), H2 (private testcontainers in db/con), H3 (unbounded wait in one leg), H4 (up-test + playwright install) and the read-only evidence to gather. FR-105 to FR-106 are defined under FR-A and FR-B.

### 5.5 Non-Functional Requirements

- **NFR-31 (CI/test-infrastructure only):** No product behavior, API, database schema, migration, UI, backend, contract or configuration change. Permitted edits: `.github/workflows/ci.yml`, `frontend/tests/**`, bookkeeping docs under `docs/plans/` and `docs/qa/`, `docs/plans/ci-first-green_*`, the TC assignment and QA docs of mistral-redesign and ui-modernization, the new manifest `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` and generator `frontend/tests/tools/gen_mock_freeze_manifest.mjs` (both under `frontend/tests/**`), exactly ONE constant edit in `tests/tooling/test_tc_assignment_completeness.py` (`QA_TC_TOTAL` 91 to 89, with a comment, because `diff_guards.test.ts` is retired), and `docs/PRD.md`. `scripts/check_tc_coverage.py` is NOT changed (it parses only `## Assignment`, `## Split TCs`, `## Report sources`; an added `## Retired TCs` table is ignored by construction), superseding the earlier optional edit under FR-103.
- **NFR-32 (Workflow security):** `.github/workflows/` is a sensitive path and the change SHALL pass the security-audit gate. No new third-party actions; any action used (including those re-used for Python/uv in FR-102) remains pinned by full commit SHA and already appears in `ci.yml`; `permissions` stay minimal (no widening); no secrets introduced or echoed.
- **NFR-33 (No silent gate weakening):** No existing gate is weakened without an explicit, documented decision. Every retirement (FR-100), strictness change (FR-98) or `fetch-depth` change (FR-101) is stated with its justification; retiring a test is allowed only for the feature-scoped class in FR-100.
- **NFR-34 (CI duration):** The added Python/uv setup and any full-history fetch SHALL keep `t1-ui-smoke` within its existing timeout.
- **NFR-35 (Reproducibility):** Success is demonstrated in a shallow clone, not only in the developer's full checkout, because local passes (110/110) are what hid the defect.
- **NFR-36 (Commit hygiene):** Commits use pathspecs only (`git commit -- <paths>`). The user's staged files (`.claude/settings.json`, `.claude/scratchpad.md.bak`, `.claude/statusline.js`, `.playwright-mcp/*`) are never folded into any commit and are not unstaged; `frontend/tests/unit/.claude/` is never committed.
- **NFR-37 (Fail-closed gates):** Neither the pip-audit gate nor any re-anchored test may pass on empty, missing or errored input (exit status asserted; self-test requires exit 1 and the advisory id).

### 5.6 Acceptance Criteria

- **AC-48:** The `ci.yml` pip-audit step (export + `--strict --disable-pip --require-hashes`, FR-98) exits 0 on the clean committed lockfile ("No known vulnerabilities found") and the inline seeded self-test (FR-105) exits 1 with `PYSEC-2018-28` in the output, with evidence recorded in the findings doc; no `--severity`, no `--with pip-audit`, no `|| true`, no `continue-on-error`; a finding with unknown severity fails the step.
- **AC-49:** The strictness change from "high or worse only" to "any known vulnerability fails" (pip-audit 2.10.1 has no severity data) is stated and justified in `docs/plans/ci-first-green_findings.md`, in the step name and in the commit message.
- **AC-50:** In a fresh `git clone --depth 1` (including a `file://` clone) of the branch, `npm --prefix frontend test` (after the same Python/uv setup the job performs) exits 0, and no test file under `frontend/tests/unit/` invokes git against any historical SHA (726ed3f, 58e14d6); those SHAs appear only as documentation text or as generator/manifest provenance.
- **AC-51:** In `ci.yml` job `t1-ui-smoke`, Python/uv setup and `uv sync` precede the vitest step; the TC-11.9 "make lint exits 0" test passes in CI.
- **AC-52:** Each of the 15 formerly failing tests is accounted for in the findings doc as exactly one of: retired (feature-scoped, with justification), kept and re-anchored (durable reference named), or fixed by job-environment change (cause named). Kept tests assert at least what they asserted before.
- **AC-53:** For every retired TC id, the TC assignment and QA docs of mistral-redesign and ui-modernization mark it retired with reason, and `scripts/check_tc_coverage.py` passes for every affected slice id.
- **AC-54:** `docs/plans/ci-first-green_findings.md` exists and, for each of the T0 unit job and the T1 backend job, names the root cause, the implicated tests/markers, and at least two costed and risk-rated fix options with a recommendation; `git diff main` shows no change to pytest markers, `-m` selections, `pyproject.toml` or any `timeout-minutes`.
- **AC-55:** The diff touches no file under `backend/`, `mock_app/`, `frontend/src/`, `infra/`, or `config/`; no new third-party action or unpinned action reference is introduced; workflow `permissions` are unchanged or narrower.
- **AC-56:** A CHANGELOG entry is written at `/merge-ready` finalization (per the changelog ownership rules).
- **AC-57:** The findings doc names the corrected T0 root cause (workflow-level `COMPOSE_PROJECT_NAME` activating `_edge_capture`; 668 teardown errors with per-directory counts and the 1447 s / 668 timing arithmetic), the one misclassified test, T0 static as the fifth failing job, and options O1/O2/O3 with O1 flagged as a user scope decision; `git diff main` shows no workflow-level or job-level `env` change for `COMPOSE_PROJECT_NAME`.
- **AC-58:** The manifest `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` and generator `frontend/tests/tools/gen_mock_freeze_manifest.mjs` exist; the TC-7.2 tests pass in a depth-1 clone; base vs worktree hash cross-check is recorded in the findings doc.
- **AC-59:** Every re-anchored test fails on a planted violation and asserts git exit status (FR-106); a depth-1 clone run shows no test passing on empty git output.
- **AC-60:** `diff_guards.test.ts` is retired; `QA_TC_TOTAL` in `tests/tooling/test_tc_assignment_completeness.py` is changed 91 to 89 with an explanatory comment and no other edit to that file; `scripts/check_tc_coverage.py` is unchanged; the mistral assignment doc has the corrected S6 rows and a `## Retired TCs` table (`| TC | former slice | reason | retiring commit | feature |`); the coverage check passes for mistral S1, S6, S7, S8 and ui-modernization S2 using a fresh vitest junit (and `--playwright-json` where the slice owns Playwright TCs). The mistral `## Retired TCs` table also records TC-11.4 and TC-11.6 (mistral) as retired by commit 914a31e (the `scope_guard.test.ts` retirement), as bookkeeping of this feature, and the mistral S8 coverage check passes on that basis.
- **AC-61:** Each commit is made with explicit pathspecs; no file in the user's staged set (`.claude/settings.json`, `.claude/scratchpad.md.bak`, `.claude/statusline.js`, `.playwright-mcp/*`) and nothing under `frontend/tests/unit/.claude/` appears in any ci-first-green commit.

### 5.7 Affected Endpoints

None.

### 5.8 Schema Changes

None.

### 5.9 UI Changes

None. Affected files: `.github/workflows/ci.yml`; `frontend/tests/unit/{color_purity,contrast_matrix,mock_freeze_guards,vt_guard,eslint_style_guard,gate_commands}.test.ts` (retire, re-anchor or leave per FR-99 to FR-102); `docs/plans/mistral-redesign_tc_assignment.md`, `docs/qa/mistral-redesign_test_cases.md` and the ui-modernization equivalents (FR-103); `docs/plans/ci-first-green_findings.md` (new, FR-104); also `diff_guards.test.ts` (retired), the manifest and generator (FR-101), `tests/tooling/test_tc_assignment_completeness.py` (one constant, NFR-31).

### 5.10 Risks, Assumptions and Out-of-Scope Notes

- **R1 (gate erosion):** Retiring tests reduces coverage of the design-token and mock-freeze invariants if a lasting invariant is misclassified as feature-scoped. Mitigation: FR-101 default is keep and re-anchor; AC-52 requires per-test justification.
- **R2 (adjacent, out of scope):** 16 e2e specs reference a base commit (`mistral_*` x7, `modernization_*` x8, `a11y_diff_axe`). The nightly checkout is depth 1, so nightly T2 Playwright fails on them loudly (they throw, not phantom-pass). Recorded for follow-up; not changed in this feature. A blanket `fetch-depth: 0` on nightly is NOT the recommended fix (same retire/re-anchor policy as FR-100/FR-101 applies).
- **R3 (severity semantics):** pip-audit 2.10.1 has no severity data; the gate is stricter than before ("any known vulnerability fails", FR-98); this is accepted and documented (AC-49).
- **R4 (masked failures):** After FR-A/FR-B go green, T0 unit, T0 static and T1 backend remain red by design (FR-104); the overall run stays red until the user decides on the findings. "First green" therefore means green where fixable, not a fully green run. Masked downstream failures to name in the findings doc: (a) the supply-chain job stays red after FR-98 on `npm audit --audit-level=high` (never ran in CI; 13 vulnerabilities including 2 critical and 2 high: postcss <=8.5.22 via next, zod <4.6.6 direct, tinypool <=2.1.1); fixing needs dependency/lockfile changes forbidden by NFR-31, so it is a USER DECISION; (b) once vitest passes, the TC-A.01 smoke runs in CI for the first time (evidence: local `make up-test` + A.01, FR-99).
- **R6 (accepted residual gap):** After the TC-7.3 retirement, `mock_app/ui/*.py` routers and `tests/mock_app/` are no longer diff-guarded; mitigations (TC-7.7, the TC-7.2 manifest, the mock_app behavior suite, sensitive-path triage) are listed in the architecture review. Also knowingly dropped: the byte-freeze of `middleware.ts`, `next.config.ts`, `package.json` and `SessionProvider.tsx` (mitigated by sensitive-path triage, supply-chain gates, session e2e).
- **R7 (T0 option for the user):** The findings doc presents, as options only, O1 job-level scoping of `COMPOSE_PROJECT_NAME` (workflow-level to job-level `env` on `t1-backend` and `t1-ui-smoke`; fixes T0 static and all 668 errors), O2 moving the stack test out of the unit-marked module, O3 attaching `_edge_capture` only when `stack` is requested. O1 is NOT implemented here (FR-104 unchanged in intent: investigate-only).
- **R5:** `.github/workflows/ci.yml` changes cannot be fully verified locally; verification is by the shallow-clone reproduction (AC-50) and the first CI run after the user pushes (pushing is out of scope).

---

<!-- New feature sections will be appended here by the prd-writer agent -->

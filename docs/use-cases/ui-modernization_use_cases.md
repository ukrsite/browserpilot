# Use Cases: UI Modernization

> Based on [PRD](../PRD.md) — Section 3 "ui-modernization — Visual & UX refinement of both UI apps"
>
> Created 2026-11-11: UC-1 through UC-12 for the ui-modernization feature (presentation-only modernization of the Next.js operator/auditor console and the mock business app; no prior use-case file covers this domain — the MVP document `browserpilot-mvp_use_cases.md` covers PRD Section 2 behavior only). These IDs are a NEW series for this feature; they share the sibling document's scenario syntax but are ui-modernization use cases, referenced as `UC-n` within this file.

This document is the single source of truth for E2E and QA mapping of the visual/UX refinement. ID scheme: `UC-n` primary flow, `UC-n-A#` alternative, `UC-n-E#` error, `UC-n-EC#` edge case. Each scenario names the existing MVP QA cases (`TC-x.y` from `docs/qa/browserpilot-mvp_test_cases.md`) it must NOT break — the entire 585-case suite passes unmodified (NFR-24, AC-32); any forced test change is a defect of this feature.

**Non-goals:** no information-architecture changes (routes, navigation model, page composition, and controls are exactly as in Section 2); no copy rewrites beyond the error-state wording fixes required by FR-75; no visual resemblance between the console and the mock app (the contrast is deliberate, FR-81); no new endpoints, schema, contracts, configuration, dependencies, or webfonts (NFR-19, PRD 3.7/3.8).

---

## 0. Conventions, Shared Definitions, and Preconditions

### 0.1 Actors

| Actor | Meaning |
|-------|---------|
| Operator | Olivia — authenticated human with role `operator`. Submits tasks, decides approvals. |
| Auditor | Rita — authenticated human with role `auditor`. Read-only. |
| Demo Viewer | Human performing the visual-evidence flows of AC-31/AC-37: captures before/after screenshots, reduced-motion and responsive captures. Read-only presence; changes nothing. |
| Dev | Platform developer running `make lint`, the static-grep diff checks, the frozen-selector inventory check, and the full suite on this branch. |
| Worker | Browser worker (Playwright) driving the mock app — the automated "user" whose flows must still complete against the restyled, DOM-frozen pages (FR-80). |
| System | The console frontend (class/CSS layer) and the mock-app template CSS layer. No backend behavior participates in this feature beyond what Section 2 already defines. |

### 0.2 Console surfaces (FR-71 — the eight routes of design.md §Preview)

`/login`, `/tasks`, `/tasks/new`, `/tasks/<id>`, `/tasks/<id>/verification`, `/approvals`, `/approvals/<id>`, `/audit`. Async surfaces (FR-73): task list, task detail/step trail, approval queue and detail, audit log, verification report.

### 0.3 Mock-app frozen selector inventory (FR-79/FR-80 — must all still resolve, unchanged, after the restyle)

Header nav links; `table`/`th`/`td` structures on the customers/jobs/invoices list pages; the `#q` search input; `.alert`; `.field-error`; `nav.pager`; the `<dt>`/`<dd>` detail pairs; pagination link markup; the `injected` note. Mock-app pages in scope: dashboard, login, MFA, captcha, denied, and customers/jobs/invoices × list/new/detail.

### 0.4 Must-not-break register (global)

No scenario in this document may break ANY of the 585 MVP cases; the scenarios below call out the load-bearing ones explicitly: TC-1.1–1.3 (login/nav/auditor view), TC-7.x (verification report content, incl. TC-7.20 double-trigger idempotence), TC-19.x (task list/live view, incl. TC-19.5 reconnecting, TC-19.8 40-step render, TC-19.10 FR-48 reason presentation), TC-20.10 (scope-aware empty approvals state), TC-21.x (audit view/export), TC-22.x (report view states), TC-23.1 (auditor navigation incl. the skip-link → content tab-order invariant), plus all Playwright/vitest/axe-core and `make lint` checks (NFR-24).

### 0.5 Shared precondition (all console scenarios)

BrowserPilot stack is up (`make up-test` with a scoped `COMPOSE_PROJECT_NAME` per plan decision D-4); accounts `olivia` (operator) / `rita` (auditor) exist per `tests/fixtures/compose-test.env`; the branch contains only presentation-layer changes described in PRD 3.9.

---

## UC-1: Operator Navigates the Modernized Console (Token System + Nav Shell Across All Eight Routes)

**Actor**: Operator (Olivia)
**Preconditions**: Shared precondition 0.5; Olivia is logged in.
**Trigger**: Operator visits each of the eight routes of 0.2 in sequence.
**Related**: FR-69, FR-70, FR-71, FR-72, FR-76, FR-77, FR-78, NFR-19, NFR-20, AC-32, AC-33; must not break TC-1.1 (nav shows submit, approvals, audit).

### Primary Flow
1. Operator opens `/tasks`, then `/tasks/new`, then a `/tasks/<id>`, its `/tasks/<id>/verification`, `/approvals`, an `/approvals/<id>`, and `/audit`.
2. Every route renders exclusively from the extended token system (`tokens.css` spacing/type-rhythm/elevation scales via `globals.css` utility classes) — no inline `style` attributes (CSP makes them impossible), no raw hex/rgb outside `tokens.css` (FR-69, AC-33).
3. All ids, hashes, timestamps and amounts render in the mono stack with `font-variant-numeric: tabular-nums` (FR-70); type stays inside the declared 12–18 px band.
4. The refined nav shell (skip link, `Nav`, page header) presents the same links, same accessible names, same DOM order — nav still after `main`, lifted with flex `order` (FR-77).
5. The 3px status rail remains the primary per-row state affordance on every list; rail and badge color semantics are unchanged (FR-72).

**Postconditions**: The console reads as one modernized machine-status panel within its strict-monochrome identity; zero DOM-contract changes (FR-78); the full existing suite passes unmodified (NFR-24).

### Alternative Flows
- **UC-1-A1: Auditor navigates the same eight routes** — Rita sees every surface modernized identically; no submit/cancel/decision controls rendered; no secrets anywhere. This is TC-23.1 restated under the new visuals — it must pass with its assertions unchanged.
- **UC-1-A2: Dev runs the build-time token-authority check** — static grep of the diff (AC-33): no raw hex colors or `style=` attributes in frontend changes outside `tokens.css`/`globals.css`; no router/module file changed; no new npm/pip dependencies or webfonts (NFR-19).

### Error Flows
- **UC-1-E1: Unauthenticated visit to any console route** — redirect to `/login` (behavior unchanged from MVP, TC-1.1/TC-19.7); the login page itself renders with the new token system (UC-9).

### Edge Cases
- **UC-1-EC1: Narrow viewport** — every console route renders at a 375 px viewport with no page-level horizontal scroll; a table may scroll inside its own container (NFR-23). A visual capture per route at 375 px exists in the evidence set (AC-31).
- **UC-1-EC2: Dark-ambient contrast** — body text on each surface, and each state color (`--state-ok/warn/err/info`) on its tint and on the base background, compute ≥ 4.5:1 (body) / ≥ 3:1 (large text and UI components) in the console's dark theme (NFR-21, AC-34); axe-core reports zero new violations on each route.
- **UC-1-EC3: Polling cost unchanged** — the modernized pages issue the identical request pattern as before this feature (2 s polling on live surfaces, no new fetch paths, no hydration warnings, no introduced CLS on the eight routes) (NFR-20); measured by the existing FR-41/NFR-17 timing assertions (TC-19.11) passing unmodified.

### Data Requirements
- **Input**: authenticated session (olivia or rita); route URLs.
- **Output**: rendered pages only — no server-side state change.
- **Side Effects**: none (presentation-only).

---

## UC-2: Operator Scans the Task List (Sticky Headers, Refined Rows, Loading Skeleton)

**Actor**: Operator
**Preconditions**: Shared precondition 0.5; the `tasks` table holds a list long enough to scroll (> one viewport of rows) or is empty, per scenario.
**Trigger**: Operator opens `/tasks`.
**Related**: FR-72, FR-73, FR-74, FR-75, NFR-22; must not break TC-19.1 (row contents), TC-19.4 (filter subsets/order).

### Primary Flow
1. On initial fetch the list area renders a loading skeleton built from surface tokens only — not blank space (FR-73).
2. Content replaces the skeleton instantly on arrival; nothing animates data arrival (design.md motion rule preserved); only the skeleton's own pending indicator may animate, within motion tokens (FR-73).
3. Each row shows ID, instruction snippet, status badge, created time as before (TC-19.1), with a refined hover affordance at class level only and its 3px status rail (FR-72).
4. Operator scrolls the long list: column headers stay sticky within the scroll container while rows scroll under them (FR-72).

**Postconditions**: Same data, same DOM contracts, same poll cadence — modernized presentation only.

### Alternative Flows
- **UC-2-A1: Filtered subset view** — operator filters by status/profile/review-flag; the sticky-header table renders the correct subset with the same rail semantics (TC-19.4 unmodified).
- **UC-2-A2: Reduced-motion session** — with `prefers-reduced-motion: reduce`, the skeleton's pending indicator does not animate; every motion this feature adds is disabled; content still swaps in instantly (FR-73, NFR-22, AC-37).

### Error Flows
- **UC-2-E1: Failed initial load** — with the API stopped or returning 500 at fetch time, the list renders the FR-75 error state naming the failure and its fix (retry control + what to check), consistent with FR-48 presentation; NO empty-state or empty-table markup is present. Canonical scenario and worker-visible proof: UC-11. (TC-19.10's reason-presentation must remain intact.)

### Edge Cases
- **UC-2-EC1: Empty list** — a genuinely empty result shows the refined empty state that invites the relevant action: "New task" (FR-74). This is distinct from UC-2-E1 in markup and copy — provable by DOM check (UC-11-EC1).
- **UC-2-EC2: Skeleton burst timing** — if content arrives faster than one frame, no skeleton flash regression (no hydration warning, no introduced CLS) (NFR-20).

### Data Requirements
- **Input**: task rows via the existing `GET /api/tasks` polling path.
- **Output**: rendered list. Side effects: none.

---

## UC-3: Operator Follows a Live Task (Step Timeline, Reconnect, Failure Presentation)

**Actor**: Operator
**Preconditions**: Shared precondition 0.5; a scripted run is in progress or a terminal task exists.
**Trigger**: Operator opens `/tasks/<id>` for a running task.
**Related**: FR-73, FR-75, NFR-17/NFR-20 (unchanged), TC-19.2/19.11; must not break TC-19.5 (reconnecting), TC-19.8 (40 steps), TC-19.10 (FR-48 codes).

### Primary Flow
1. Initial fetch shows the detail/step-trail skeleton (FR-73); content swaps in instantly.
2. The step timeline renders each step with its action chip, validation verdict, approval status and execution result — same DOM contracts as MVP; refined at class level (FR-78).
3. New steps appear on the 2 s poll with no reload and no animation on arrival; cursor fetch loses/duplicates nothing (TC-19.2, TC-19.11 unmodified).
4. Terminal state shows the FR-48 failure reason or the verification link exactly as TC-19.10 specifies — the restyle may improve hierarchy but must not reword or hide the code+human text.

**Postconditions**: Operator can follow the task end-to-end from the modernized UI alone (UC-19 of the MVP doc, presentation-refreshed).

### Alternative Flows
- **UC-3-A1: `PENDING` "extracting parameters" indication** — the header shows the extracting indication, queue position and params block with the new type/rhythm, content unchanged (TC-19.1).

### Error Flows
- **UC-3-E1: Poll failure under new visuals** — api unavailable for 3 polls: after two consecutive failures the polling status shows "Reconnecting…" with the same behavior and recovery semantics as TC-19.5 (bounded backoff, cursor fetch returns all missed steps) — the treatment is restyled, the state machine is not.
- **UC-3-E2: Initial detail load failure** — error state per FR-75, never an empty step trail (see UC-11).

### Edge Cases
- **UC-3-EC1: 40-step timeline** — renders and scrolls with order preserved under the sticky/space-token layout (TC-19.8 unmodified).
- **UC-3-EC2: `WORKER_INTERRUPTED` presentation** — "Interrupted; operator review required" plus the flagged `outcome_unknown` step with its approved payload and `task_records` remain fully visible with the diff-highlight color still the loudest thing on the page (strict-monochrome rule; TC-19.10).

### Data Requirements
- **Input**: task ID; steps by cursor (existing endpoints).
- **Output**: rendered trail. Side effects: none.

---

## UC-4: Operator Decides From the Modernized Approval Queue and Card

**Actor**: Operator
**Preconditions**: Shared precondition 0.5; at least one pending approval (for the empty-state variant, none).
**Trigger**: Operator opens `/approvals`, then an `/approvals/<id>`.
**Related**: FR-72, FR-73, FR-74, FR-75, FR-76; must not break TC-20.1 (queue contents/hash echo/CSRF decision call), TC-20.10, TC-20.11, TC-20.12, TC-20.13, TC-20.14.

### Primary Flow
1. Queue initial fetch shows the skeleton; content swaps instantly.
2. The queue table renders with sticky headers and per-row status rails; each pending item shows task, kind, action type, target, exact values, step, expiry countdown (TC-20.1).
3. Operator opens the card: every hashed field on the mono fingerprint strip, `[secret:<ref>]` chips via `SecretChip`, param-diff rows with `.diff-mismatch` highlight — all semantics unchanged, hierarchy refined (FR-78).
4. Operator clicks Approve (or Reject): the decision buttons still echo the `payload_hash`; the decision call, 409 mappings and history behavior are byte-for-byte the MVP contract (UC-6/UC-20 of the MVP doc).

**Postconditions**: Decision recorded; task view resumes within ~2 s polling as before (TC-20.1).

### Alternative Flows
- **UC-4-A1: Reject path** — reject renders the same restated history/FAILED presentation as TC-20.2.
- **UC-4-A2: Auditor views the queue** — read-only; controls absent/disabled exactly as TC-20.7; the DB refusal (TC-23.3) is untouched by this feature.

### Error Flows
- **UC-4-E1: Queue or card load failure** — FR-75 error state naming the failure and its fix; NEVER the empty-queue state, never a card with missing fields (see UC-11; distinct-markup assertion UC-11-EC1).
- **UC-4-E2: Expired/cancelled/stale-hash decision responses** — 409 presentations ("expired", "cancelled", refresh-without-failing) render with the refined error styling; mapping logic and copy semantics unchanged (TC-20.5, TC-20.8, TC-20.9).

### Edge Cases
- **UC-4-EC1: Empty queue (scope-aware copy preserved)** — the empty state states the actual query scope exactly as the invariant established for TC-20.10 (behavior from commit 4862218) and invites the relevant next action (FR-74). An unfiltered empty queue must not read as "nothing pending for you" when a filter was applied — this is a product invariant, not decoration.
- **UC-4-EC2: 2000-char value** — visual truncation with expander keeps the full value and hash reachable (TC-20.12).
- **UC-4-EC3: Mismatch highlight in monochrome** — amount `4500.00` vs params `450.00`: the `.diff-mismatch` highlight is instantly loud precisely because nothing else carries color (design.md signature; TC-20.13 never auto-rejects).

### Data Requirements
- **Input**: approvals list, approval detail, decision (existing endpoints).
- **Output**: updated status via the existing DB-guarded path. Side effects: audit events (unchanged).

---

## UC-5: Keyboard-Only Approval Walkthrough Under the New Focus Treatment

**Actor**: Operator (keyboard only — no pointer)
**Preconditions**: Shared precondition 0.5; a task can be submitted and reaches an approval; mock app reachable.
**Trigger**: Operator performs the full AC-36 walkthrough using only Tab/Enter/Escape.
**Related**: FR-76, FR-77, NFR-21; must not break TC-23.1 (tab-order invariant), TC-1.1.

### Primary Flow
1. At `/login` the focus order is skip-link → content controls → nav (nav lifted by flex `order`, after `main` in DOM — FR-77); every focused element shows the single `focus-visible` treatment (`2px solid var(--accent)` or token equivalent) at every moment — no step of the walkthrough has an unfocusable or invisibly-focused control (FR-76).
2. Operator submits the Acme task via `/tasks/new` (UC-8 flow) keyboard-only.
3. On reaching `/approvals`, operator tabs to the card and activates Approve with the hash echo — decision accepted (same endpoint contract as TC-20.1).
4. Operator opens the task's `/tasks/<id>/verification` report keyboard-only.
5. Focus order matches the skip-link → content invariant end-to-end (AC-36); the axe-core keyboard/focus checks stay green (NFR-21).

**Postconditions**: The complete loop — login → submit → approve → report — is achievable with keyboard only under the modernized styling.

### Error Flows
- **UC-5-E1: No weakened focus rules** — if any new CSS rule removes or weakens `:focus-visible` anywhere on the eight routes, that is a feature defect even if every functional test passes (FR-76 negative condition; verified by the computed-style/focus captures of UC-12).

### Edge Cases
- **UC-5-EC1: Reduced motion + keyboard** — with `prefers-reduced-motion`, focus transitions are instant; nothing animates; the walkthrough still completes (NFR-22).

### Data Requirements
- **Input**: keystrokes only. Output/side effects: identical to the mouse-driven flows of UC-4/UC-8.

---

## UC-6: Auditor Reviews the Modernized Audit Log and Export (Substance Unchanged)

**Actor**: Auditor (Rita)
**Preconditions**: Shared precondition 0.5; audit events exist for a completed task.
**Trigger**: Rita opens `/audit`.
**Related**: FR-72, FR-73, FR-75; must not break TC-21.1, TC-21.7, TC-21.9, TC-23.1, TC-23.2.

### Primary Flow
1. Initial fetch shows the skeleton; content swaps instantly.
2. The events table has a sticky header within its scroll container; rows carry the unchanged sequence ordering by `(task, seq)` (TC-21.8) and the 3px state rails where state-bearing.
3. Rita opens an event detail (redacted payload in mono, tabular-nums); hash-chain fields display via `HashDisplay` unchanged (TC-21.9).

**Postconditions**: Audit review is faster to scan; zero difference in what can be reconstructed (TC-23.2).

### Alternative Flows
- **UC-6-A1: Export view unchanged in substance** — the JSON export path, headers, and offline chain fields are untouched by this feature (TC-21.3, TC-21.9, TC-21.10 unmodified); any UI around export is class-level only.
- **UC-6-A2: Filter combination views** — task + actor + event-type subsets render in the sticky-header table with identical results (TC-21.2/TC-21.4 semantics unchanged).

### Error Flows
- **UC-6-E1: Load failure** — FR-75 error state; never an empty audit table (see UC-11).

### Edge Cases
- **UC-6-EC1: Filter matching nothing** — refined scope-aware empty state (what was searched), export still `[]` (TC-21.7); never conflated with UC-6-E1 (UC-11-EC1 markup proof).

### Data Requirements
- **Input**: query params (existing endpoints). Output: rendered table / JSON. Side effects: none new (export audit event behavior unchanged).

---

## UC-7: Verification Report View Under the New Presentation

**Actor**: Operator, Auditor
**Preconditions**: Shared precondition 0.5; tasks exist in the states exercised by TC-22.4.
**Trigger**: User opens `/tasks/<id>/verification`.
**Related**: FR-72, FR-73, FR-75; must not break TC-7.x (report content produced by the verifier path is untouched), TC-22.1–22.8, TC-7.20 (double-trigger idempotence is a backend behavior this feature cannot affect — a diff touching it is a defect).

### Primary Flow
1. Initial fetch shows the skeleton; content swaps instantly.
2. A `SUCCEEDED` report shows per-record expected vs actual, pass/fail, timestamp, verifier identity, overall `pass` — the verification-check table has a sticky header; the diff highlight remains the only chromatic element (TC-22.1).
3. Safety-violation banner (non-draft invoice) stays prominent under the new token hierarchy (TC-22.3, SI-4 presentation invariant).

**Postconditions**: Verdict semantics identical; "verified-by-database" stays unmistakable at a glance (design.md page-job).

### Error Flows
- **UC-7-E1: Report load failure** — the FR-75 error state renders; the surface NEVER shows an empty report section or an "unknown verdict" (FR-75 names this exact prohibition; see UC-11).
- **UC-7-E2: Pending / no-report states** — 409 `VERIFICATION_PENDING` and 404 `VERIFICATION_NOT_AVAILABLE` present "verification pending" / "no report" wording per TC-22.4/TC-22.6, restyled only; "no report" is never rendered as an empty pass.

### Edge Cases
- **UC-7-EC1: Whitespace/unicode mismatches** — expected-vs-actual display keeps visible markers exactly as TC-22.7; monochrome mismatch highlight carries the meaning.

### Data Requirements
- **Input**: task ID. Output: report rendering. Side effects: none.

---

## UC-8: Operator Submits a Task From the Modernized New-Task Form

**Actor**: Operator
**Preconditions**: Shared precondition 0.5; profile "mock business app" configured.
**Trigger**: Operator opens `/tasks/new` and submits the Acme instruction.
**Related**: FR-70, FR-71, FR-76; must not break TC-1.9 (body cap), TC-2.x (params/scope), TC-2.20-pattern field-validation cases.

### Primary Flow
1. The form renders from the token system: 13 px body labels, 14 px emphasis on the primary action, focus-visible ring on every field and control.
2. Operator types the instruction, selects the profile, submits; the POST contract and 201-within-500 ms timing are untouched; UI navigates to the live task view (UC-3) showing `PENDING` with the extracting indication.

**Postconditions**: Task persisted `PENDING` exactly as in MVP; only the form's presentation differs.

### Error Flows
- **UC-8-E1: Client/server validation errors** — schema rejections (length caps, unknown profile) render with the FR-75-consistent fix-stating presentation adjacent to the field; status codes and messages unchanged (TC-21.4-style 422 detail presentation refreshed).

### Edge Cases
- **UC-8-EC1: Long instruction** — textarea behaves and escapes as before (TC-19.9 XSS-negative behavior is DOM-level, unaffected by class changes).

### Data Requirements
- **Input**: instruction, profile. Output: 201 task ID. Side effects: task row + audit (unchanged).

---

## UC-9: Authentication Through the Modernized Login Page

**Actor**: Operator, Auditor
**Preconditions**: Shared precondition 0.5; users `olivia`/`rita` exist.
**Trigger**: Unauthenticated user lands on `/login`.
**Related**: FR-71, FR-76, FR-78; must not break TC-1.1, TC-1.3, TC-1.4, TC-1.7.

### Primary Flow
1. The login page renders with the token system and the refined nav-less shell; focus starts on the content per the skip-link invariant when applicable.
2. Olivia submits credentials; the same session/CSRF/cookie contract executes (TC-1.2 untouched at the API layer); redirect to `/tasks`.

### Alternative Flows
- **UC-9-A1: Auditor login** — Rita logs in; read-only nav renders modernized, controls absent (TC-1.3).

### Error Flows
- **UC-9-E1: Invalid credentials** — the identical generic 401 message renders in the FR-75-consistent error treatment; no enumeration difference between wrong-password and unknown-user (TC-1.4 timing/message contract).
- **UC-9-E2: Throttled login** — the 429 `LOGIN_THROTTLED` state presents its locked message and `Retry-After` with the error-state treatment; counter/lock behavior unchanged (TC-1.7).
- **UC-9-E3: Pre-hydration submit** — the fix from commit 1c20b14 (failed pre-hydration submits post instead of leaking credentials in a GET) still holds: a modernized form must not reintroduce a GET fallback (URL query never carries credentials; verify by network inspection).

### Edge Cases
- **UC-9-EC1: Password field** — no autofill/visibility affordance change that would expose the value; secrets never render (NFR-1 unchanged).

### Data Requirements
- **Input**: username, password. Output: session cookie (unchanged). Side effects: auth audit events (unchanged).

---

## UC-10: Worker Drives the Restyled Mock App With a Frozen DOM

**Actor**: Worker (automated), Dev (verifying), Agent (proposing — behavior unchanged from MVP)
**Preconditions**: Shared precondition 0.5 plus mock app on this branch (CSS/template-only restyle, FR-79); Acme scenario seeded.
**Trigger**: The scripted provider runs the full Acme workflow against the restyled mock app.
**Related**: FR-79, FR-80, FR-81, NFR-19; must not break TC-3.x/TC-4.x/TC-5.x (worker steps against the mock app), TC-7.x (verification reads), TC-10.x (login/MFA/captcha/denied pages), the E2E tracer (`make tracer`).

### Primary Flow
1. Worker logs into the mock app's restyled login (frozen ids/names), navigates dashboard → customers list → customer detail/new → jobs → invoices, executing the same typed actions against the same selectors as before the restyle.
2. Every frozen selector in inventory 0.3 resolves on every page — the restyle changed only `<style>` content (and any FR-80-justified additive hooks invisible to tests); record creation, `#q` search, and `nav.pager` pagination all behave identically.
3. The task reaches `VERIFYING` and `SUCCEEDED` through the unchanged verifier path (TC-7.1) — proof that the restyle did not disturb the automation or data contracts.

**Postconditions**: Full Acme run identical in steps, DB rows, and audit sequence to the pre-restyle baseline (determinism, NFR-12 of MVP).

### Alternative Flows
- **UC-10-A1: Mock-app error/alert rendering restyled** — a validation failure renders `.field-error`, and login failure / MFA / captcha / denied pages render `.alert` and the `injected` note, all with unchanged text and structure (TC-10.x); the indicators are perceivable and meet AA contrast on the light theme (FR-81, AC-34).

### Error Flows
- **UC-10-E1: DOM-freeze verification** — after the restyle, an automated inventory check resolves every selector of 0.3 on each listed page (count, tag, id, class, visible text unchanged). Any diff under `tests/` or `docs/qa/` attributable to the restyle is a DEFECT of this feature, not an outcome (FR-80, NFR-24) — surfaced by AC-32's "no test-file diffs" check and AC-33's template-diff grep (only `<style>`/inline-partial changes; no router/module file touched).

### Edge Cases
- **UC-10-EC1: Identity separation** — side-by-side captures show the mock app is a credible contemporary light-theme back-office SaaS that does NOT resemble the BrowserPilot console in palette, density, or typography treatment; the deliberate contrast reads on screen (FR-81, AC-31).
- **UC-10-EC2: CSS delivery constraint** — all mock-app CSS lives in `base.html`'s `<style>` block (or Jinja style partials rendered inline at template-render time); no new route, mount, or static-file handling exists — a request for any hypothetical CSS path 404s (FR-79, PRD 3.7).
- **UC-10-EC3: Mock-app responsive** — every mock-app page renders at 375 px without page-level horizontal scroll (NFR-23).

### Data Requirements
- **Input**: worker actions on restyled pages. Output: unchanged DB rows in the mock DB. Side effects: none beyond the MVP's (restyle adds no behavior).

---

## UC-11: Load-Failure Invariant — Failure Never Renders as Absence (Cross-Surface, Worker-Visible Proof)

**Actor**: Dev (injects faults), Operator/Auditor (views surfaces); the proof is asserted by the E2E test run, not by a human
**Preconditions**: Shared precondition 0.5; the fault-injection facilities of the existing suite are available (AC-35: api stopped or forced 500 at initial load).
**Trigger**: Each async surface of 0.2 is opened for the first time while the API is failed.
**Related**: FR-75 (the product invariant restated as a UI requirement), FR-48 consistency; must not break TC-19.5, TC-19.10, TC-20.4/20.10, TC-21.4, TC-22.4/22.6.

### Primary Flow
1. Dev fails the api (container stopped, or a fixture forcing 500 at initial load).
2. On each of the five async surfaces — task list, task detail step trail, approval queue and detail, audit log, verification report — the page renders the FR-75 error state: it names the failure, states the fix (retry control and what to check), and matches the FR-48 failure-reason presentation already in place.
3. E2E assertion on every surface: the error-state markup is present AND no empty-state markup exists on the page — never an empty list, never an empty step trail, never a blank verification section, never an "unknown verdict" (AC-35).
4. Dev restores the api; the retry control (or the next poll on live surfaces) reloads the surface to its normal content; skeletons do not reappear for poll refreshes (skeletons cover initial fetch only, NFR-20).

**Postconditions**: "The data did not load" is always visually distinguishable from "there is nothing here" on every console surface, with a stated next action.

### Error Flows
- **UC-11-E1: Partial load failure (verification pending vs failed)** — a report fetch that returns 409/404 renders the "verification pending" / "no report" states of UC-7-E2 — those are server-stated states, not FR-75 error states, and must not be replaced by the generic load-failure treatment (TC-22.4 wording preserved).

### Edge Cases
- **UC-11-EC1: Markup-level distinguishability** — for each surface, a DOM assertion distinguishes all three states: content, empty (FR-74, action-inviting, scope-aware), error (FR-75, fix-stating). The empty vs error pair for the approvals queue is the highest-risk case because of the scope-aware invariant (TC-20.10) — a load failure must never borrow the empty state's markup even while restated.
- **UC-11-EC2: Error state contrast** — the error treatment uses `--state-err`/`--state-err-on` tokens meeting AA on its surface (NFR-21) and remains perceivable under `prefers-reduced-motion` and at 375 px (no icon-only error signaling — text carries the fix, per design.md ban-list).

### Data Requirements
- **Input**: fault-injection configuration; surface URLs.
- **Output**: rendered error state; zero server-side change.
- **Side Effects**: none — fault injection uses only the existing suite facilities.

---

## UC-12: Demo Viewer Captures the Visual-Evidence Chain and Governance Stays Consistent

**Actor**: Demo Viewer (captures), Dev (governance checks)
**Preconditions**: Shared precondition 0.5; branch base commit `58e14d6` available for the "before" set (AC-31).
**Trigger**: Acceptance-evidence pass for this feature.
**Related**: FR-82, AC-31, AC-34, AC-37, AC-38, NFR-22.

### Primary Flow
1. Demo Viewer captures "before" screenshots from branch base `58e14d6` and "after" screenshots from this branch: the eight console routes at 1280 px AND at 375 px, and the mock-app dashboard, customers list/detail, jobs list/detail, invoices list/detail, and login at 1280 px; committed under `docs/design/ui-modernization/` (AC-31).
2. A reduced-motion capture on each async surface confirms no animation runs, including skeleton indicators (AC-37, NFR-22) — e.g. double-frame captures across the skeleton→content swap show an instant transition.
3. Dev records the computed foreground/background contrast pairs (console body-on-surface, each state color on tint and base background; mock-app text and state colors) at ≥ 4.5:1 / ≥ 3:1 in both themes, alongside a zero-new-violations axe-core run on each listed route (AC-34).

**Postconditions**: The evidence set exists, is committed, and shows the feature delivered within the declared identity.

### Error Flows
- **UC-12-E1: Governance drift is a defect** — the `.claude/rules/design.md` amendment and `tokens.css` are committed together within this feature; every token design.md names is defined in `tokens.css` and vice versa (AC-38, FR-82); a stray raw hex value or magic spacing literal in component CSS is a BUILD-TIME detectable defect — surfaced by `make lint` / the AC-33 static grep, and it must fail the gate rather than reach review (FR-69 ban-list extension).

### Edge Cases
- **UC-12-EC1: No parallel system** — the evidence review confirms no second token system, no inline styles, no external CSS pipeline was introduced (C12-adjacent hygiene; design.md stays the single source of truth alongside `tokens.css`).
- **UC-12-EC2: Evidence completeness check** — a route or mock-app page missing from the capture matrix (8 console routes × 2 widths, 7 mock pages at 1280) makes AC-31 unmet; Dev checks the manifest before the gate passes.

### Data Requirements
- **Input**: branch base and head; captures; axe run; contrast computations.
- **Output**: committed files under `docs/design/ui-modernization/`; amended `design.md`/`tokens.css` (governance, not runtime).
- **Side Effects**: none on the running system.

---

## Traceability Summary (PRD §3 → this document)

| PRD item | Scenario(s) |
|---|---|
| FR-69, FR-70, FR-71 | UC-1 (primary, A2), UC-8, UC-9 |
| FR-72 | UC-1 step 5, UC-2 steps 3-4, UC-4 step 2, UC-6 step 2, UC-7 step 2 |
| FR-73 | UC-2, UC-3, UC-4, UC-6, UC-7 primaries; UC-2-A2 (reduced motion) |
| FR-74 | UC-2-EC1, UC-4-EC1, UC-6-EC1 |
| FR-75 | UC-2-E1, UC-3-E2, UC-4-E1, UC-6-E1, UC-7-E1/E2, **UC-11 (canonical, AC-35 proof)** |
| FR-76 | UC-1 (primary), UC-5 (whole), UC-5-E1 |
| FR-77 | UC-1 step 4, UC-5 (AC-36 walkthrough), TC-23.1 preserved |
| FR-78 | UC-1 postconditions; every "must not break" line |
| FR-79, FR-80 | UC-10 (primary, E1, EC2) |
| FR-81 | UC-10-A1, UC-10-EC1, UC-1 step 5 (contrast between apps) |
| FR-82 | UC-12-E1, UC-12-EC1 |
| NFR-19 | UC-1-A2, UC-10-EC2 |
| NFR-20 | UC-1-EC3, UC-2-EC2, UC-11 step 4 |
| NFR-21 | UC-1-EC2, UC-5 step 5, UC-10-A1, UC-11-EC2, UC-12 step 3 |
| NFR-22 | UC-2-A2, UC-5-EC1, UC-12 step 2 |
| NFR-23 | UC-1-EC1, UC-10-EC3 |
| NFR-24 | UC-0.4 register; UC-10-E1; every scenario's must-not-break line |
| AC-31…AC-38 | UC-12 (31, 34, 37, 38), UC-1-A2 (33), UC-0.4/all (32), UC-11 (35), UC-5 (36), UC-2/UC-4/UC-11 (37 states) |

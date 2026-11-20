# Use Cases: mistral-redesign — Visual-identity redesign of both UI surfaces (mistral.ai language)

> Based on [PRD](../PRD.md) — Section 4 "mistral-redesign"
>
> Created 2026-11-20: UC-1 through UC-11 for the mistral-redesign feature (presentation-only re-skin of the Next.js operator/auditor console and the mock business app into the mistral.ai language). No prior use-case file covers this feature; the sibling `ui-modernization_use_cases.md` (its UC-1..12 series) is the baseline whose final state (commit `726ed3f`) is this feature's "before". These IDs are a NEW series; scenario syntax is shared with the siblings but `UC-n` here always means mistral-redesign.

This document is the single source of truth for E2E and QA mapping of the visual-identity redesign. ID scheme: `UC-n` primary flow, `UC-n-A#` alternative, `UC-n-E#` error, `UC-n-EC#` edge case. Each scenario names the MVP QA cases (`TC-x.y` from `docs/qa/browserpilot-mvp_test_cases.md`) it must NOT break — the entire 585-case behavioral suite passes with zero behavioral assertion weakened; the only permitted test edits are the FR-94 presentation-fact re-anchorings (NFR-30, AC-44); within TC-10.x the split between the zero-edit governance set and the single sanctioned re-anchor (TC-10.7) is defined in §0.5.

**Explicit non-flows (global, applies to every UC below):** this feature changes ZERO behavior. No API, DB schema, migration, state-machine, guard, auth, session/CSRF, worker, orchestrator, verifier, or model-path change (NFR-25, PRD 4.7/4.8). No new dependencies or webfonts (NFR-27). No dark theme — the warm paper ground is the confirmed, paper-only decision (Decision 1); light-sensitivity accommodation is limited to reduced motion and contrast, not an alternate theme. **Behavior parity is the invariant**: every UC's postconditions carry "DOM/behavior contracts unchanged except re-anchored presentation facts".

---

## 0. Conventions, Shared Definitions, and Preconditions

### 0.1 Actors

| Actor | Meaning |
|-------|---------|
| Operator | Olivia — authenticated human, role `operator`. Submits tasks, decides approvals. |
| Auditor | Rita — authenticated human, role `auditor`. Read-only. |
| Dev | Developer/Designer — runs `make lint`, the static-grep and CSS style guards, the frozen-DOM inventory, the token-parity test, the FR-94 re-anchoring, and the design.md governance checks. |
| Harness | Automated verification harness — Playwright E2E specs, axe-core runs, contrast computation, view-transition and reduced-motion captures, and the before/after evidence-capture pass (FR-95). |
| Worker | Browser worker (Playwright) driving the mock app mid-task — unchanged product behavior; its navigation contracts must still pass against the restyled, DOM-frozen pages (FR-93, NFR-30). |
| System | The console frontend (token/class/CSS layer) and the mock-app template style layer. No backend process participates in this feature beyond what Section 2 already defines. |

### 0.2 The new identity (the five user-confirmed decisions, restated as observable facts)

- **Paper ground (Decision 1 / FR-84):** base background `oklch(0.982 0.005 85)`, white raised surfaces, near-pure-black ink with 60% (`muted`) and 40% (`faint`) opacity steps, `1px` hairline borders at `oklch(0 0 0 / 0.08)`, flat surfaces — `--elev-1`/`--elev-2` only on overlays (menus, modals), never on cards.
- **Editorial density (Decision 2 / FR-86):** page titles ~32 px / 700 weight / −0.02em tracking, section headings ~24 px, body 15–16 px, sentence case everywhere, uppercase letter-spaced section labels retired; ids/hashes/timestamps/values stay system mono with `font-variant-numeric: tabular-nums`.
- **State-color law (Decision 3 / FR-85):** the six oklch hues are the ONLY chromatic color on either surface — `proposed=violet`, `waiting=amber`, `approved=azure`, `verified=teal`, `failed=coral`, `neutral=slate` — each with an `-on` partner and `-tint` wash, AA-tuned for paper. Mistral brand orange-red is never chrome; coral is the one loud hue, reserved for failure. The **3px status rail** (FR-91) stays the signature per-row affordance.
- **Component vocabulary (Decision 4 / FR-87, FR-88):** pill buttons (`border-radius: 999px`, 1px ink border, invert on hover; primary = ink-filled pill); flat hairline bento panels; `/login` carries the editorial hero.
- **Motion (Decision 5 / FR-89):** exactly ONE orchestrated route-transition fade (View Transitions API) on the console; off under `prefers-reduced-motion`; hover/focus-only otherwise; nothing animates data arrival (polling updates apply instantly — unchanged FR-41/NFR-17 rule).

### 0.3 Console surfaces (FR-90 — the eight routes of design.md §Preview)

`/login`, `/tasks`, `/tasks/new`, `/tasks/<id>`, `/tasks/<id>/verification`, `/approvals`, `/approvals/<id>`, `/audit`. Async surfaces: task list, task detail/step trail, approval queue and detail, audit log, verification report.

### 0.4 Mock-app frozen-DOM inventory (FR-93 — byte-identical OUTSIDE the `<style>` block)

Header nav links; `table`/`th`/`td` structures on the customers/jobs/invoices list pages; the `#q` search input; `.alert`; `.field-error`; `nav.pager`; the `<dt>`/`<dd>` detail pairs; pagination link markup; the `injected` note. Mock-app pages in scope: dashboard, login, and customers/jobs/invoices × list/new/detail. The ONLY editable location is the single `<style>` block in `mock_app/src/mock_app/ui/templates/base.html` — no per-template style blocks anywhere (architecture review Condition 1: TC-10.8 hard-asserts the mock_app diff is EXACTLY `base.html`, so any other template edit — a direct `<style>` in customers.html et al., or a Jinja include inside one, also banned by TC-10.10 — is a defect, not a variant).

### 0.5 Must-not-break register (global)

No scenario may break ANY of the 585 MVP behavioral cases. Load-bearing call-outs: TC-1.1–1.4/1.7 (login/nav/throttle), TC-2.x (submission/params), TC-3.x/4.x/5.x (worker steps vs mock app), TC-7.x (verification), TC-10.x (mock-app login/MFA/captcha/denied pages — see the TC-10.x register note below), TC-19.x (task list/live view, incl. TC-19.5 reconnecting, TC-19.8 40 steps, TC-19.10 FR-48 codes), TC-20.10 (scope-aware empty approvals state), TC-21.x (audit/export), TC-22.x (report states), TC-23.1 (skip-link → content tab-order invariant), the frozen-DOM inventory test, the mock-app CSS static guard, `frontend/tests/unit/token_parity.test.ts`, axe-core, and `make lint`. A test that only passed because it asserted a stale old-identity presentation literal (raw color, rectangular button shape, uppercase label, card shadow, graphite background) is RE-ANCHORED, never deleted or weakened (FR-94).

**TC-10.x register (Condition 2 of the architecture review — this register does NOT mean all TC-10.x are untouched):** TC-10.1, TC-10.2, TC-10.3, TC-10.8 and TC-10.10 form the **zero-edit governance set** — they pass byte-unchanged, with no edits to any file under `tests/mock_app/`. **TC-10.7 is the SOLE sanctioned re-anchor among TC-10.x**: `modernization_mock_identity.spec.ts`'s console-dark luminance assertion (console body background lum < 0.5) cannot survive the paper ground unmodified, and its re-anchor MUST replace the light-vs-dark discriminant with a different identity-separation measure — distinct chrome, structure, and base tone between the console and the mock app — preserving FR-81's intent that the two apps remain visually distinct even though both are now light. Re-anchoring TC-10.7 to a weaker or absent separation measure, or editing any member of the zero-edit governance set, is a feature defect.

### 0.6 Shared precondition (all scenarios)

BrowserPilot test stack is up (`make up-test`, scoped `COMPOSE_PROJECT_NAME` per D-4); accounts `olivia` (operator) / `rita` (auditor) per `tests/fixtures/compose-test.env`; branch is `feat/mistral-redesign` based on the ui-modernization final state `726ed3f`; changes are confined to PRD 4.9's file set (tokens.css, globals.css, class-level components/pages, the mock app's single `base.html` `<style>` block (§0.4, Condition 1), frontend test re-anchoring, design.md, docs/design evidence, plus net-new check files under `frontend/tests/`).

---

## UC-1: Operator Logs In Through the Editorial Hero

**Actor**: Operator (Olivia); Auditor (Rita, alt)
**Preconditions**: 0.6; user unauthenticated.
**Trigger**: User lands on `/login`.
**Related**: FR-86, FR-87, FR-88, FR-91 n/a, NFR-25; must not break TC-1.1, TC-1.2, TC-1.3, TC-1.4, TC-1.7, TC-23.1.

### Primary Flow
1. `/login` renders the editorial hero: large sentence-case statement headline (~32 px/700, FR-86) on the paper ground, white raised form card with hairline border (FR-84), and a pill CTA (ink-filled primary pill, FR-87). No graphite, no uppercase letter-spaced labels.
2. Focus order is skip-link → content → nav-lift (nav after `main` in DOM; the FR-77/TC-23.1 invariant survives the hero unchanged).
3. Olivia submits credentials; the same session/CSRF/cookie contract executes (NFR-25 — no auth change); she lands on `/tasks` through the single route-transition fade (FR-89).

**Postconditions**: Session established exactly as in MVP; DOM/behavior contracts unchanged except re-anchored presentation facts. Login flow behavior byte-identical at the API layer.

### Alternative Flows
- **UC-1-A1: Auditor login** — Rita logs in through the same hero; read-only nav renders at the new identity; no submit/decision controls (TC-1.3).
- **UC-1-A2: Keyboard-only login** — Tab/Enter reaches and activates every control with a visible state-tinted focus ring (NFR-28); focus is never lost on the hero layout.

### Error Flows
- **UC-1-E1: Invalid credentials** — identical generic 401 message in the error treatment (coral rail on the message panel — the page's one loud moment, FR-85); no enumeration difference vs. unknown user (TC-1.4).
- **UC-1-E2: Throttled login** — 429 `LOGIN_THROTTLED` message and `Retry-After` render with the same error treatment; counter/lock behavior unchanged (TC-1.7).
- **UC-1-E3: Pre-hydration submit** — the commit-1c20b14 fix holds: a failed pre-hydration submit still POSTs; the URL query never carries credentials under the new markup (re-anchored assertion, behavior intact).

### Edge Cases
- **UC-1-EC1: Password field** — no autofill/visibility affordance exposes the value; secrets never render (NFR-1 unchanged).

### Data Requirements
- **Input**: username, password. **Output**: session cookie (unchanged). **Side Effects**: auth audit events (unchanged).

---

## UC-2: Operator Browses the Console at the New Identity (All Eight Routes)

**Actor**: Operator
**Preconditions**: 0.6; Olivia logged in; representative data on every surface.
**Trigger**: Operator visits each route of 0.3 in sequence.
**Related**: FR-83–FR-87, FR-90, FR-91, NFR-25, NFR-26, AC-39, AC-40; must not break TC-1.1, all FR-78-style DOM contracts (ids, roles, accessible names, text content unchanged except re-anchored presentation facts).

### Primary Flow
1. Every route renders exclusively from the rewritten `tokens.css` registry via `globals.css` utilities — paper base, white raised surfaces, ink with 60/40% steps, hairline borders, flat bento panels (no shadow-on-card outside overlays). No inline `style` (CSP + eslint enforce structurally, NFR-26); no raw hex/rgb outside `tokens.css` (FR-97).
2. Type is editorial throughout: ~32 px page titles, ~24 px section headings, 15–16 px body, sentence case on every label; ids/hashes/timestamps/values stay mono + tabular-nums (FR-86).
3. Every button is a pill inverting on hover; the primary action is the ink-filled pill (FR-87). The 3px status rail remains on every task row/card/timeline node, now in the re-tuned hues (FR-91).
4. Navigations between console routes play exactly one view-transition fade (FR-89); nothing else animates.

**Postconditions**: AC-39 holds — no graphite surfaces and no uppercase letter-spaced labels remain on any route at 1280 px or 375 px; DOM/behavior contracts unchanged except re-anchored presentation facts; polling request pattern identical (NFR-20 carry-forward).

### Alternative Flows
- **UC-2-A1: Auditor browses the same routes** — Rita sees the identical identity; controls absent (read-only per TC-1.3/TC-23.1); no secrets anywhere.
- **UC-2-A2: 375 px mobile width** — every route renders without page-level horizontal scroll; the `.table-scroll` container's 640 px `min-inline-size` floor carries over: a wide table scrolls inside its own container instead of shredding columns; identifier cells (`td code.mono`, verification Record column) stay `white-space: nowrap` and never wrap mid-word (NFR-23 carry-forward, AC-39).

### Error Flows
- **UC-2-E1: Unauthenticated visit** — redirect to `/login` (behavior unchanged, TC-1.1/TC-19.7); the hero login page renders at the new identity (UC-1).

### Edge Cases
- **UC-2-EC1: State-color purity static check** — a diff scan finds no chromatic color outside the six hues, no mistral brand orange-red as chrome, and no `--state-err` (coral) used for anything but failure (AC-40, FR-85). Violation is a build-time defect, not a review note.
- **UC-2-EC2: Paper-only decision** — no dark theme exists or is gated anywhere; a light-sensitivity request is answered by this confirmed decision (non-goal above) plus reduced motion (UC-3-A2) and AA contrast (UC-10) — a dark-mode control must never appear in settings or CSS.
- **UC-2-EC3: Long ids/hashes** — mono identifier cells hold `nowrap`; a long hash pushes the table past the scroll floor rather than breaking mid-word (`.table-scroll` behavior carried over).

### Data Requirements
- **Input**: authenticated session; route URLs. **Output**: rendered pages only. **Side Effects**: none (presentation-only, NFR-25).

---

## UC-3: Operator Follows a Live Task (Timeline, Route Fade, Instant Poll Updates)

**Actor**: Operator
**Preconditions**: 0.6; a scripted run is in progress; a terminal task exists.
**Trigger**: Operator opens `/tasks/<id>` and watches it run.
**Related**: FR-86, FR-89, FR-91, NFR-29; must not break TC-19.2, TC-19.5, TC-19.8, TC-19.10, TC-19.11, FR-41/NFR-17 budgets.

### Primary Flow
1. The step timeline renders each step with its action chip, validation verdict, approval status and execution result — same DOM contracts, new identity; every node carries its 3px state rail (violet proposed → amber waiting → azure approved → teal verified / coral failed).
2. New steps arrive on the 2 s poll and apply INSTANTLY — no entrance animation, no data-arrival motion (FR-89's unchanged rule; TC-19.2/TC-19.11 pass unmodified).
3. Failure presentation shows the FR-48 code + human text exactly as TC-19.10 specifies, with the coral rail/tint; the re-anchor may move a stale literal but never rewords or hides the code.

**Postconditions**: Live-follow behavior, cursor fetch, and freshness budgets are byte-identical to MVP; only presentation facts moved.

### Alternative Flows
- **UC-3-A1: Route fade during observation** — navigating task → verification → back plays the single view-transition fade each time; no other transition fires (FR-89).
- **UC-3-A2: Reduced-motion session** — with `prefers-reduced-motion: reduce`, the route fade and every hover/focus transition this feature adds are disabled (NFR-29); navigation is instant; the task remains fully usable and the walkthrough still completes (AC-45; evidence capture in UC-11).

### Error Flows
- **UC-3-E1: Poll failure under new visuals** — API unavailable for 3 polls: after two consecutive failures the polling status shows "Reconnecting…" with identical backoff/recovery semantics (TC-19.5 unmodified); the treatment is restyled, the state machine is not.

### Edge Cases
- **UC-3-EC1: 40-step timeline** — renders and scrolls with order preserved under the editorial rhythm (TC-19.8 unmodified).
- **UC-3-EC2: View Transitions unsupported** — where the API is unavailable, navigation degrades to an instant no-op with zero layout break; reduced-motion behavior is unchanged (A5); no error state or console error appears.
- **UC-3-EC3: `WORKER_INTERRUPTED` presentation** — "Interrupted; operator review required" plus the flagged `outcome_unknown` step stay fully visible; the coral flag is the page's loudest element on paper (TC-19.10).

### Data Requirements
- **Input**: task ID; steps by cursor (existing endpoints). **Output**: rendered trail. **Side Effects**: none.

---

## UC-4: Operator Decides at the Approval Gate — the State-Color Story at a Glance

**Actor**: Operator
**Preconditions**: 0.6; at least one pending approval (none for the empty variant).
**Trigger**: Operator opens `/approvals`, then an `/approvals/<id>`, and decides.
**Related**: FR-85, FR-87, FR-91, NFR-28; must not break TC-20.1, TC-20.2, TC-20.5, TC-20.7, TC-20.8, TC-20.9, TC-20.10, TC-20.11–20.14.

### Primary Flow
1. The queue reads as one state panel: every row's rail + badge + tint tells the story without a second glance — waiting=amber (pending), proposed=violet, approved=azure, verified=teal, failed=coral, neutral=slate. Pending item shows task, kind, action type, target, exact values, step, expiry countdown (TC-20.1).
2. The ApprovalCard renders flat hairline bento panels; hashed fields on the mono fingerprint strip; `[secret:<ref>]` chips; param-diff rows — all DOM contracts unchanged; decision buttons are pills that echo the `payload_hash`.
3. Operator approves: the row transitions amber → azure (rail + badge + tint), the task resumes within ~2 s polling via the unchanged DB-guarded decision path (TC-20.1, NFR-25).

**Postconditions**: Decision, audit events, and 409 mappings byte-for-byte the MVP contract; the state-color story is the only change. DOM/behavior contracts unchanged except re-anchored presentation facts.

### Alternative Flows
- **UC-4-A1: Reject path** — the task row and history move to coral (failed) with the same `APPROVAL_REJECTED` presentation as TC-20.2; rejection remains terminal behavior.
- **UC-4-A2: Auditor views the queue** — read-only; controls absent/disabled exactly as TC-20.7; DB refusal (TC-23.3) untouched.
- **UC-4-A3: Keyboard-only decision** — tab order lands on the approve/reject pills in unchanged order; the state-tinted focus ring (NFR-28) is visible at every step; Enter activates with the hash echo.

### Error Flows
- **UC-4-E1: Queue/card load failure** — the FR-75 error state with coral rail names the failure and its fix; NEVER the empty-queue state, never a card with missing fields (canonical cross-surface proof: UC-9).
- **UC-4-E2: Expired/cancelled/stale-hash 409s** — "expired" (amber→slate), "cancelled" (slate), refresh-without-failing presentations map identically; only styling is new (TC-20.5, TC-20.8, TC-20.9).

### Edge Cases
- **UC-4-EC1: Empty queue** — scope-aware editorial copy preserved exactly (TC-20.10 invariant from 4862218): states the actual query scope and invites the next action; a filtered empty must not read as "nothing pending for you".
- **UC-4-EC2: Param diff on paper** — amount `4500.00` vs params `450.00`: the mismatch highlight is unmistakable on the warm paper ground; because nothing else is chromatic, the anomaly is instantly loud (design page-job, TC-20.13; never auto-rejects).
- **UC-4-EC3: 2000-char value** — visual truncation + expander keeps the full value and hash reachable (TC-20.12); the expander reveal uses `--duration-base` only, off under reduced motion.

### Data Requirements
- **Input**: approvals list/detail, decision (existing endpoints). **Output**: updated status via the unchanged DB guards. **Side Effects**: audit events (unchanged).

---

## UC-5: Auditor Traces History (Audit Log + Verification Report on Paper)

**Actor**: Auditor (Rita); Operator views the report too
**Preconditions**: 0.6; a completed task with full audit trail and a persisted verification report exists.
**Trigger**: Rita opens `/audit`; then `/tasks/<id>/verification`.
**Related**: FR-85, FR-86, FR-91; must not break TC-21.1–21.10, TC-22.1–22.8, TC-7.x, TC-23.1, TC-23.2.

### Primary Flow
1. The audit table renders on paper with sticky headers inside `.table-scroll`; rows keep the unchanged `(task, seq)` ordering (TC-21.8); state-bearing rows carry their rails; event detail shows redacted payloads in mono, hash-chain fields via `HashDisplay` unchanged (TC-21.9).
2. The verification report shows per-record expected vs actual, pass/fail, timestamp, verifier identity: teal (verified) on pass rows, coral on fail rows — the mismatch highlight stays unmistakable on the paper ground (TC-22.1, AC-43).
3. Rita's JSON export path, headers, and chain fields are untouched; UI around export is class-level only (TC-21.3, TC-21.10); exports stay text-truthful, no emoji/non-SVG icons (NFR-30, ban-list).

**Postconditions**: Audit reconstruction power identical (TC-23.2); "verified-by-database" reads as teal everywhere it appears. DOM/behavior contracts unchanged except re-anchored presentation facts.

### Alternative Flows
- **UC-5-A1: Filter combinations** — task + actor + event-type subsets render identically (TC-21.2/TC-21.4 semantics unchanged).

### Error Flows
- **UC-5-E1: Load failure** — FR-75 error state with coral rail; never an empty audit table, never a blank verification section, never an "unknown verdict" (see UC-9).
- **UC-5-E2: 409 `VERIFICATION_PENDING` / 404 `VERIFICATION_NOT_AVAILABLE`** — server-stated "verification pending" / "no report" wording preserved (TC-22.4/TC-22.6), restyled only; "no report" is never rendered as an empty pass, and these are NOT replaced by the generic load-failure treatment.

### Edge Cases
- **UC-5-EC1: Safety-violation banner** — a non-draft invoice finding renders in coral as the loudest element on the page (TC-22.3, SI-4 presentation invariant).
- **UC-5-EC2: Whitespace/unicode mismatches** — visible expected-vs-actual markers preserved exactly (TC-22.7); the coral highlight carries the meaning on paper.

### Data Requirements
- **Input**: query params, task IDs (existing endpoints). **Output**: rendered tables/report, JSON export. **Side Effects**: none new.

---

## UC-6: Operator Submits a Task From the Editorial New-Task Form

**Actor**: Operator
**Preconditions**: 0.6; profile "mock business app" configured.
**Trigger**: Operator opens `/tasks/new`, submits the Acme instruction.
**Related**: FR-86, FR-87; must not break TC-1.9 (body cap), TC-2.x (params/scope), the 201-within-500 ms contract.

### Primary Flow
1. The form renders on paper: 15–16 px sentence-case labels, the submit control is the ink-filled primary pill; every field shows the state-tinted focus ring when focused.
2. Operator types the instruction, selects the profile, submits; POST contract unchanged; the UI routes to `/tasks/<id>` through the single fade, showing `PENDING` with the extracting indication and queue position (TC-19.1 content).

**Postconditions**: Task persisted `PENDING` exactly as in MVP; only presentation differs. DOM/behavior contracts unchanged except re-anchored presentation facts.

### Error Flows
- **UC-6-E1: Validation errors** — schema rejections (length caps, unknown profile) render fix-stating copy adjacent to the field, coral rail; status codes and messages unchanged (FR-75-consistent).

### Edge Cases
- **UC-6-EC1: Long instruction** — textarea behavior/escaping unchanged (TC-19.9 XSS-negative is DOM-level, unaffected by class changes).

### Data Requirements
- **Input**: instruction, profile. **Output**: 201 task ID. **Side Effects**: task row + audit (unchanged).

---

## UC-7: Worker Drives the Mistral-Restyled Mock App — DOM Frozen Byte-Identical

**Actor**: Worker (automated, mid-task); Dev (verifying)
**Preconditions**: 0.6; mock app on this branch with the base.html-`<style>`-block-only restyle (FR-92, §0.4); Acme scenario seeded.
**Trigger**: The scripted provider runs the full Acme workflow against the restyled mock pages.
**Related**: FR-92, FR-93, FR-81 (identity-distinct carry-forward), NFR-30, AC-41; must not break TC-3.x/TC-4.x/TC-5.x, TC-7.x, TC-10.x (per the §0.5 register: TC-10.1/10.2/10.3/10.8/10.10 zero-edit, TC-10.7 the sole sanctioned TC-10.x re-anchor), `make tracer`.

### Primary Flow
1. Worker logs in and navigates dashboard → customers → jobs → invoices executing the same typed actions against the same selectors as the `726ed3f` baseline; every frozen selector of inventory 0.4 resolves with unchanged tag/id/class/text (FR-93).
2. The mock app renders its mistral-aligned, light warm-paper reading of the language — deliberately NOT identical to the console: it must still read as an external third-party SaaS (FR-92, FR-81).
3. The task reaches `VERIFYING` → `SUCCEEDED` through the unchanged verifier path (TC-7.1) — proof the restyle disturbed neither automation nor data contracts.

**Postconditions**: Full run identical in steps, DB rows, and audit sequence to the baseline (determinism); DOM outside the `base.html` `<style>` block byte-identical — verified both by AC-41's manual git-diff review and by the scripted style-stripped byte-identity check against the `726ed3f` blobs (new test under `frontend/tests/`, per UC-7-E1); DOM/behavior contracts unchanged except re-anchored presentation facts.

### Alternative Flows
- **UC-7-A1: Mock-app pages reached mid-task at odd states** — validation failures render `.field-error`, and login-failure/MFA/captcha/denied pages render `.alert` and the `injected` note with unchanged text and structure; indicators stay perceivable at AA contrast on the new light ground (TC-10.x, FR-81 carry-forward).

### Error Flows
- **UC-7-E1: DOM-freeze violation is a DEFECT** — `git diff` of the mock-app templates shows `base.html`-`<style>`-block changes ONLY (AC-41), AND the scripted byte-identity check passes: a style-stripped comparison of every mock template against its `726ed3f` blob, implemented as a NEW test file under `frontend/tests/` — NOT by editing any file under `tests/mock_app/` (Condition 3). The manual git-diff review alone is insufficient: unlisted DOM tweaks (a new wrapper element, text in a non-frozen node) slip past the frozen-selector inventory, the file-name diff, and the visibility replay, so this scripted check is the required mechanical counterpart of AC-41's review. The frozen-DOM inventory test and the mock-app CSS static guard pass unchanged; any DOM diff outside the style block, any router/module file change, any other-template style edit, or any test change attributable to the restyle (rather than an FR-94 re-anchoring) fails this UC — it is a feature defect, never an acceptable outcome (FR-93, NFR-30).

### Edge Cases
- **UC-7-EC1: CSS delivery constraint** — ALL mock-app CSS for every page lives in the single `<style>` block in `base.html`; per-template style blocks are forbidden (architecture review Condition 1 — TC-10.8's file-set assertion admits exactly one changed file, `base.html`; any other template touched is a feature defect). The mock app serves no CSP, so an inline `<style>` is legal there and only there. No new route, mount, or static-file handling exists — a request for any hypothetical CSS path 404s (FR-92, PRD 4.7).
- **UC-7-EC2: 375 px mock-app pages** — render without page-level horizontal scroll (NFR-23 carry-forward; table regions scroll inside their containers).
- **UC-7-EC3: Side-by-side identity check** — captures show console and mock app as clearly different identities sharing the paper language — the console editorial-bento with the six-hue state law, the mock app a generic light SaaS; the deliberate contrast reads on screen.

### Data Requirements
- **Input**: worker actions on restyled pages. **Output**: unchanged mock-DB rows. **Side Effects**: none beyond MVP.

---

## UC-8: Keyboard-Only and Reduced-Motion Walkthrough at the New Identity

**Actor**: Operator (keyboard only / reduced motion emulated by the harness)
**Preconditions**: 0.6; a task can be submitted and reaches an approval.
**Trigger**: Harness performs the AC-36-pattern walkthrough — login → submit → approve → verification report — with Tab/Enter/Escape only; then repeats with `prefers-reduced-motion: reduce`.
**Related**: FR-76/FR-77 carry-forward, FR-89, NFR-28, NFR-29, AC-45.

### Primary Flow
1. Focus order is skip-link → content → nav-lift end-to-end (TC-23.1 assertions unmodified); every focused element shows a visible state-tinted focus ring (NFR-28) — permitted extension of the old `--accent` ring.
2. The full loop completes with keyboard only; each route change plays the single fade (UC-3-A1 semantics).
3. Reduced-motion pass: no fade, no hover/skeleton motion; every state remains perceivable and every flow usable (NFR-29).

**Postconditions**: Both passes complete; axe-core keyboard/focus checks stay green; DOM/behavior contracts unchanged except re-anchored presentation facts.

### Error Flows
- **UC-8-E1: Weakened focus rule** — if any new CSS rule removes or weakens `:focus-visible` on any of the eight routes, it is a feature defect even when every functional test passes; surfaced by computed-style/focus captures (FR-76 carry-forward, negative condition).

### Edge Cases
- **UC-8-EC1: Fade + keyboard** — the route fade never traps focus or delays tab order; with reduced motion the same walkthrough is frame-identical apart from the absence of the fade.

### Data Requirements
- **Input**: keystrokes only. **Output/Side Effects**: identical to the pointer-driven flows of UC-4/UC-6.

---

## UC-9: Load-Failure Invariant — Failure Never Masquerades as Absence, on Paper

**Actor**: Dev (fault injection), Harness (assertion); Operator/Auditor as viewers
**Preconditions**: 0.6; existing fault-injection facilities (api stopped or forced 500 at initial load).
**Trigger**: Each async surface of 0.3 is opened while the API is failed.
**Related**: FR-75 carry-forward, FR-85 (coral reserved for exactly this), AC-35 carry-forward; must not break TC-19.5, TC-19.10, TC-20.4/20.10, TC-21.4, TC-22.4/22.6.

### Primary Flow
1. Dev fails the api; each of the five async surfaces renders the error state on paper: coral 3px rail + tint, failure named, fix stated (retry control + what to check).
2. Harness asserts per surface: error-state markup present AND no empty-state markup on the page — never an empty list, empty step trail, blank verification section, or "unknown verdict".
3. Dev restores the api; retry (or next poll) reloads to normal content; no skeleton re-fires for poll refreshes.

**Postconditions**: "Did not load" vs "nothing here" remains visually and markup-distinguishable on every surface under the new identity; behavior contracts unchanged.

### Edge Cases
- **UC-9-EC1: Three-state markup distinguishability** — DOM assertions separate content / empty (action-inviting, scope-aware — TC-20.10 invariant) / error (fix-stating, coral) for every surface; the approvals empty-vs-error pair is the highest-risk case.
- **UC-9-EC2: Error contrast on paper** — `--state-err`/`--state-err-on` on base and on `--state-err-tint` meet AA (UC-10 register); perceivable at 375 px and under reduced motion; text carries the fix — no icon-only signaling (ban-list).
- **UC-9-EC3: Empty-state editorial copy** — refined empty states keep their action-inviting, sentence-case copy ("New task" etc.) on paper; a genuinely empty result reads as calm slate/neutral, never with a coral accent.

### Data Requirements
- **Input**: fault-injection configuration; surface URLs. **Output**: rendered error state; zero server-side change. **Side Effects**: none.

---

## UC-10: Automated Accessibility & Color Governance on the Paper Ground

**Actor**: Harness (axe-core, contrast computation), Dev (static guards)
**Preconditions**: 0.6; the redesign branch is buildable and the stack is up.
**Trigger**: The acceptance-evidence pass runs on each of the eight routes plus mock-app pages.
**Related**: FR-85, FR-97, NFR-26, NFR-28, AC-40, AC-42, AC-43.

### Primary Flow
1. Harness runs axe-core on each listed console route: zero new violations.
2. Harness records the computed foreground/background pairs on paper: ink body text on the base and on white surfaces; EACH of the six hues × its `-on` partner, its `-tint` wash, and the base background; mock-app text/state colors. All pairs meet ≥ 4.5:1 (body) / ≥ 3:1 (large text and UI/state indicators) — the full 6×3 pair matrix plus ink pairs is enumerated in the contrast record (NFR-28, AC-43).
3. Dev runs the regression contracts: `frontend/tests/unit/token_parity.test.ts` — every token the amended design.md names is defined in `tokens.css` and every defined token is declared (AC-42, FR-97); the CSS style guards flag any reintroduced raw hex/rgb or inline `style=`; the C12 check holds (no `dangerouslySetInnerHTML`; `NEXT_PUBLIC_*` = public origin only).

**Postconditions**: Contrast and token-parity evidence committed; any failing pair or stray hue is a gate failure, not a review note.

### Error Flows
- **UC-10-E1: Governance drift is a defect** — design.md and `tokens.css` must be amended together within this feature with supersession of the monochrome and dense-console clauses recorded (FR-96); a parallel token system, a stray literal, or an undeclared/undefined token fails `make lint`/the parity test at build time (FR-97).

### Edge Cases
- **UC-10-EC1: The one-loud-hue rule under stress** — a page simultaneously showing failed (coral) and a diff mismatch still reads failure as loudest; brand orange-red appears nowhere in any capture (AC-40).
- **UC-10-EC2: Mono identifier integrity** — long ids/hashes in tabular mono never wrap mid-word on paper at any width (pairs with UC-2-EC3).

### Data Requirements
- **Input**: routes, captures, computed-style dumps, test runs. **Output**: contrast record, axe report, parity/guard results (all evidence artifacts). **Side Effects**: none on the running system.

---

## UC-11: Evidence Chain Re-capture and Test Re-anchoring Integrity

**Actor**: Harness (captures), Dev (diff review)
**Preconditions**: 0.6; branch base `726ed3f` (ui-modernization final state) available for "before" — the "before" stack is brought up from a separate `726ed3f` worktree per D-4 (never from this branch's checkout), with `tests/fixtures/ui_seed.py` and `docker-compose*.yml` zero-diff on this branch.
**Trigger**: Acceptance-evidence pass for this feature (FR-95).
**Related**: FR-94, FR-95, NFR-30, AC-44, AC-45, AC-46, AC-47.

### Primary Flow
1. Harness captures the FULL before/after set and commits it under `docs/design/mistral-redesign/`: eight console routes at 1280 px AND 375 px, and the mock-app dashboard, customers list/detail, jobs list/detail, invoices list/detail, and login at 1280 px; "before" from the `726ed3f` worktree stack (D-4; the capture tool needs zero product-code or tool change), "after" at the new identity (FR-95, AC-46). A parallel manifest-completeness check for `docs/design/mistral-redesign/manifest.json` is added as a NEW test under `frontend/tests/` — the existing `evidence_manifest.test.ts` stays pointed at `ui-modernization` (Condition 7); the new manifest carries the `TC-12.1` tag until QA defines mistral TC ids.
2. Harness captures the motion evidence: a route-fade frame sequence (fade present, exactly one, on console navigation), and a reduced-motion capture confirming the fade and all added transitions are disabled; plus a live step-update capture showing instant, animation-free data arrival (AC-45).
3. Dev reviews the test diff: every change in `frontend/tests/unit/` and `frontend/tests/e2e/**` is a presentation-fact re-anchor (stale color/shape/label literal re-pointed) or a net-new check file; NO behavioral assertion removed or weakened; NO file under `tests/mock_app/` is edited — TC-10.1/10.2/10.3/10.8/10.10 pass byte-unchanged (the zero-edit governance set, §0.5) and TC-10.7 is the SOLE sanctioned TC-10.x re-anchor, its replacement assertion measuring identity separation by distinct chrome/structure/tone rather than the old light-vs-dark luminance discriminant (Condition 2, FR-81). The mock-template style-stripped byte-identity check against the `726ed3f` blobs (Condition 3) is present under `frontend/tests/` and green. All existing Playwright specs green; the full 585-case QA suite passes on this branch (FR-94, AC-44).
4. Dev verifies `make lint` and the frontend typecheck/build pass (AC-47; the CHANGELOG entry is written at `/merge-ready` finalization per changelog ownership, out of scope for E2E).

**Postconditions**: The evidence set exists, is committed, and demonstrates the new identity end-to-end; the behavioral suite's green state is provably not purchased by weakened assertions.

### Error Flows
- **UC-11-E1: Evidence manifest gap** — any route/page/width missing from the capture matrix (8×2 console + 7 mock pages, plus motion captures) leaves AC-46 unmet; the new frontend/tests manifest-completeness check for `docs/design/mistral-redesign/manifest.json` (Condition 7) fails the gate mechanically, and Dev confirms the manifest before the gate passes.
- **UC-11-E2: Silent assertion deletion** — if a presentation test was deleted rather than re-anchored and behavior coverage is lost, the diff review fails the UC (FR-94: "corrected, not deleted").

### Edge Cases
- **UC-11-EC1: View-transition-unsupported capture** — evidence includes the A5 degradation path (instant navigation, no layout break) where the API is absent.
- **UC-11-EC2: Parity of the two apps' evidence** — mock-app captures show the frozen DOM identical to "before" while only style differs (pairs UC-7-E1).

### Data Requirements
- **Input**: branch base/head; frame captures; test diffs; lint/build output. **Output**: committed evidence under `docs/design/mistral-redesign/`; amended design.md (governance, not runtime). **Side Effects**: none on the running system.

---

## Traceability Summary (PRD §4 → this document)

| PRD item | Scenario(s) |
|---|---|
| FR-83 | UC-2 (primary), UC-10 (step 3, E1) |
| FR-84 (Decision 1 — paper ground) | UC-1, UC-2 (primary, EC2), UC-9 |
| FR-85 (Decision 3 — state-color law) | UC-2-EC1, UC-4 (primary), UC-5, UC-9, UC-10 |
| FR-86 (Decision 2 — editorial type) | UC-1 (step 1), UC-2 (step 2), UC-6 |
| FR-87 (pills/bento panels) | UC-1, UC-2 (step 3), UC-4 (step 2), UC-6 |
| FR-88 (login hero) | UC-1 |
| FR-89 (single route fade + instant data) | UC-3 (steps 2, A1, A2), UC-8, UC-11 (step 2) |
| FR-90 (all 8 routes, components class-level) | UC-2 (whole), UC-11-E1 |
| FR-91 (3px rail retained) | UC-2 (step 3), UC-3 (step 1), UC-4 (step 1) |
| FR-92 (mock-app mistral restyle, confined to base.html's `<style>` block — Condition 1) | UC-7 (primary, EC1), §0.4 |
| FR-93 (DOM frozen byte-identical; includes the required scripted style-stripped byte-identity check vs `726ed3f` blobs under `frontend/tests/`, Condition 3) | UC-7 (steps 1, E1, EC2, postconditions), UC-11 (step 3) |
| FR-94 (presentation-fact re-anchoring; TC-10.7 = sole sanctioned TC-10.x re-anchor, Condition 2) | UC-0.5; UC-11 (step 3, E2) |
| FR-95 (evidence re-capture from 726ed3f, "before" from a 726ed3f worktree stack per D-4; mistral manifest completeness check under frontend/tests, Condition 7) | UC-11 (whole) |
| FR-96 (design.md amendment + supersession) | UC-10-E1, UC-11 (postconditions) |
| FR-97 (parity test + CSS guards) | UC-10 (steps 3, E1), UC-2 (step 1) |
| NFR-25 (display-only) | every UC's postconditions; §0 non-flows |
| NFR-26 (token authority & CSP) | UC-2 (step 1), UC-10 (step 3) |
| NFR-27 (no new assets) | §0 non-flows; UC-8 (system stacks implied) |
| NFR-28 (AA on paper, focus rings) | UC-10 (steps 1–2), UC-8 (step 1), UC-9-EC2 |
| NFR-29 (reduced motion) | UC-3-A2, UC-8, UC-11 (step 2) |
| NFR-30 (test & evidence integrity) | UC-0.5; UC-7-E1, UC-11 (step 3) |
| AC-39 | UC-2 (primary, EC2), UC-11 (step 1) |
| AC-40 | UC-2-EC1, UC-10-EC1 |
| AC-41 (manual git-diff review + the FR-93 scripted style-stripped byte-identity check as a required checkpoint) | UC-7 (E1, postconditions), UC-11-EC2, UC-11 (step 3) |
| AC-42 | UC-10 (step 3) |
| AC-43 | UC-10 (step 2), UC-5 (step 2) |
| AC-44 | UC-11 (step 3) |
| AC-45 | UC-3-A2, UC-8, UC-11 (step 2), UC-3-EC2 |
| AC-46 | UC-11 (step 1, E1) |
| AC-47 | UC-11 (step 4) |

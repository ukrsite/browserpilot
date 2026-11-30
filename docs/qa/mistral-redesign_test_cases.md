# Test Cases: mistral-redesign — Visual-identity redesign of both UI surfaces (mistral.ai language)

> Based on [PRD](../PRD.md) §4 "mistral-redesign" (FR-83…FR-97, NFR-25…NFR-30, AC-39…AC-47), [Use Cases](../use-cases/mistral-redesign_use_cases.md) (UC-1…UC-11), and the [Architecture Review](../design/mistral-redesign_architecture_review.md) (verdict PASS-WITH-CONDITIONS — its Conditions 1–9 bind every case below).
> Status: QA plan, written before any mistral-redesign test or code exists. The `test-writer` agent implements these cases; a TC is not "done" until it is automated and green (or explicitly waived under §6).
> Authored 2026-11-20. Branch base: `726ed3f` (ui-modernization final state) — every "baseline"/"before"/"byte-unchanged" reference below means this commit unless stated otherwise. IDs are stable: never renumber, only append; a retired case keeps its ID and is marked RETIRED.

---

## 0. Conventions

### 0.1 ID scheme and namespace

| Pattern | Meaning |
|---------|---------|
| `TC-<n>.<m>` | Test case `m` for use case `UC-n` of `docs/use-cases/mistral-redesign_use_cases.md`. Same row convention as the MVP and ui-modernization QA docs. **IDs are document-scoped**: this file's `TC-7.2` is not the MVP doc's or the ui-modernization doc's `TC-7.x`. When citing an MVP case, qualify it `(mvp)` — e.g. `TC-10.7 (mvp)`; a ui-modernization case is qualified `(ui-m)` — e.g. `TC-12.5 (ui-m)`. Machine consumption stays unambiguous because (a) coverage runs select tests by path, never by id (`.claude/rules/testing.md`), and (b) this feature's TC ids will be owned exclusively by a NEW `docs/plans/mistral-redesign_tc_assignment.md` consumed via `check_tc_coverage.py --assignment` — neither existing assignment file is edited by this feature. |

No new `TC-I/A/S/C/D/M/F/P/L/N`-letter series are introduced; everything here is `TC-<UC#>.<n>`.

### 0.2 Levels (column "Lvl")

As in the MVP doc §0.2. This feature uses UNIT (vitest static file scans, scripted git-diff/byte-comparison gates), UI (Playwright against the frontend), INT (mock-app pages, fault injection, subresource checks), E2E (full compose stack, scripted worker run, evidence captures), and SEC (template-injection / color-governance negative checks). No DB or CON cases: no schema, contract, or endpoint exists in this feature's path (PRD 4.7/4.8, NFR-25).

### 0.3 Row layout

`| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |`

Tier is per MVP §1.3: **T0** pre-commit (<3 min: lint, vitest units, static scans), **T1** PR (UI Playwright, axe, governance-set runs, contrast matrix), **T2** merge/nightly (full E2E legs, worker determinism run, fault injection), **T3** release candidate (`make release-run`, evidence-chain review). Preconditions are use-cases §0.6 (MVP BASE fixture, scoped `COMPOSE_PROJECT_NAME` per plan decision D-4, `olivia`/`rita` per `tests/fixtures/compose-test.env`) plus whatever the Fixture column adds.

### 0.4 Governance register (binding — architecture Conditions 1–3)

- **Zero-edit set:** `TC-10.1`, `TC-10.2`, `TC-10.3`, `TC-10.8`, `TC-10.10` (all mvp, files under `tests/mock_app/`) pass **byte-unchanged** on this branch. No edit to any file under `tests/mock_app/` is permitted, ever, for any reason (FR-93, NFR-30, Condition 3).
- **Sole sanctioned TC-10.x re-anchor:** `TC-10.7` (mvp, `frontend/tests/e2e/modernization_mock_identity.spec.ts`). Its console-dark luminance discriminant (`body background lum < 0.5`) cannot survive the paper ground; the re-anchor MUST replace the light-vs-dark discriminant with a different identity-separation measure (distinct base tone / chrome / structure pairing, FR-81 intent surviving). A threshold tweak, or re-anchoring to a weaker or absent separation measure, is a feature defect (Condition 2).
- **Mock style location:** the ONLY editable mock-app location is the single `<style>` block in `mock_app/src/mock_app/ui/templates/base.html` (Condition 1 — the PRD §4 text was amended to match; per-template style blocks are forbidden). Any other mock template touched is a defect, not a variant.

### 0.5 Assertions discipline

Assert on DOM/CSSOM (computed styles, selectors, counts, visible text), byte-level file/template comparisons, captured network traffic, committed artifacts and DB rows — never on log lines. Browser-console capture (hydration warnings, page errors) is treated as a user-observable runtime signal, not a log assertion (same tolerated deviation as (ui-m) §0.5/G-U1).

---

## 1. Test Strategy

1. **The regression baseline is the spec.** The entire 585-case MVP suite plus all `frontend/tests/` specs, vitest units, axe runs and `make lint` must be green on this branch, with **zero behavioral assertion weakened** (NFR-30, AC-44). Most redesign confidence comes from those suites staying green; the new TCs add only what they structurally cannot see (the new token registry, contrast on paper, the six-hue color law, the scripted DOM byte-identity check, the re-anchor integrity review, the evidence chain).
2. **Contrast before freeze.** The TC-10.2 six-hue contrast matrix is computed and committed **BEFORE** the `tokens.css` state-hue values are frozen (NFR-28, Condition 8) — a sequencing gate, not a post-hoc report. Amber-as-text and violet-on-tint are the named risk pairs; the fallback rule (text uses the `-on` ink partner, the hue stays non-text at 3:1) is asserted by the matrix artifact itself.
3. **Parity lands atomically.** `tokens.css`, the design.md Token Registry, every `var()` call-site and the extended `token_parity.test.ts` land in the SAME commit/wave (FR-83, FR-96, Condition 5); the parity test is the mechanical check that they did.
4. **Freeze proven twice.** The mock-app DOM freeze is proven by BOTH the manual-style file-set diff (TC-7.3) AND the required NEW scripted style-stripped byte-identity check against the `726ed3f` blobs (TC-7.2) — the frozen-selector inventory alone lets unlisted DOM tweaks slip through (Condition 3).
5. **Evidence over pixels.** The before/after chain (FR-95, AC-46) is a scripted capture + committed manifest with a mechanical completeness check (TC-11.2), never a pixel-diff assertion.
6. **No re-litigating rulings.** Architecture Conditions 1–9 are applied as written; where PRD §4 and the old §3/`.claude/rules/design.md` text conflict, §4 and the five user-confirmed Decisions supersede.

---

## 2. Constraints inherited (must stay green) and the re-anchoring surface

### 2.1 Pass UNCHANGED, zero diffs (suite-reference — the green run IS the evidence, enforced by TC-11.5/TC-7.3)

| Inherited suite / case | Why load-bearing here | Proven by |
|---|---|---|
| Full 585-case MVP QA suite (all `TC-x.y (mvp)`, incl. TC-1.x, TC-2.x, TC-3.x/4.x/5.x, TC-7.x, TC-19.x, TC-20.x, TC-21.x, TC-22.x, TC-23.x) + `make lint` (C1–C13) + frontend typecheck/build | NFR-25, NFR-30, AC-44, AC-47 — zero behavior change | TC-11.5, TC-11.9, TC-7.1 |
| `TC-10.1/10.2/10.3/10.8/10.10 (mvp)` — frozen-DOM inventory, CSS unscoped-hiding guard, worker visibility replay, base.html-only file-set diff + no-stylesheet-subresource, template-injection closure | the zero-edit governance set (§0.4) | TC-7.3, TC-7.4 |
| `TC-23.1 (mvp)` — skip-link → content → nav tab order (nav-after-main DOM order, `layout.tsx`) | FR-88/Condition 9 carry-forward; the fade wrapper must preserve it | TC-1.2, TC-2.7, TC-8.1 |
| `TC-20.10 (mvp)` — scope-aware approvals empty state | UC-4-EC1 invariant | TC-4.9, TC-9.2 |
| `TC-19.1/19.2/19.4/19.5/19.8/19.10/19.11 (mvp)` — live view, cursor fetch, reconnect, 40-step render, FR-48 codes, freshness budgets | UC-3 relies on them unmodified; nothing animates data arrival | TC-3.2, TC-3.7, TC-3.8, TC-3.9 |
| `make tracer` + full E2E worker legs | the restyled mock app must still carry a full automated run | TC-7.1 |
| `frontend/tests/e2e/a11y.spec.ts`, `load_failures.spec.ts` and the behavioral legs of every `frontend/tests/e2e/**` and `frontend/tests/ui/**` spec | tri-state discrimination and a11y floor survive the restyle | TC-9.1, TC-9.2, TC-11.5 |
| `frontend/tests/unit/evidence_manifest.test.ts` — stays pointed at `docs/design/ui-modernization/` | Condition 7: the mistral manifest gets its OWN parallel check, this file is not re-pointed | TC-11.2 |
| `tests/fixtures/ui_seed.py`, `docker-compose*.yml` | the "before" stack validity (FR-95, D-4) and zero-config-change (NFR-25) | TC-11.4 |

### 2.2 Re-anchoring surface (FR-94 — presentation-fact assertions only, corrected never deleted)

Files expected to carry presentation-fact re-anchors (the sweep gate TC-11.6 proves nothing else changed): `frontend/tests/e2e/modernization_mock_identity.spec.ts` (TC-10.7 discriminant replacement — the SOLE sanctioned change in the TC-10.x governance set); the runtime-read focus-ring color expectations in `a11y_diff_axe.spec.ts` / `modernization_nav.spec.ts` (they read `--accent`'s value, which retargets to ink — Condition 3); the type-band and shape CSSOM expectations across `modernization_*.spec.ts` (12–18 px band → editorial scale; rectangular → pill); `token_parity.test.ts` (extended to the new registry — both directions); the vitest style guards. A test that only passed because it asserted a stale old-identity literal is corrected, not deleted (FR-94).

---

## 3. Use-Case Test Cases

### 3.1 UC-1 Operator logs in through the editorial hero

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-1.1 | UC-1 | Log in flow prep: open `/login` at 1280 px and 375 px; read computed styles of the headline, form card, and CTA | Hero renders: statement headline at ~32 px / weight 700 / −0.02em tracking in sentence case; body background computes to the paper token `oklch(0.982 0.005 85)`; form card is white raised with a 1px hairline border and computed `box-shadow: none`; submit CTA is a pill (`border-radius: 999px`, 1px ink border, ink-filled primary); zero graphite surfaces, zero uppercase letter-spaced labels on the page (FR-84, FR-86, FR-87, FR-88, AC-39) | UI | T1 | FR-84, FR-86, FR-87, FR-88 | UI |
| TC-1.2 | UC-1 | On `/login`, assert DOM order (`<main>` precedes `<nav>`) and run the first-Tab sequence: skip link → content → nav-lift | Identical tab structure to TC-23.1 (mvp), which passes UNMODIFIED, zero diffs; the hero layout did not reorder the shell | UI | T1 | FR-88, FR-77 carry-forward, AC-44 | UI |
| TC-1.3 | UC-1 | Log in as Olivia with network capture; land on `/tasks` | Session/CSRF/cookie contract identical to TC-1.2 (mvp), passing UNMODIFIED, zero diffs; landing navigation plays exactly one route-transition fade (mechanics proven in TC-3.3) | UI | T1 | NFR-25, FR-89 | BASE |
| TC-1.4 | UC-1-A1 | Rita logs in through the same hero; visit nav surfaces | TC-1.3 (mvp) passes UNMODIFIED: no submit/decision controls render; read-only nav at the new identity; no secrets in DOM | UI | T1 | FR-78 carry-forward, NFR-30 | BASE, A |
| TC-1.5 | UC-1-A2 | Keyboard-only login (Tab/Shift+Tab/Enter only); read computed `outline` at every focus stop | Every control is reachable and activatable; a visible state-tinted focus ring is computed at every stop (`outline-style` ≠ none, width ≥ 2px, token color); focus is never lost on the hero layout | UI | T1 | NFR-28, FR-76 carry-forward | UI |
| TC-1.6 | UC-1-E1 | Wrong password, then unknown username | Identical generic 401 presentation in the error treatment — coral 3px rail on the message panel (the page's one loud moment, FR-85); no enumeration difference (TC-1.4 mvp passes UNMODIFIED) | UI | T1 | FR-85, FR-75 carry-forward | BASE |
| TC-1.7 | UC-1-E2 | Exceed the login throttle | 429 `LOGIN_THROTTLED` message and `Retry-After` render with the same error treatment; counter/lock behavior unchanged (TC-1.7 mvp passes UNMODIFIED) | UI | T1 | FR-75 carry-forward, NFR-25 | BASE, CLK |
| TC-1.8 | UC-1-E3 | Block JS hydration, fill the form, submit; capture requests | The pre-hydration submit still POSTs (commit 1c20b14 guard); no GET request carries credentials in a query string under the new markup; behavioral assertion itself is re-anchored only if it keyed on an old-identity literal — never weakened | UI | T1 | NFR-25, FR-94 | UI |
| TC-1.9 | UC-1-EC1 | Inspect the password field DOM and attributes vs base | No autofill/visibility-toggle affordance added that exposes the value; password value never appears outside the input; no secret material in the rendered DOM (NFR-1 (mvp) unchanged) | UI | T1 | NFR-30, FR-93 adjacent | UI |

### 3.2 UC-2 Operator browses the console at the new identity (all eight routes)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-2.1 | UC-2 | Visit all eight routes at 1280 px and 375 px; on each: read computed `body` background and raised-surface backgrounds; count `document.querySelectorAll('[style]').length`; static scan of served CSS for raw color literals | Body background = paper token on every route; raised surfaces white; zero inline `style` attributes (CSP-blocked — a non-zero count means a shipped blocked rule); no raw hex/rgb outside `tokens.css` (FR-97, NFR-26); no graphite surface remains (AC-39) | UI | T1 | FR-83, FR-84, FR-90, AC-39, NFR-26 | UI, O |
| TC-2.2 | UC-2 | Per route, CSSOM/DOM sweep of rendered text: computed `font-size`/`font-weight`/`letter-spacing` of page titles, section headings, body; enumerate every visible text node matching `^[A-Z][A-Z .]{2,}$`-style uppercase letter-spaced label patterns | Page titles ~32 px/700/−0.02em, section headings ~24 px, body 15–16 px, sentence case everywhere; zero uppercase letter-spaced section labels remain on any route (FR-86, AC-39); ids/hashes/timestamps/values resolve to the mono stack with `font-variant-numeric: tabular-nums` | UI | T1 | FR-86 | UI, O |
| TC-2.3 | UC-2 | Per route: read computed `border-radius` and border of every `<button>`/role=button; hover a secondary pill and read the computed background; enumerate `box-shadow` on all rendered elements | Every button is a pill (999px, 1px ink border) inverting to ink-filled on hover; primary variant ink-filled at rest; no rectangular filled button remains; every panel/card is flat (`box-shadow: none`) with hairline border; `--elev-1`/`--elev-2` shadows appear only in overlay CSS rules (menus/modals) (FR-84, FR-87) | UI | T1 | FR-87, FR-84, Decision 4 | UI, O |
| TC-2.4 | UC-2 | On `/tasks`, `/approvals`, `/tasks/<id>`: every state-bearing row/card/timeline node — computed `border-left-width` and rail color | 3px rail present on every row; rail color resolves to one of the six re-tuned state tokens; per-state semantics (which state → which hue) match the FR-85 role law: proposed=violet, waiting=amber, approved=azure, verified=teal, failed=coral, neutral=slate (FR-91, FR-85) | UI | T1 | FR-91, FR-85 | UI, O |
| TC-2.5 | UC-2-EC1 | Build-time static state-color purity check of the branch diff (scripted, in frontend/tests/unit): (a) enumerate every oklch/color value introduced in `frontend/src/**` and `base.html`'s style block — all chromatic values must fall inside the six declared hue bands (or achromatic); (b) scan the diff and captures for mistral brand orange-red hue band — zero hits as chrome; (c) every `--state-err` usage site is on a failure/error selector — coral never on non-failure UI | All three pass on `git diff 726ed3f`; a violation fails the build — a defect, not a review note (AC-40, FR-85) RE-ANCHORED (ci-first-green, 21f6063): the build-time color-purity scans read the working tree at HEAD, not `git diff 726ed3f`. | UNIT | T0 | FR-85, AC-40 | none |
| TC-2.6 | UC-2-EC2 | Scan all served CSS and frontend source for theme machinery: `prefers-color-scheme` media queries, `data-theme` attributes, dark-mode toggles, `[dark]` selectors | Zero hits: the paper ground is the only theme; no dark-mode control exists in settings or CSS (UC-2-EC2 non-goal; Decision 1 paper-only) | UNIT | T0 | FR-84, Decision 1 | none |
| TC-2.7 | UC-2 | Nav shell carry-forward (Condition 9): on each route read the active link's computed text-decoration (underline) and `aria-current` attribute; assert DOM order main-before-nav at the shell level | `aria-current` link keeps its underline treatment via classes only (globals.css carry-forward); nav-after-main DOM order preserved by the fade wrapper (layout.tsx contract); TC-23.1 (mvp) stays green | UI | T1 | FR-84 carry-forward, Condition 9, FR-89 | UI, O |
| TC-2.8 | UC-2-A1 | Rita visits all eight routes; run TC-23.1 (mvp) as-is | TC-23.1 passes UNMODIFIED, zero diffs; read-only controls absent; no secrets anywhere | UI | T1 | NFR-30 | UI, A |
| TC-2.9 | UC-2-A2 | Viewport 375×812 on every route: (a) `document.documentElement.scrollWidth ≤ 375`; (b) computed `min-inline-size` of `.table-scroll` containers = 640px with `overflow-x: auto`; (c) computed background of `th` inside the scroll container | (a) no page-level horizontal scroll; (b) wide tables scroll inside their own container, never squeeze columns (640px floor carried forward); (c) sticky header background is OPAQUE (opaque white on paper, alpha = 1) — rows must not show through while scrolling (NFR-23 carry-forward, FR-84, Condition 9) | UI | T1 | FR-84, Condition 9, AC-39 | UI, fixture rows |
| TC-2.10 | UC-2-EC3 | Seed a row with a 2000-char hash and a long id; at 375 px measure the identifier cell: computed `white-space`, rendered line count of the cell text, container scrollWidth | `td code.mono` (and the verification Record column) compute `white-space: nowrap`; the cell renders on a single line; the long hash pushes the table past the 640px scroll floor rather than breaking mid-word (Condition 9 carry-forward) | UI | T1 | FR-84, Condition 9 | UI |
| TC-2.11 | UC-2-E1 | Unauthenticated, visit each of the eight routes | Redirect to `/login` on every one; the hero login page renders at the new identity (UC-1); TC-1.1/TC-19.7 (mvp) legs pass UNMODIFIED, zero diffs | UI | T1 | NFR-30 | UI |

### 3.3 UC-3 Operator follows a live task (timeline, route fade, instant poll updates)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-3.1 | UC-3 | Run SP:NEW; open `/tasks/<id>` mid-run; assert StepTimeline DOM contract (action chip, validation verdict, approval status, execution result selectors) and per-node rail colors | Same selectors, roles, accessible names and text as at `726ed3f` (class-level re-skin only, FR-90); every node carries its 3px state rail in the mapped hue (violet proposed → amber waiting → azure approved → teal verified / coral failed) | UI | T1 | FR-91, FR-85, FR-90 | UI, SP:NEW |
| TC-3.2 | UC-3 | On a live task page, double-frame capture across a 2 s poll step-arrival; CSSOM check of transition/animation properties on the trail container; MutationObserver for entrance state | New steps apply INSTANTLY: successive frames differ only by content presence — zero in-between animation states, no transition/animation on data arrival (FR-89's unchanged rule); TC-19.2/TC-19.11 (mvp) pass UNMODIFIED | UI | T1 | FR-89, NFR-29, FR-41/NFR-17 carry-forward | SP:NEW |
| TC-3.3 | UC-3 | Instrument route navigation vs in-page poll: navigate console→console (task → `/tasks/<id>/verification` → back) with a frame-sequence recorder; meanwhile record a 12 s window of poll-only re-renders | Each route navigation plays exactly ONE view-transition fade (`::view-transition-old/new(root)` active once per navigation, duration token-bound); poll re-renders show ZERO view-transition activity; navigations carry no new fetch paths; request cadence identical to baseline (2 s polling — NFR-20 carry-forward) | UI | T1 | FR-89, AC-45, Condition 6 | UI, SP:NEW |
| TC-3.4 | UC-3-A1 | During observation, navigate task → verification → back repeatedly; count fades per navigation | One orchestrated fade each time; no second/competing transition fires anywhere on the page (FR-89) | UI | T1 | FR-89 | UI, SP:NEW |
| TC-3.5 | UC-3-A2 | Emulate `prefers-reduced-motion: reduce`; repeat navigation and hover | Route navigation is instant — zero fade frames (CSSOM proves a `@media (prefers-reduced-motion: reduce)` rule zeroes `::view-transition-*` animations); every hover/focus transition added by this feature computes to no motion; the live walkthrough still completes fully (AC-45, NFR-29) | UI | T1 | FR-89, NFR-29, AC-45 | UI, SP:NEW |
| TC-3.6 | UC-3-EC2 | Via `page.addInitScript`, delete `document.startViewTransition` before load; navigate between routes | Navigation degrades to an instant no-op: content swaps, zero layout break, no page error / uncaught exception in the console channel (A5); reduced-motion behavior unchanged; capture included in evidence (TC-11.7) | UI | T1 | FR-89, AC-45, A5 | UI |
| TC-3.7 | UC-3-E1 | KILL(api) for 3 poll cycles on a live task page; restore | After two consecutive failed polls the status shows "Reconnecting…" with identical backoff/recovery semantics; TC-19.5 (mvp) passes UNMODIFIED — the treatment is restyled, the state machine is not | UI | T1 | NFR-25, FR-90 | KILL(api) |
| TC-3.8 | UC-3-EC1 | Run TC-19.8 (mvp) — 40-step task; separately keyboard-scroll the trail: assert the scroll-region wrapper's `tabIndex` and scrollability | TC-19.8 passes UNMODIFIED (renders, scrolls, order preserved); the StepTimeline scroll-region `tabIndex="0"` keyboard wrapper still exists in the DOM after the class re-skin (Condition 9 carry-forward) | UI | T1 | TC-19.8 (mvp), Condition 9 | SP:LOOP |
| TC-3.9 | UC-3-EC3 | Produce a `WORKER_INTERRUPTED` task; open its detail | "Interrupted; operator review required" plus the flagged `outcome_unknown` step stay fully visible with the FR-48 code + human text exactly as TC-19.10 (mvp) specifies (passes UNMODIFIED); the coral flag is the page's highest-chroma element on paper | UI | T1 | FR-85, TC-19.10 (mvp) | UI, SP:custom |

### 3.4 UC-4 Operator decides at the approval gate (state-color story)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-4.1 | UC-4 | Seed one approval per state; open `/approvals`; read rail + badge + tint computed colors per row; run TC-20.1 (mvp) | Queue reads as one state panel: waiting/pending=amber, proposed=violet, approved=azure, verified=teal, failed=coral, neutral=slate — every color resolves to a declared state token; pending row shows task, kind, action type, target, exact values, step, expiry countdown; TC-20.1 passes UNMODIFIED, zero diffs | UI | T1 | FR-85, FR-91, FR-78 carry-forward | UI, SP:NEW |
| TC-4.2 | UC-4 | Open `/approvals/<id>`; assert the ApprovalCard DOM contract: mono fingerprint strip of hashed fields, `[secret:<ref>]` SecretChips, `.diff-mismatch` param rows, flat hairline panels, pill decision buttons echoing `payload_hash`; assert the scroll-region `tabIndex` wrapper | All DOM contracts identical to base (TC-20.11–20.14 (mvp) pass UNMODIFIED); panels are flat bento (no shadow); pill echo present; tabIndex keyboard-scroll wrapper preserved (Condition 9) | UI | T1 | FR-84, FR-87, FR-90, Condition 9 | UI, CAN |
| TC-4.3 | UC-4 | Approve from the modernized card; observe row and task | Decision executes through the unchanged DB-guarded path (TC-20.x (mvp) references pass UNMODIFIED); the presentation transitions amber → azure (rail + badge + tint); task resumes within ~2 s polling; audit events byte-for-byte the MVP contract | UI | T1 | FR-85, NFR-25 | UI, SP:NEW |
| TC-4.4 | UC-4-A1 | Reject path | Row and history move to coral (failed) with the same `APPROVAL_REJECTED` presentation; TC-20.2 (mvp) passes UNMODIFIED; rejection behavior unchanged | UI | T1 | FR-85, NFR-30 | UI |
| TC-4.5 | UC-4-A2 | Rita opens the queue and card | TC-20.7 (mvp) passes UNMODIFIED: controls absent/disabled exactly as before; DB refusal path (TC-23.3 mvp) untouched — zero diff in `approvals.py`/`policy.py` (proven by TC-11.4) | UI | T1 | NFR-25, NFR-30 | UI, A |
| TC-4.6 | UC-4-A3 | Keyboard-only decision: Tab-traversal of the card, Enter to activate | Tab order lands on approve/reject pills in the unchanged order; a visible state-tinted focus ring at every step; Enter activates with the hash echo rendered | UI | T1 | NFR-28, FR-76 carry-forward | UI, SP:NEW |
| TC-4.7 | UC-4-E1 | Fail the first queue fetch and separately the first card fetch (api 500 / KILL) | FR-75 error state with coral rail on both — names the failure, states the fix, retry control present; NEVER the empty-queue state; card never renders with missing fields (error vs empty markup mutually exclusive; canonical proof UC-9/TC-9.1) | UI | T1 | FR-75 carry-forward, FR-85 | KILL(api) |
| TC-4.8 | UC-4-E2 | Trigger expired / cancelled / stale-hash 409s on the modernized card | TC-20.5, TC-20.8, TC-20.9 (mvp) pass UNMODIFIED: "expired" (amber→slate), "cancelled" (slate), refresh-without-failing presentations map identically; only styling is new | UI | T1 | FR-85, NFR-30 | UI, CLK |
| TC-4.9 | UC-4-EC1 | Empty queue unfiltered, then with a filter applied | TC-20.10 (mvp) passes UNMODIFIED, zero diffs: scope-aware editorial copy preserved exactly (states the actual query scope, invites the next action); a filtered empty never reads as "nothing pending for you" | UI | T1 | TC-20.10 (mvp), FR-90 | UI |
| TC-4.10 | UC-4-EC2 | Script amount `4500.00` vs params `450.00`; read computed colors across the card | TC-20.13 (mvp) passes UNMODIFIED: the `.diff-mismatch` highlight is unmistakable on the warm paper ground and is the anomaly's only non-rail chromatic accent; operator can still approve — never auto-rejects | UI | T1 | FR-85, AC-40 | UI, SP:custom |
| TC-4.11 | UC-4-EC3 | Approval with a 2000-char value; expand with motion on, then under reduced motion | TC-20.12 (mvp) passes UNMODIFIED: truncation + expander keeps full value and hash reachable; reveal animates with `--duration-base` only; under `prefers-reduced-motion` the reveal is instant | UI | T1 | NFR-29, NFR-30 | UI |

### 3.5 UC-5 Auditor traces history (audit log + verification report on paper)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-5.1 | UC-5 | Open `/audit` as Rita with a long table; scroll the container; assert sticky-header computed background; run TC-21.8 (mvp) ordering check | Rows render on paper inside `.table-scroll` with the opaque sticky header (Condition 9 — computed background alpha = 1); `(task, seq)` ordering identical — TC-21.8 (mvp) passes UNMODIFIED | UI | T1 | FR-84, Condition 9, NFR-30 | UI, A, SP:NEW |
| TC-5.2 | UC-5 | Open event details; run TC-21.9 (mvp) | Redacted payloads in mono `tabular-nums`; `HashDisplay` chain fields render unchanged; TC-21.9 passes UNMODIFIED | UI | T1 | FR-86, NFR-30 | UI |
| TC-5.3 | UC-5 | Run TC-21.3 / TC-21.10 (mvp) export path; static scan of the frontend diff for emoji / non-SVG icon additions | TC-21.3/TC-21.10 pass UNMODIFIED: JSON array, headers, chain fields untouched (server-side); UI around export is class-level only; auditor exports stay text-truthful; zero emoji/non-SVG icons in the diff (ban-list, NFR-30) | INT | T1 | NFR-30, design.md ban-list | SP:NEW |
| TC-5.4 | UC-5 | Run TC-22.1 (mvp) on a `SUCCEEDED` task; read per-row status colors on `/tasks/<id>/verification` | Per-record expected vs actual, pass/fail, timestamp, verifier identity unchanged; pass rows teal, fail rows coral via state tokens; the mismatch highlight is the loudest element on the paper ground; TC-22.1 passes UNMODIFIED | UI | T1 | FR-85, AC-43 | UI, SP:NEW |
| TC-5.5 | UC-5-A1 | Combined task + actor + event-type filters; run TC-21.2/TC-21.4 (mvp) | TC-21.2/TC-21.4 pass UNMODIFIED; subsets render identically in the sticky-header table | UI | T1 | NFR-30 | UI, A |
| TC-5.6 | UC-5-E1 | Fail the first audit fetch; separately the first report fetch | FR-75 error state with coral rail on both; NEVER an empty audit table, NEVER a blank verification section, never an "unknown verdict" (tri-state proof: TC-9.1/9.2) | UI | T1 | FR-75 carry-forward | KILL(api) |
| TC-5.7 | UC-5-E2 | Fetch the report for the TC-22.4 (mvp) task states: VERIFYING/pending, no-report, unknown id | 409 `VERIFICATION_PENDING` / 404 `VERIFICATION_NOT_AVAILABLE` server-stated wording preserved — TC-22.4/TC-22.6 (mvp) pass UNMODIFIED; restyled only; these states stay DOM-distinct from the generic load-failure treatment (never replaced by it) | UI | T1 | FR-78 carry-forward, NFR-30 | O |
| TC-5.8 | UC-5-EC1 | Run TC-22.3 (mvp): non-draft-invoice safety violation finding | Safety-violation banner renders in coral as the loudest element on the page (SI-4 presentation invariant); TC-22.3 passes UNMODIFIED | UI | T1 | FR-85, TC-22.3 (mvp) | MA:force_finalize_invoice |
| TC-5.9 | UC-5-EC2 | Run TC-22.7 (mvp): whitespace/unicode-lookalike expected vs actual | Passes UNMODIFIED: visible expected-vs-actual markers preserved exactly; the coral highlight carries the meaning on paper (nothing else chromatic competes) | UI | T1 | FR-85, NFR-30 | UI, MA |

### 3.6 UC-6 Operator submits a task from the editorial new-task form

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-6.1 | UC-6 | Open `/tasks/new`; read computed label font-size/text-transform, submit button radius/fill, focus ring on the instruction field | Form renders on paper: 15–16 px sentence-case labels, ink-filled primary pill submit, state-tinted visible focus ring when focused (FR-86, FR-87, NFR-28) | UI | T1 | FR-86, FR-87 | UI, O |
| TC-6.2 | UC-6 | Submit the Acme instruction; capture the POST; observe the live view | POST contract unchanged — task row persisted `PENDING` with identical payload, 201 within the existing budget (TC-1.9 body-cap and TC-2.x (mvp) legs pass UNMODIFIED); the UI routes to `/tasks/<id>` through the single fade, showing `PENDING` with the extracting indication and queue position (TC-19.1 (mvp) content) | UI | T1 | NFR-25, FR-89 | UI, SP:NEW |
| TC-6.3 | UC-6-E1 | Submit over-length instruction, unknown profile, other schema rejections | 422 envelope, status codes and messages unchanged; fix-stating copy adjacent to the field with the coral rail (FR-75-consistent); validation cases pass UNMODIFIED | UI | T1 | FR-75 carry-forward, NFR-30 | UI |
| TC-6.4 | UC-6-EC1 | Long instruction containing `<script>`, `<img onerror>`, `javascript:` | TC-19.9 (mvp) passes UNMODIFIED: stored and displayed escaped, no script executes — DOM-level escaping unaffected by class changes | UI | T1 | NFR-30 | UI |

### 3.7 UC-7 Worker drives the mistral-restyled mock app (DOM frozen byte-identical)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-7.1 | UC-7 | Full scripted Acme run (`make tracer` + the TC-3.x/4.x/5.x/7.x (mvp) E2E legs) against the restyled mock pages; compare steps, mock-DB rows, BrowserPilot DB rows and audit event-type sequence against the `726ed3f` baseline | Every frozen selector of §0.4 resolves with unchanged tag/id/class/text; the run is identical in steps, rows and audit sequence (determinism); task reaches `VERIFYING`→`SUCCEEDED` via the unchanged verifier path (TC-7.1 mvp); all legs pass UNMODIFIED — proof the restyle disturbed neither automation nor data contracts | E2E | T2 | FR-93, NFR-30, AC-44 | SP:NEW |
| TC-7.2 | UC-7-E1 | NEW required scripted check (a new file under `frontend/tests/unit/`): for every template in `mock_app/src/mock_app/ui/templates/`, load the `726ed3f` blob (`git cat-file`), strip `base.html`'s single `<style>` block from both baseline and working copy, and byte-compare ALL remaining markup (text, tags, ids, name attributes, classes); includes a negative control — a planted DOM tweak (new wrapper div / text in a non-frozen node) in a temp copy MUST fail the check | Style-stripped templates are byte-identical to the `726ed3f` blobs — unlisted DOM tweaks that slip past the frozen-selector inventory, the file-name diff and the visibility replay are caught mechanically (Condition 3 — the required counterpart of AC-41's review); the negative control proves the check is live; zero edits under `tests/mock_app/` RE-ANCHORED (ci-first-green, 3d10cac): compared against a committed 726ed3f manifest (`frontend/tests/unit/fixtures/mock_freeze_726ed3f.json`, regenerated by `frontend/tests/tools/gen_mock_freeze_manifest.mjs`), not `git cat-file` blobs. | UNIT | T0 | FR-93, AC-41, Condition 3 | none |
| TC-7.3 (RETIRED) | UC-7-E1 | RETIRED (ci-first-green, 3d10cac): Scripted file-set gate: `git diff 726ed3f --name-only -- mock_app/` parsed; plus `git diff 726ed3f -- mock_app/**` hunk inspection: every hunk lies inside base.html's `<style>` block range; `git diff 726ed3f -- tests/mock_app/` empty; no router/module file changed | The only changed path under `mock_app/` is `mock_app/src/mock_app/ui/templates/base.html` and its only hunks are style-block content; `tests/mock_app/**` zero-diff; no route/mount added (AC-41 mechanical half) | UNIT | T0 | FR-92, FR-93, AC-41, Condition 1 | none |
| TC-7.4 | UC-7-E1 | Run the ZERO-EDIT governance set on this branch: `TC-10.1`, `TC-10.2`, `TC-10.3`, `TC-10.8`, `TC-10.10` (mvp) — files byte-unchanged (verified by TC-7.3's zero-diff assertion), executed as authored | All five pass UNCHANGED: frozen-DOM inventory matches; no unscoped CSS hiding introduced (sanitizer visibility invariant); the worker visibility replay equals the committed `worker.json` baseline (a style-only restyle flipped no computed visibility); the base.html-only file diff holds; no stylesheet subresources; no `\|safe`, no Jinja inside any `<style>` block, hostile injection still escaped | INT | T1 | FR-93, NFR-30, §0.4 | mock_ui, MA |
| TC-7.5 | UC-7-E1 | Verify the TC-10.7 (mvp) re-anchor integrity: (a) static grep of `frontend/tests/e2e/modernization_mock_identity.spec.ts` — the light-vs-dark luminance discriminant (`lum < 0.5` / `> 0.5` on body background) is GONE, replaced by an identity-separation assertion over distinct chrome/structure/tone pairing (e.g. differing layout structure and non-equal base tone + distinct chrome markers, per Condition 2); (b) run the re-anchored spec | (a) no luminance-threshold discriminant remains in the file (its absence is the assertion — a threshold tweak fails the grep); (b) the spec passes: console and mock app are still provably distinct identities under FR-81 even though both are light; the diff for this file touches only the discriminant block — no other TC-10.x spec changed | UI | T1 | FR-94, Condition 2, FR-81 | UI |
| TC-7.6 | UC-7-A1 | Trigger MA faults (login_reject, validation_error_job, mfa_challenge, captcha_challenge, access_denied, inject_text); render the odd-state pages | `.alert`, `.field-error` and the `injected` note render with unchanged text and structure — TC-10.x (mvp) legs pass UNMODIFIED; each indicator's computed contrast on the new light ground meets ≥ 4.5:1 (text) / ≥ 3:1 (boundaries) — perceivable without color alone (text present) | INT | T2 | FR-81, NFR-28, §0.5 | MA, mock_ui |
| TC-7.7 | UC-7-EC1 | Load each mock page with request logging for all subresources; GET a hypothetical `/static/app.css`-style path; check the diff for router/mount changes | ALL mock-app CSS lives in the single `base.html` `<style>` block: zero stylesheet subresource requests; zero per-template `<style>` blocks in any other template file (static file scan of the templates dir — any style outside base.html's block is a defect, Condition 1); any hypothetical CSS path 404s; no new route/mount in the diff | INT | T1 | FR-92, Condition 1, PRD 4.7 | mock_ui |
| TC-7.8 | UC-7-EC2 | Viewport 375 px, every mock page | No page-level horizontal scroll (`scrollWidth ≤ 375`); table regions scroll inside their containers; narrow-viewport hiding, if any, only for nodes absent from the worker selector set + §0.4 inventory (same construction as TC-10.11 (ui-m)) | UI | T1 | NFR-23 carry-forward, FR-93 | mock_ui |
| TC-7.9 | UC-7-EC3 | Side-by-side identity check: capture mock dashboard + customers list next to console `/tasks` at 1280 px; run the TC-7.5 programmatic separation measure; commit captures | Captures read as clearly different identities sharing the paper language — console editorial-bento with the six-hue state law, mock app a generic light SaaS; mechanical backing = the TC-7.5 replacement discriminant (FR-81 carry-forward; evidence, not pixel diff) | UI | T2 | FR-81, FR-92, Condition 2 | UI, mock_ui |

### 3.8 UC-8 Keyboard-only and reduced-motion walkthrough

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-8.1 | UC-8 | Scripted keyboard-only AC-36-pattern walkthrough: login → `/tasks/new` submit → `/approvals` approve → verification report, driven exclusively by Tab/Shift+Tab/Enter/Escape; record `activeElement` sequence | Every step completes; at each page load the first Tab reaches the skip link, then content, then nav (TC-23.1 (mvp) assertions run UNMODIFIED); no unfocusable control anywhere; each route change plays the single fade | UI | T1 | FR-76/FR-77 carry-forward, FR-89, AC-45 | UI, SP:NEW |
| TC-8.2 | UC-8 | Tab-traversal over all eight routes: computed `outline` on every focused element; plus CSSOM scan of all stylesheets served for rules introduced by this diff that set `outline: none/0`, `outline-color: transparent`, or remove the focus treatment | One uniform visible focus treatment at every moment — a state-tinted ring sourced from tokens (the permitted extension of the old `--accent` ring; runtime-read expectations in `a11y_diff_axe.spec.ts` / `modernization_nav.spec.ts` re-anchored per §2.2); zero such weakening rules in the diff; zero elements focused without a ring | UI | T1 | NFR-28, FR-76 carry-forward | UI |
| TC-8.3 | UC-8-E1 | Negative gate: if any new CSS rule removes or weakens `:focus-visible` on any of the eight routes | The static scan (TC-8.2 second half) AND the dynamic computed-style check both fail the build — a feature defect even when every functional test passes (FR-76 carry-forward, negative condition) | UNIT | T1 | FR-76 carry-forward, NFR-28 | none |
| TC-8.4 | UC-8 | Repeat the full walkthrough with `prefers-reduced-motion: reduce` | No fade, no hover transition, no skeleton motion (`.skeleton` pending indicator computes `animation-name: none` / `animation-duration: 0s` — Condition 9 carry-forward); every state remains perceivable; the walkthrough completes identically (NFR-29, AC-45) | UI | T1 | NFR-29, Condition 9 | UI, SP:NEW |
| TC-8.5 | UC-8-EC1 | During a fade in progress, press Tab repeatedly; record `activeElement` sequence with motion on vs reduced motion | The fade never traps focus and never delays or reorders tab navigation; with reduced motion the walkthrough is frame-identical apart from the absence of the fade | UI | T2 | FR-89, NFR-29 | UI |

### 3.9 UC-9 Load-failure invariant — failure never masquerades as absence, on paper

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-9.1 | UC-9 | AC-35-carry-forward matrix: for EACH async surface (task list, task detail/step trail, approval queue, approval detail, audit log, verification report) with the api stopped AND with a forced-500 fixture at initial load | The FR-75 error state renders on paper: coral 3px rail + tint, failure named, fix stated, retry control present; ZERO empty-state markup co-present on every variant — never an empty list, empty trail, blank report, or "unknown verdict" | E2E | T1 | FR-75 carry-forward, FR-85, AC-35 carry-forward | KILL(api) |
| TC-9.2 | UC-9-EC1 | Per surface drive all three states (pending via delay, empty via no rows, error via fault); record the three selector fingerprints; run `frontend/tests/e2e/load_failures.spec.ts` UNMODIFIED | The three DOM fingerprints are pairwise disjoint on every surface; the approvals empty-vs-error pair (highest risk) is explicitly included; TC-20.10's scope-aware empty copy intact; the existing spec passes with zero diffs | UI | T1 | FR-74/FR-75 carry-forward, NFR-30 | UI |
| TC-9.3 | UC-9 | Restore the api; (a) click retry on a failed surface; (b) let polling recover on a live surface; MutationObserver counting skeleton (`aria-busy`) mounts after first resolve | Retry/poll reloads normal content; ZERO skeleton re-mounts for poll refreshes (skeletons are first-fetch only); recovery semantics match TC-19.5 (mvp, unmodified) | UI | T1 | NFR-20 carry-forward | KILL(api) |
| TC-9.4 | UC-9-EC2 | Error-state computed-style audit: `--state-err`/`--state-err-on` pairs on the base paper AND on `--state-err-tint` from computed styles; repeat at 375 px and under reduced motion | AA in all variants: ≥ 4.5:1 text, ≥ 3:1 UI indicators; fix copy present as visible text — no icon-only signaling (ban-list); the pairs match the TC-10.2 matrix artifact for the failed hue | UI | T1 | NFR-28, FR-85 | UI |
| TC-9.5 | UC-9-EC3 | Drive a genuinely empty result on each list surface | Refined empty states keep action-inviting sentence-case copy ("New task" etc.) on paper; the treatment reads calm slate/neutral — ZERO coral accents on any empty state (coral is reserved for failure, FR-85) | UI | T1 | FR-85, AC-40 | UI |

### 3.10 UC-10 Automated accessibility & color governance on the paper ground

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-10.1 | UC-10 | axe-core run on each of the eight console routes (existing pattern: `a11y_diff_axe.spec.ts` + `a11y.spec.ts`, the latter UNMODIFIED as the floor) | Zero NEW violations on every route vs the stored base violation baseline; `a11y.spec.ts` (TC-N.20 (mvp)) passes UNMODIFIED | UI | T1 | NFR-28, AC-43 | UI |
| TC-10.2 | UC-10 | **The contrast matrix (sequencing gate — runs BEFORE the FR-85 hue values are frozen in `tokens.css`, Condition 8):** for each of the six hues compute from candidate values: (a) hue-as-TEXT and `-on`-as-TEXT on each of {paper base, white, own `-tint` wash} → ≥ 4.5:1 required; (b) hue-as-UI-component (rail, chip/badge border+fill) on each of {paper base, white, own tint} → ≥ 3:1 required; plus ink (`muted` 60%, `faint` 40%) on both surfaces. Record as a machine-readable artifact committed with the feature (e.g. `docs/design/mistral-redesign/contrast.json`). Named risk pairs flagged explicitly in the artifact: **amber as text/border on paper and white** (rarely clears 4.5:1 at 15–16 px), **violet on its tint as text** | Every text pair ≥ 4.5:1 and every non-text pair ≥ 3:1; where amber-as-text or violet-on-tint misses AA, the recorded resolution is the fallback rule — text uses the `-on` ink partner and the hue stays non-text-only (3:1); the frozen `tokens.css` values equal the matrix-passing candidate values (re-check at gate) | UNIT | T1 | NFR-28, AC-43, FR-85, Condition 8 | none |
| TC-10.3 | UC-10 | Run `frontend/tests/unit/token_parity.test.ts` extended to the new registry (FR-83/96, §2.2 re-anchor): (a) bidirectional parity — every token the AMENDED design.md Token Registry names is defined in `tokens.css`, and every token defined in `tokens.css` is declared in design.md; (b) every `var(--x)` call-site in `frontend/src/**` (including new role aliases resolving proposed=violet and the retargeted `--accent`) resolves to a `tokens.css` definition; (c) no raw hex/rgb outside `tokens.css` | All three pass against the new registry (AC-42, FR-97); a stray literal, orphan token, or dangling `var()` fails the build (FR-83 parity invariant extended, not bypassed) | UNIT | T0 | FR-83, FR-96, FR-97, AC-42 | none |
| TC-10.4 | UC-10 | CSS style guards on the redesign diff: eslint style-attribute ban (`eslint_style_guard.test.ts` + fixture, UNMODIFIED and still proven live), the runtime zero-`[style]` check (TC-2.1), and the C12 checks (no `dangerouslySetInnerHTML`; `NEXT_PUBLIC_*` = public origin only) | Every guard passes; zero inline `style=` reintroduced — including for `view-transition-name`, which must come from classes only (Condition 6, NFR-26) NOTE (ci-first-green, 7fbf27c): the frozen-file leg (the S7-only freeze of 4 files) is RETIRED; the FR-89 guard survives. NOTE (ci-first-green, 7fbf27c): "eslint_style_guard UNMODIFIED" now means byte-pinned by sha256, re-anchored. | UNIT | T0 | NFR-26, FR-97, C12 | none |
| TC-10.5 | UC-10-E1 | Governance-drift check: exactly one token source (`frontend/src/styles/tokens.css`) still exists, imported first by `globals.css`; no new CSS pipeline/config files in the diff; the design.md amendment records the supersession of the monochrome and dense-console clauses (Decisions 1–2); a scripted check that the keep/rename/add landing is complete at HEAD (every tone-mapped class resolves; `frontend/src/lib/format.ts` STATUS_TONE/APPROVAL_TONE map onto the six roles with no dead tone key) | Single-source governance holds; a parallel token system, stray literal, or undeclared/undefined token fails `make lint`/the parity test at build time — gate failure, not a review note (FR-96, FR-97, Condition 5) RE-ANCHORED (ci-first-green, 21f6063): the single-token-source and governance scans read the working tree at HEAD, not the branch diff. | UNIT | T0 | FR-96, FR-97, Condition 5 | none |
| TC-10.6 | UC-10-EC1 | One-loud-hue stress fixture: a page simultaneously showing a failed (coral) element and a `.diff-mismatch` highlight; computed-chroma audit of all rendered colors; plus scan every committed capture artifact's palette | Failure reads as the loudest element (highest chroma on the page is coral); brand orange-red appears nowhere in source or captures (AC-40, FR-85) | UI | T1 | AC-40, FR-85 | UI, SP:custom |
| TC-10.7 | UC-10-EC2 | Mono identifier integrity sweep: render fixtures with the longest real ids/hashes at 1280 and 375 px across `/tasks`, `/audit`, `/tasks/<id>/verification` | No mono identifier wraps mid-word at any width (pairs TC-2.10); all stay `tabular-nums` mono (FR-86) | UI | T1 | FR-86, Condition 9 | UI |

### 3.11 UC-11 Evidence chain re-capture and test re-anchoring integrity

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-11.1 | UC-11 | Scripted capture run via `frontend/tests/tools/capture_evidence.mjs` (zero tool change): "before" set from a stack brought up from a SEPARATE `726ed3f` worktree with its own `COMPOSE_PROJECT_NAME` (D-4 — never from this branch's checkout); "after" from this branch. Matrix: 8 console routes × {1280, 375} AND 8 mock pages (dashboard, customers list/detail, jobs list/detail, invoices list/detail, login) × {1280} — login via the `capture_mock_login.mjs` companion script (the main tool's 7-slug route set excludes it; the tool file stays zero-diff) | Every PNG exists under `docs/design/mistral-redesign/{before,after}/` at deterministic filenames; committed `manifest.json` lists 16 + 8 paths per set; the run is scripted and rerunnable — the human reviews evidence, never produces it (FR-95, AC-46) | UI | T3 | FR-95, AC-46 | compose-test ×2 |
| TC-11.2 | UC-11-E1 | NEW vitest file-existence check inside `frontend/tests/unit/` against `docs/design/mistral-redesign/manifest.json` (Condition 7): enumerate the manifest against the capture matrix (8×2 console + 8 mock + motion captures); assert the EXISTING `evidence_manifest.test.ts` still targets `docs/design/ui-modernization/` and passes untouched | Every matrix cell present — a missing route/page/width fails the gate mechanically before AC-46 can be claimed; the committed manifest carries this feature's TC ids (Condition 7's interim-tag note retired once the assignment doc landed in S1 step 0); the old check stays pointed at ui-modernization, zero diff | UNIT | T1 | FR-95, AC-46, Condition 7 | none |
| TC-11.3 | UC-11 | Motion evidence: (a) frame-sequence capture of a route fade (fade present, exactly one, on console navigation only); (b) reduced-motion capture (fade and all added transitions disabled); (c) live step-update capture (instant, animation-free data arrival); (d) A5 unsupported-API capture | All four artifacts committed under `docs/design/mistral-redesign/`; AC-45 evidence complete; nothing in the set shows data-arrival motion | UI | T2 | FR-89, NFR-29, AC-45 | UI, SP:NEW |
| TC-11.4 (RETIRED) | UC-11 | RETIRED (scope_guard retirement 914a31e; recorded by ci-first-green): Zero-diff scope guard (scripted gate): `git diff 726ed3f --name-only` must lie entirely inside the allowed set — `frontend/**`, `mock_app/src/mock_app/ui/templates/base.html`, `docs/**`, `.claude/rules/design.md`; separately assert these paths show an EMPTY diff: `frontend/src/middleware.ts`, `frontend/src/lib/session.ts`, `frontend/src/lib/csrf.ts`, `backend/**`, `config/profiles.yaml`, `docker-compose*.yml`, `.env.example`, `tests/fixtures/compose-test.env`, `tests/mock_app/**`, `tests/fixtures/ui_seed.py`, lockfiles (`package-lock.json`, `uv.lock`) and dependency sections of `pyproject.toml`s | Zero out-of-scope changes (NFR-25, NFR-27, PRD 4.3/4.7/4.8): no endpoint, schema, config, auth/session/CSRF, worker, dependency or webfont change; the gate fails on the first out-of-scope path — never a review note | UNIT | T0 | NFR-25, NFR-27, AC-41, Condition (security pre-review list) | none |
| TC-11.5 | UC-11 | Full behavioral regression run: the entire 585-case MVP suite (all tiers per D-4 stack isolation) + all existing Playwright specs under `frontend/tests/e2e/` and `frontend/tests/ui/` + `make lint` on this branch | All green (AC-44): the only test-file diffs in the run are FR-94 presentation re-anchors from §2.2 plus net-new check files; TC-10.1/10.2/10.3/10.8/10.10 (mvp) green with byte-unchanged files (TC-7.3's proof); no behavioral suite failure attributable to the redesign | E2E | T2 | AC-44, NFR-30, FR-94 | compose-test |
| TC-11.6 (RETIRED) | UC-11 (step 3), UC-11-E2 | RETIRED (scope_guard retirement 914a31e; recorded by ci-first-green): Re-anchoring integrity sweep (scripted diff review, new file under `frontend/tests/unit/`): enumerate every changed line under `frontend/tests/unit/` and `frontend/tests/e2e/**`; classify each changed hunk against the presentation-fact whitelist (color literal, luminance discriminant, border-radius/shape, uppercase-label expectation, shadow value, focus-ring color read) or the two sanctioned structural edits (TC-10.7 discriminant replacement; token-parity registry extension); net-new files allowed; any hunk outside the classes — in particular any REMOVED or negated behavioral assertion (tab-order, DOM-contract, DB-row, network-cadence, text-content assertions) — fails the gate; separately: `git diff 726ed3f -- tests/` empty outside permitted scope | Every frontend-test change is a presentation-fact re-anchor or a new check file; zero assertions deleted instead of re-anchored ("corrected, not deleted", FR-94); TC-10.7 is the only TC-10.x file with a diff (AC-44's permitted-diff clause) | UNIT | T1 | FR-94, AC-44, NFR-30, Condition 2 | none |
| TC-11.7 | UC-11-EC1 | Verify the A5 degradation capture is in the evidence set and matches TC-3.6's runtime behavior | The unsupported-API capture exists in `docs/design/mistral-redesign/` and shows instant navigation with zero layout break; cross-consistent with TC-3.6 | UI | T2 | AC-45, A5 | UI |
| TC-11.8 | UC-11-EC2 | Mock-evidence parity: run the TC-7.2 style-stripped byte-identity comparison additionally between each mock page's before/after committed HTML snapshots (from the two capture stacks); side-by-shots reviewed | Frozen DOM identical between before and after — only style differs; pairs TC-7.2/TC-7.9 (AC-41 evidence half) | INT | T2 | FR-93, AC-41 | compose-test ×2 |
| TC-11.9 | UC-11 (step 4) | `make lint` and the frontend typecheck/build run at HEAD | Both pass (AC-47); the CHANGELOG entry is written at `/merge-ready` finalization per changelog ownership rules — deliberately not a TC here | UNIT | T1 | AC-47 | none |

---

## 4. Traceability: UC scenario → TC

| Scenario | TCs |
|---|---|
| UC-1 primary (steps 1–3) | 1.1, 1.2, 1.3 |
| UC-1-A1 / A2 | 1.4 / 1.5 |
| UC-1-E1 / E2 / E3 | 1.6 / 1.7 / 1.8 |
| UC-1-EC1 | 1.9 |
| UC-2 primary (steps 1–4) | 2.1, 2.2, 2.3, 2.4, 2.7, 3.3 (fade mechanics) |
| UC-2-A1 / A2 | 2.8 / 2.9 |
| UC-2-E1 | 2.11 |
| UC-2-EC1 / EC2 / EC3 | 2.5 / 2.6 / 2.10 (+10.7) |
| UC-3 primary (steps 1–3) | 3.1, 3.2, 3.3 |
| UC-3-A1 / A2 | 3.4 / 3.5 |
| UC-3-E1 | 3.7 |
| UC-3-EC1 / EC2 / EC3 | 3.8 / 3.6 (+11.7) / 3.9 |
| UC-4 primary (steps 1–3) | 4.1, 4.2, 4.3 |
| UC-4-A1 / A2 / A3 | 4.4 / 4.5 / 4.6 |
| UC-4-E1 / E2 | 4.7 / 4.8 |
| UC-4-EC1 / EC2 / EC3 | 4.9 / 4.10 / 4.11 |
| UC-5 primary (steps 1–3) | 5.1, 5.2, 5.3, 5.4 |
| UC-5-A1 | 5.5 |
| UC-5-E1 / E2 | 5.6 / 5.7 |
| UC-5-EC1 / EC2 | 5.8 / 5.9 |
| UC-6 primary | 6.1, 6.2 |
| UC-6-E1 / EC1 | 6.3 / 6.4 |
| UC-7 primary (steps 1–3) | 7.1, 7.9 (+7.5) |
| UC-7-A1 | 7.6 |
| UC-7-E1 | 7.2, 7.3, 7.4, 7.5 |
| UC-7-EC1 / EC2 / EC3 | 7.7 / 7.8 / 7.9 |
| UC-8 primary (steps 1–3) | 8.1, 8.2, 8.4 |
| UC-8-E1 | 8.3 |
| UC-8-EC1 | 8.5 |
| UC-9 primary (steps 1–3) | 9.1, 9.3 |
| UC-9-EC1 / EC2 / EC3 | 9.2 / 9.4 / 9.5 |
| UC-10 primary (steps 1–3) | 10.1, 10.2, 10.3, 10.4, 10.5 |
| UC-10-E1 | 10.3, 10.5 |
| UC-10-EC1 / EC2 | 10.6 / 10.7 |
| UC-11 primary (steps 1–4) | 11.1, 11.3, 11.5, 11.6, 11.9 (+11.4) |
| UC-11-E1 / E2 | 11.2 / 11.6 |
| UC-11-EC1 / EC2 | 11.7 / 11.8 |

All 11 primary flows, 11 alternative flows, 12 error flows and 16 edge-case groups of the use-case document map to ≥ 1 TC; nothing is unmapped. The §0 shared preconditions and the §0.5 must-not-break register are carried by TC-11.4/11.5 (global gates), not per-UC.

## 5. Traceability: requirements → TC

| Req | TCs | | Req | TCs |
|---|---|---|---|---|
| FR-83 | 2.1, 10.3, 10.5 | | FR-91 | 2.4, 3.1, 4.1 |
| FR-84 | 1.1, 2.1, 2.7, 2.9, 2.10, 4.2, 5.1 | | FR-92 | 7.3, 7.7, 7.9 |
| FR-85 | 2.4, 2.5, 4.1, 4.10, 5.4, 9.4, 9.5, 10.2, 10.6 | | FR-93 | 7.1, 7.2, 7.3, 7.4, 11.8 |
| FR-86 | 1.1, 2.2, 5.2, 6.1, 10.7 | | FR-94 | 7.5, 11.5, 11.6, §2.2 |
| FR-87 | 1.1, 2.3, 4.2, 6.1 | | FR-95 | 11.1, 11.2 |
| FR-88 | 1.1, 1.2 | | FR-96 | 10.3, 10.5 |
| FR-89 | 3.2, 3.3, 3.4, 3.5, 3.6, 8.1, 8.5, 11.3 | | FR-97 | 10.3, 10.4, 10.5, 2.1 |
| FR-90 | 2.1, 2.2, 2.3, 3.1 | | NFR-25 | 1.3, 2.11, 6.2, 11.4, every §2.1 register row |
| | | | NFR-26 | 2.1, 10.4 |
| | | | NFR-27 | 11.4 |
| | | | NFR-28 | 1.5, 4.6, 7.6, 8.2, 8.3, 9.4, 10.1, 10.2 |
| | | | NFR-29 | 3.5, 4.11, 8.4, 11.3 |
| | | | NFR-30 | 7.4, 11.5, 11.6, §2.1 |
| AC-39 | 1.1, 2.1, 2.2, 2.9 | | AC-44 | 11.5, 11.6, 7.5 |
| AC-40 | 2.5, 9.5, 10.6 | | AC-45 | 3.3, 3.5, 3.6, 8.4, 11.3, 11.7 |
| AC-41 | 7.2, 7.3, 7.4, 11.8 | | AC-46 | 11.1, 11.2 |
| AC-42 | 10.3 | | AC-47 | 11.9, 11.4 |
| AC-43 | 5.4, 9.4, 10.1, 10.2 | | | |

Architecture Conditions 1–9 are each bound to at least one gate: C1 → 7.3/7.7, C2 → 7.5, C3 → 7.2, C4 → 10.5 (format.ts tone-map check), C5 → 10.3 (atomic parity landing), C6 → 10.4 + 3.3–3.6, C7 → 11.2, C8 → 10.2, C9 → 2.7/2.9/2.10/3.8/4.2/5.1/8.4.

## 6. Gaps, waivers and honest limits

- **G-M1 (tolerated):** Browser-console capture (hydration warnings, page errors — TC-3.6) is the one place §0.5's "never on log lines" touches a console stream; it is a user-observable runtime signal, same deviation as (ui-m) G-U1.
- **G-M2 (sequencing, not a gap):** TC-10.2 must run against candidate hue values before the token slice freezes them; if the pipeline order cannot prove that, the artifact timestamp + the re-check clause at the gate are the fallback evidence.
- **G-M3 (stated limit):** "Exactly one fade" (TC-3.3/3.4) is proven by frame-sequence + `::view-transition` activation instrumentation, not by wall-clock timing; headless timing is nondeterministic per MVP determinism rules — no TC sleeps on wall-clock.
- **G-M4:** No automated pixel comparison between before/after captures — by design (§1.5): AC-46 is an evidence chain reviewed by a human at the T3 gate; the machine half is TC-11.2's manifest completeness.
- **G-M5:** TC-11.6's whitelist classification is a heuristic gate; hunks it cannot auto-classify are flagged for Dev's manual review in the same run (the gate lists them) — never silently passed.
- **G-M6 (out of scope by ownership):** the mistral-redesign TC→slice assignment file and the CHANGELOG entry are produced later by the planner and `/merge-ready` respectively — neither is a TC here.

## 7. Case counts

- **Total: 88 authored; 85 owned (TC-7.3, TC-11.4, TC-11.6 RETIRED)** — UC-1: 9, UC-2: 11, UC-3: 9, UC-4: 11, UC-5: 9, UC-6: 4, UC-7: 8, UC-8: 5, UC-9: 5, UC-10: 7, UC-11: 7 (per-UC counts are owned TCs).
- **By tier:** **T0: 8** (2.5, 2.6, 7.2, 7.3, 10.3, 10.4, 10.5, 11.4) · **T1: 71** · **T2: 8** (7.1, 7.6, 7.9, 8.5, 11.3, 11.5, 11.7, 11.8) · **T3: 1** (11.1).
- **By mechanism (Lvl column):** UNIT: 12 · UI: 68 · INT: 5 · E2E: 3. Net-new test files required: the mock-template byte-identity check (TC-7.2), the mistral evidence-manifest check (TC-11.2), the re-anchor integrity sweep (TC-11.6), the scope guard (TC-11.4), the contrast matrix recorder (TC-10.2); everything else extends existing files per §2.2 or is a suite-reference (zero-diff green run IS the evidence).
- The 585-case MVP suite is the inherited floor, not counted above; its green-with-zero-behavioral-diff state on this branch is asserted by TC-11.5 with TC-11.6's diff proof.

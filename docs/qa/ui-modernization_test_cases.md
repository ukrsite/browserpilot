# Test Cases: UI Modernization

> Based on [PRD](../PRD.md) §3 "ui-modernization" (FR-69…FR-82, NFR-19…NFR-24, AC-31…AC-38), [Use Cases](../use-cases/ui-modernization_use_cases.md) (UC-1…UC-12), and the [Architecture Review](../plans/ui-modernization_architecture_review.md) (verdict PASS-WITH-CONDITIONS — its 7 conditions and rulings 2a/2b/3/4/5/6 bind every case below).
> Status: QA plan, written before any ui-modernization test or code exists. The `test-writer` agent implements these cases; a TC is not "done" until it is automated and green (or explicitly waived under §6).
> Authored 2026-11-11. IDs are stable: never renumber, only append; a retired case keeps its ID and is marked RETIRED.

---

## 0. Conventions

### 0.1 ID scheme and namespace

| Pattern | Meaning |
|---------|---------|
| `TC-<n>.<m>` | Test case `m` for use case `UC-n` of `docs/use-cases/ui-modernization_use_cases.md`. Same row convention as the MVP QA doc. **IDs are document-scoped**: this file's `TC-10.1` is NOT the MVP doc's `TC-10.1`. When citing an MVP case alongside one of ours, qualify it `(mvp)` — e.g. `TC-N.20 (mvp)`. Machine consumption stays unambiguous because (a) coverage runs select tests by path, never by id (`.claude/rules/testing.md`), and (b) this feature's TC ids are owned exclusively by the NEW `docs/plans/ui-modernization_tc_assignment.md` consumed via `check_tc_coverage.py --assignment` (architecture ruling 4 — the script itself is not modified). |

No new `TC-I/A/S/C/D/M/F/P/L/N`-letter series are introduced; everything here is `TC-<UC#>.<n>`.

### 0.2 Levels (column "Lvl")

As in the MVP doc §0.2 (UNIT / DB / CON / INT / E2E / UI / SEC / FLT). This feature uses UNIT (static file scans, vitest), UI (Playwright against the frontend), INT/E2E (compose stack + mock app + fault injection), and SEC (template-injection negative checks). No DB or CON cases: no schema, contract, or endpoint exists in this feature's path (PRD 3.7/3.8).

### 0.3 Row layout

`| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |`

Tier is per MVP §1.3: **T0** pre-commit (<3 min: lint, vitest units, static scans), **T1** PR (DB/CON/INT core, UI Playwright, axe, inventory), **T2** merge/nightly (full E2E legs, determinism, captures), **T3** release candidate (`make release-run`, evidence-chain review). Preconditions are the MVP BASE fixture (§2.4) plus whatever the Fixture column adds; a scoped `COMPOSE_PROJECT_NAME` per plan decision D-4 always.

### 0.4 Where the automation lives (architecture ruling 4 — binding)

- **Zero modification hunks on any file under `tests/` or `docs/qa/` that exists at branch base `58e14d6`** (NFR-24, AC-32). New files are permitted and required; editing an existing test or the existing QA doc is a DEFECT of this feature, never an outcome.
- Console-side coverage lands in `frontend/tests/` (vitest units + Playwright specs) — outside the root `tests/` tree.
- Mock-app DOM-freeze coverage lands in the NEW module `tests/mock_app/test_frozen_dom_inventory.py` (ruling 2b).
- "Suite-reference" TCs below (worded "must pass UNMODIFIED, zero diffs") do not create new tests — they name existing suites whose zero-diff green run IS the evidence, asserted by the gate check TC-10.4.

### 0.5 Assertions discipline

Assert on DOM/CSSOM (computed styles, selectors, counts, visible text), byte-level HTML inventories, captured network traffic, and DB rows — never on log lines. Browser-console capture (hydration warnings, page errors) is treated as a user-observable runtime signal, not a log assertion; the deviation is stated in §6.

---

## 1. Test Strategy

1. **The regression baseline is the spec.** The entire 585-case MVP suite plus all `frontend/tests/` specs, vitest units, axe runs and `make lint` must pass with zero diffs on this branch (NFR-24/AC-32). Most "modernized rendering" confidence comes from those suites staying green; the new TCs here add only what they structurally cannot see (tokens, skeletons, tri-state discrimination, the freeze inventory, the evidence chain).
2. **Freeze before style.** The frozen-selector inventory and CSS guard (TC-10.1–10.3) ship BEFORE any mock-app template slice merges (condition 2); the token-parity + eslint gates (TC-12.5/12.6) ship in the SAME wave as the `tokens.css`/design.md amendment, not after (condition 3).
3. **Evidence over pixels.** The visual-evidence chain (AC-31) is a scripted capture + committed manifest, never a pixel-diff assertion; pixel equality is explicitly out (fonts antialias across runs).
4. **Tri-state is a product invariant, tested as markup.** Skeleton (`aria-busy`), error (`role="alert"`, error-exclusive per ruling 5), and empty are three disjoint DOM fingerprints on every async surface; every "failure never renders as absence" case asserts markup identity, not appearance.
5. **No re-litigating rulings.** Ruling 4's NFR-24 reading ("zero modification hunks on files existing at 58e14d6") and condition 6's TC-N.20 correction are applied as written.

---

## 2. Constraints inherited from browserpilot-mvp QA (must stay green, zero diffs)

| Inherited suite / case | Why load-bearing here | Proven by |
|---|---|---|
| Full 585-case MVP QA suite (`make test-fast` subset + INT/E2E/UI tiers) and `make lint` | NFR-24, AC-32 | TC-10.4 (gate), TC-10.5 |
| `TC-N.20 (mvp)` — axe-core smoke + keyboard-only approval, implemented in `frontend/tests/e2e/a11y.spec.ts` | condition 6: it is a literal, S8-owned case; it must pass UNMODIFIED under the new UI — this feature does NOT renumber, re-file, or edit it | TC-5.5 |
| `TC-23.1 / TC-23.2 (mvp)` — auditor navigation incl. skip-link → content tab order, and audit reconstruction | FR-77 preserves the DOM-order invariant; the existing a11y/nav assertions must survive restyle | TC-1.4, TC-1.8, TC-6.8 |
| `TC-20.10 (mvp)` — scope-aware approvals empty state (behavior from commit 4862218) | FR-74 restates it as an invariant; restyle must not churn its assertions | TC-4.9 |
| `TC-19.1/19.4/19.5/19.8/19.10/19.11 (mvp)` — task list/live view, reconnect, 40-step render, FR-48 codes, freshness | UC-2/UC-3 rely on them unmodified | TC-2.2/2.4, TC-3.4/3.6/3.8, TC-1.11 |
| `TC-1.x, TC-2.x, TC-7.x, TC-10.x, TC-21.x, TC-22.x (mvp)` | login/nav, submit/params, verification content, mock-app pages, audit view, report states | TC-1.7/1.8, TC-8.3, TC-7.2–7.6, TC-10.5, TC-6.2–6.5 |
| `make tracer` walking skeleton | the restyled mock app must still carry a full automated run | TC-10.5 |
| All existing Playwright specs under `frontend/tests/e2e/` and `tests/ui/` — notably `a11y.spec.ts` (asserted loading string "Loading approval…" per condition 5) and `load_failures.spec.ts` (error-vs-empty discrimination) | the skeleton rollout must not delete asserted strings or break the tri-state pair | TC-4.12, TC-11.4 |
| `frontend/tests/unit/eslint_guard.test.ts` + `fixtures/DangerousFixture.tsx` pattern | the new eslint style-attribute rule must mirror, not modify, it | TC-12.6 |

---

## 3. Use-Case Test Cases

### 3.1 UC-1 Modernized console across the eight routes (tokens, type, nav shell, rails)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-1.1 | UC-1 | Log in as Olivia; visit all eight routes of §0.2; on each, `page.evaluate(() => document.querySelectorAll('[style]').length)` | 0 elements carry an inline `style` attribute on every route (CSP makes them runtime-blocked — a non-zero count means the page shipped a blocked rule; condition 1) | UI | T1 | FR-69, FR-71, AC-33 | UI, O |
| TC-1.2 | UC-1 | On `/tasks`, `/audit`, `/approvals/<id>`, `/tasks/<id>/verification`, sample every id, hash, timestamp and amount element (HashDisplay, ValueCell, row times); read computed `font-family` and `font-variant-numeric` | All resolve to the declared mono stack and `font-variant-numeric: tabular-nums`; no data element falls back to the sans stack | UI | T1 | FR-70 | UI, O |
| TC-1.3 | UC-1 | CSSOM walk per route: collect every `font-size` in effect on rendered text (getComputedStyle over a DOM sweep) | All values inside the declared 12–18 px band; the five MVP roles (12 mono data, 13 body, 14 emphasis, 16 page title, 13 uppercase labels) still map to token names introduced by the extension | UI | T1 | FR-70 | UI |
| TC-1.4 | UC-1 | On each content route, assert DOM order: `<main>` precedes `<nav>` in document order, nav lifted visually by flex `order`; first Tab after load moves to the skip link, then to content, then to nav | Identical structure/behavior to TC-23.1 (mvp); tab order skip-link → content first preserved (FR-77) | UI | T1 | FR-77, AC-36 | UI, A |
| TC-1.5 | UC-1 | On `/tasks`, `/approvals`, `/audit`: every state-bearing row has computed `border-left-width: 3px` in its state color; compare per-state rail/badge color values against the same elements' computed values captured at base 58e14d6 (baseline artifact committed with the feature) | Rail present on every row; rail and badge color semantics byte-identical to the base capture — refinement changed hierarchy, never state color | UI | T1 | FR-72 | UI, O |
| TC-1.6 (RETIRED) | UC-1-A2 | RETIRED (ci-first-green, 1c6811d): Build-time static grep of the branch diff (scripted, runs in CI): (a) no raw hex/rgb strings added to `frontend/src/**` outside `tokens.css`; (b) no `style=` in the frontend diff; (c) no router/module file changed (only components/pages/classes); (d) `package-lock.json`, `uv.lock`, `pyproject.toml` dependency sections unchanged | All four checks pass on `git diff 58e14d6` (AC-33, NFR-19); a hit fails the gate, not a review note | UNIT | T0 | AC-33, NFR-19, FR-69 | none |
| TC-1.7 | UC-1-E1 | Unauthenticated, visit each of the eight routes | Redirect to `/login` on every one (behavior unchanged); the existing TC-1.1/TC-19.7 (mvp) legs pass UNMODIFIED, zero diffs | UI | T1 | FR-78 | UI |
| TC-1.8 | UC-1-A1 | Rita visits all eight routes; run TC-23.1 (mvp) as-is | TC-23.1 passes UNMODIFIED with zero diffs; no submit/cancel/decision controls render; no secrets anywhere | UI | T1 | FR-78, NFR-24 | UI, A |
| TC-1.9 | UC-1-EC1 | Viewport 375×812, each of the eight routes | `document.documentElement.scrollWidth ≤ 375`: no page-level horizontal scroll; any table scrolls inside its own container (`overflow-x` on the container only) | UI | T1 | NFR-23 | UI |
| TC-1.10 | UC-1-EC2 | Per route, compute foreground/background contrast from computed styles (body-on-surface; each of `--state-ok/warn/err/info` with its `-on` partner on its tint and on the base background) | Ratios ≥ 4.5:1 (body) and ≥ 3:1 (large text, UI components) recorded as a machine-readable artifact consumed by AC-34; any pair below threshold fails | UI | T1 | NFR-21, AC-34 | UI |
| TC-1.11 | UC-1-EC3 | Open `/tasks` and a live `/tasks/<id>`; record all network requests for 12 s; count per-endpoint cadence | Identical request pattern to pre-feature baseline: 2 s polling on live surfaces, no new fetch path, no request to any route absent at 58e14d6; TC-19.11 (mvp) passes UNMODIFIED | UI | T1 | NFR-20 | UI, SP:NEW |
| TC-1.12 | UC-1 | Console shell polish (S8a amendment): operator on `/tasks` at 1280 px — read `header.nav nav`'s computed `display`/`column-gap` and the five link bounding boxes; auditor on `/tasks` — read the table `<caption>`'s computed `text-align` and its text-run left offset (Range) against the first `th`, at 1280 px and 375 px | The inner nav lays out as a flex row with the 14 px header rhythm gap and no adjacent link boxes touch; the caption computes `left` and its text run starts within 2 px of the table's left edge at both widths — nav links never render flush against each other, and the uppercase section title never floats centered over a left-aligned table | UI | T1 | FR-71 | UI |

### 3.2 UC-2 Task list (skeleton, sticky header, rows)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-2.1 | UC-2 | Delay the first `GET /api/tasks` (route intercept); open `/tasks` | List area renders the loading skeleton — element with `aria-busy="true"` and skeleton class, built from surface tokens (computed background resolves to token values); NOT blank; skeleton contains none of the final row text | UI | T1 | FR-73 | UI, O |
| TC-2.2 | UC-2 | Complete TC-19.1 (mvp) on this branch | Rows show ID, snippet, status badge, created time exactly as asserted at base; passes UNMODIFIED, zero diffs; hover affordance is a class-level change only (no DOM change on hover) | UI | T1 | FR-72, FR-78, NFR-24 | UI |
| TC-2.3 | UC-2 | Seed > one viewport of task rows; scroll the list container | `th` elements have computed `position: sticky` inside the scroll container and remain within the container viewport while rows scroll under them; row content unchanged | UI | T1 | FR-72 | UI, fixture rows |
| TC-2.4 | UC-2-A1 | Apply status/profile/review-flag filters | TC-19.4 (mvp) passes UNMODIFIED; filtered subset renders in the sticky-header table with identical rail semantics | UI | T1 | FR-72, FR-78 | UI |
| TC-2.5 | UC-2-A2 | Emulate `prefers-reduced-motion: reduce`; reload `/tasks` with a delayed fetch | During the skeleton, its pending indicator has computed `animation-name: none` or `animation-duration: 0s`; content swap is instant (no transition property on the content container); content still arrives | UI | T1 | FR-73, NFR-22, AC-37 | UI |
| TC-2.6 | UC-2-E1 | Stop the api (KILL) before first fetch; open `/tasks` | FR-75 error state: `role="alert"` banner naming the failure + fix copy + retry control, consistent with FR-48 presentation; ZERO empty-state or empty-table markup on the page (canonical cross-surface proof: UC-11) | UI | T1 | FR-75, AC-35 | KILL(api) |
| TC-2.7 | UC-2-EC1 | Empty `tasks` table (BASE truncate); open `/tasks` | Refined empty state invites "New task" (link to `/tasks/new` present); DOM fingerprint disjoint from TC-2.6's error fingerprint (assert the two selector sets never co-occur) | UI | T1 | FR-74 | UI |
| TC-2.8 | UC-2-EC2 | Serve instant responses; reload `/tasks` 10× with a PerformanceObserver for `layout-shift` entries and console-error capture | No skeleton flash artifact: zero `layout-shift` entries attributed to the page, zero hydration warnings; if the fetch resolves before first paint the skeleton is simply never painted (no assertion violation) | UI | T2 | NFR-20 | UI |

### 3.3 UC-3 Live task (step timeline, reconnect, FR-48)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-3.1 | UC-3 | Delay first task-detail fetch; open `/tasks/<id>` | Detail/step-trail skeleton with `aria-busy` on first fetch; content replaces it instantly; nothing animates on arrival (no transition on the trail container) | UI | T1 | FR-73 | UI, SP:NEW |
| TC-3.2 | UC-3 | Run TC-19.2 (cursor fetch) and TC-19.11 (freshness) on this branch | Both pass UNMODIFIED, zero diffs: no step lost or duplicated; ≤ 2.5 s p95 appearance | CON | T1 | FR-78, NFR-17, NFR-20 | SP:NEW |
| TC-3.3 | UC-3 | With a multi-step run, assert the StepTimeline DOM contract: action chip, validation verdict, approval status, execution result selectors | Same selectors/text contracts as at 58e14d6 (class-level refinement only, FR-78); TC-19.1 header items (params block, queue position, flags) render under the new type/rhythm with unchanged content | UI | T1 | FR-78 | UI, SP:NEW |
| TC-3.4 | UC-3 | Run TC-19.10 (mvp) across one task per FR-48 code on this branch | Passes UNMODIFIED, zero diffs; `WORKER_INTERRUPTED` still shows "Interrupted; operator review required" with the flagged `outcome_unknown` step, approved payload and `task_records` visible; the diff/error highlight remains the highest-chroma element on the page (computed color audit: only state/diff elements use chromatic colors) | UI | T1 | FR-75, FR-78 | UI |
| TC-3.5 | UC-3-A1 | Open a `PENDING` task (SP:NEW before extraction runs) | "extracting parameters" indication, queue position and params block present with unchanged text, new rhythm | UI | T1 | FR-73, FR-78 | UI, SP:NEW |
| TC-3.6 | UC-3-E1 | KILL(api) for 3 poll cycles on a live task page; restore | After two consecutive failed polls the polling status shows "Reconnecting…"; TC-19.5 (mvp) passes UNMODIFIED; on resume, the cursor fetch returns all missed steps; no skeleton re-appears (skeletons are first-fetch only — TC-11.2) | UI | T1 | FR-73, NFR-20 | KILL(api) |
| TC-3.7 | UC-3-E2 | Fail the first detail fetch (api 500 via fault fixture); open `/tasks/<id>` | Error state per FR-75 with fix copy; NEVER an empty step trail (assert empty-trail selector set absent); see UC-11 | UI | T1 | FR-75, AC-35 | KILL(api) |
| TC-3.8 | UC-3-EC1 | Run TC-19.8 (mvp): task with 40 steps | Passes UNMODIFIED, zero diffs; trail renders, scrolls, order preserved under the sticky/space-token layout | UI | T1 | FR-72, FR-78 | SP:LOOP |

### 3.4 UC-4 Approval queue and card

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-4.1 | UC-4 | Delay first queue fetch; open `/approvals` | Skeleton (`aria-busy`) on the queue area only on first fetch; instant content swap | UI | T1 | FR-73 | UI, SP:NEW |
| TC-4.2 | UC-4 | Run TC-20.1 (mvp) with a pending approval; scroll the queue | Queue has sticky headers + 3px rails; TC-20.1 passes UNMODIFIED, zero diffs (task, kind, action type, target, exact values, step, countdown; hash-echoed decision call; ~2 s resume) | UI | T1 | FR-72, FR-78 | UI, SP:NEW |
| TC-4.3 | UC-4 | Open `/approvals/<id>`; assert the fingerprint strip, `[secret:<ref>]` SecretChip markers, `.diff-mismatch` param rows | Every hashed field on the mono strip; chip and diff semantics identical to base (TC-20.11 mvp reference); hierarchy refined, contracts unchanged | UI | T1 | FR-78 | UI, CAN |
| TC-4.4 | UC-4 | Approve from the modernized card | Decision accepted through the unchanged endpoint contract; item moves to history (TC-20.3 mvp reference); zero new fetch paths | UI | T1 | FR-78, NFR-20 | UI, SP:NEW |
| TC-4.5 | UC-4-A1 | Reject path | TC-20.2 (mvp) passes UNMODIFIED: task shows `FAILED/APPROVAL_REJECTED` presentation restyled only | UI | T1 | FR-78 | UI |
| TC-4.6 | UC-4-A2 | Rita opens the queue and card | TC-20.7 (mvp) passes UNMODIFIED: controls absent/disabled; DB refusal path untouched (TC-23.3 mvp not affected — no diff in `approvals.py`/`policy.py`) | UI | T1 | FR-78 | UI, A |
| TC-4.7 | UC-4-E1 | Fail the first queue fetch and (separately) the first card fetch | FR-75 error state on both; NEVER the empty-queue state; card never renders with missing fields — either all hashed fields present or the error state, asserted mutually exclusive | UI | T1 | FR-75, AC-35 | KILL(api) |
| TC-4.8 | UC-4-E2 | Trigger expired / cancelled / stale-hash 409s on the modernized card | TC-20.5, TC-20.8, TC-20.9 (mvp) pass UNMODIFIED; 409 presentations render with the refined error styling; mapping logic and copy semantics unchanged | UI | T1 | FR-78 | UI, CLK |
| TC-4.9 | UC-4-EC1 | Empty queue unfiltered, then with a filter applied | TC-20.10 (mvp) passes UNMODIFIED, zero diffs; the empty state states the ACTUAL query scope in both variants (commit 4862218 invariant); unfiltered-empty copy ≠ filtered-empty copy; error markup never present (UC-11-EC1 pair) | UI | T1 | FR-74 | UI |
| TC-4.10 | UC-4-EC2 | Approval with a 2000-char value | TC-20.12 (mvp) passes UNMODIFIED: visual truncation + expander; full value and hash reachable | UI | T1 | FR-78 | UI |
| TC-4.11 | UC-4-EC3 | Script amount 4500.00 vs params 450.00 | TC-20.13 (mvp) passes UNMODIFIED: `.diff-mismatch` computed from a state token is the only chromatic element in the card; operator can still approve; never auto-rejected | UI | T1 | FR-78 | UI, SP:custom |
| TC-4.12 | UC-4 | Delay the approval-detail fetch; observe the card's loading state | The asserted loading string "Loading approval…" (present at 58e14d6, cited by `frontend/tests/e2e/a11y.spec.ts`) still renders during first fetch, now alongside/inside the skeleton presentation — condition 5: the string may not disappear or change before `a11y.spec.ts` passes unmodified | UI | T1 | FR-73, FR-78, NFR-24 | UI |

### 3.5 UC-5 Keyboard-only walkthrough and focus-visible

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-5.1 | UC-5 | Scripted keyboard-only AC-36 walkthrough: login → `/tasks/new` submit → `/approvals` approve → verification report, driven exclusively by Tab/Shift+Tab/Enter/Escape via `page.keyboard` | Every step completes; at each page load the first Tab reaches the skip link, then content controls, then nav (FR-77 order); no step of the walkthrough has an unfocusable control (activeElement sequence recorded and checked) | UI | T1 | FR-76, FR-77, AC-36 | UI, SP:NEW |
| TC-5.2 | UC-5 | Tab-traversal over all eight routes; on every focused element read computed outline (color/style/width) | One uniform focus-visible treatment = `2px solid var(--accent)` or its declared token equivalent, present at every moment; zero interactive elements focused without a visible ring | UI | T1 | FR-76, NFR-21 | UI |
| TC-5.3 | UC-5-E1 | CSSOM scan of all stylesheets served to the eight routes: enumerate rules with a `:focus-visible` (or `:focus`) compound whose declarations set `outline: none/0`, `outline-color: transparent`, or remove the accent treatment | Zero such rules introduced by this feature's diff (static check) AND zero routes where a keyboard-focused control computes to no visible indicator (dynamic check); a violation is a feature defect even if every functional test passes | UNIT | T1 | FR-76 | none |
| TC-5.4 | UC-5-EC1 | Repeat TC-5.1 with `prefers-reduced-motion: reduce` | Walkthrough completes identically; focus transitions instant (`transition-duration: 0s` on focusable state changes) | UI | T1 | NFR-22, AC-36 | UI |
| TC-5.5 | UC-5 | Run `frontend/tests/e2e/a11y.spec.ts` (implements TC-N.20 (mvp): axe-core smoke + keyboard-only approval) on this branch | Passes UNMODIFIED, zero diffs (condition 6); axe reports no critical/serious violations, approve+reject keyboard-reachable under the new styling. Genuinely NEW a11y assertions of this feature (rings, skeletons' `aria-busy`) live under TC ids in THIS doc, never by extending that file | UI | T1 | NFR-21, FR-78, NFR-24 | UI |

### 3.6 UC-6 Audit log and export

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-6.1 | UC-6 | Delay first audit fetch; open `/audit` as Rita | Skeleton on first fetch only; instant swap | UI | T1 | FR-73 | UI, A |
| TC-6.2 | UC-6 | Scroll a long events table; run TC-21.1 (mvp) | Sticky header within the scroll container; sequence ordering by (task, seq) identical; TC-21.1 passes UNMODIFIED | UI | T1 | FR-72, FR-78 | UI, SP:NEW |
| TC-6.3 | UC-6 | Open an event detail; run TC-21.9 (mvp) | Redacted payload in mono with `tabular-nums`; HashDisplay fields render unchanged; TC-21.9 passes UNMODIFIED | UI | T1 | FR-70, FR-78 | UI |
| TC-6.4 | UC-6-A1 | Run TC-21.3 (mvp) export path on this branch | Passes UNMODIFIED: JSON array in seq order, headers, `audit.exported` event — all server-side; any UI around export is class-level only (diff shows no router change, per TC-1.6(c)) | INT | T1 | FR-78, NFR-24 | SP:NEW |
| TC-6.5 | UC-6-A2 | Combined task + actor + event-type filters | TC-21.2/TC-21.4 (mvp) pass UNMODIFIED; results render in the sticky-header table identically | INT | T1 | FR-72, FR-78 | SP:NEW |
| TC-6.6 | UC-6-E1 | Fail the first audit fetch | FR-75 error state; never an empty audit table; no empty-state markup co-present | UI | T1 | FR-75, AC-35 | KILL(api) |
| TC-6.7 | UC-6-EC1 | Filter matching nothing | Scope-aware refined empty state (states what was searched); export of the same filter still `[]` (TC-21.7 mvp); error markup absent | UI | T1 | FR-74 | UI, A |
| TC-6.8 | UC-6 | Run TC-23.2 (mvp) — reconstruct a failed task from audit + report | Passes UNMODIFIED, zero diffs; zero difference in reconstructable facts | UI | T1 | FR-78, NFR-24 | UI, A |

### 3.7 UC-7 Verification report

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-7.1 | UC-7 | Delay first report fetch; open `/tasks/<id>/verification` | Skeleton on first fetch; instant swap; no arrival animation | UI | T1 | FR-73 | UI, SP:NEW |
| TC-7.2 | UC-7 | Run TC-22.1 (mvp) on a `SUCCEEDED` task; scroll the check table | Passes UNMODIFIED; sticky header on the verification-check table; per-record expected vs actual, pass/fail, timestamp, verifier identity, overall `pass`; diff highlight remains the only chromatic element | UI | T1 | FR-72, FR-78 | UI, SP:NEW |
| TC-7.3 | UC-7 | Run TC-22.3 (mvp): non-draft invoice | Safety-violation banner stays prominent under the new token hierarchy (SI-4 presentation invariant); passes UNMODIFIED | UI | T1 | FR-78 | MA:force_finalize_invoice |
| TC-7.4 | UC-7-E1 | Fail the first report fetch | FR-75 error state; NEVER an empty report section and never an "unknown" verdict string rendered where a verdict belongs | UI | T1 | FR-75, AC-35 | KILL(api) |
| TC-7.5 | UC-7-E2 | Fetch reports for the TC-22.4 (mvp) task states (PENDING/RUNNING/VERIFYING, rejected, unknown) | 409/404 server-stated "verification pending" / "no report" render restyled only, wording preserved (TC-22.4/TC-22.6 mvp pass UNMODIFIED); these states are DOM-distinct from the TC-7.4 load-failure state | UI | T1 | FR-75 boundary, FR-78 | O |
| TC-7.6 | UC-7-EC1 | Run TC-22.7 (mvp): whitespace and unicode-lookalike expected/actual | Passes UNMODIFIED; visible markers intact; monochrome mismatch highlight carries the meaning | UI | T1 | FR-78 | UI, MA |

### 3.8 UC-8 New-task form

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-8.1 | UC-8 | Keyboard + mouse submit of the Acme instruction from the modernized `/tasks/new` | Form renders from tokens (13 px labels, 14 px emphasis, focus rings per TC-5.2); POST contract unchanged — task row persisted `PENDING` with identical payload; 201 within the existing NFR-17 budget (TC-1.9/TC-2.x mvp legs pass UNMODIFIED); UI navigates to the live view showing `PENDING` with the extracting indication | UI | T1 | FR-70, FR-71, FR-76 | UI |
| TC-8.2 | UC-8-E1 | Submit over-length instruction, unknown profile, other schema rejections | 422 envelope and messages unchanged; fix-stating field-adjacent error presentation (FR-75-consistent) replaces nothing else; TC-2.20-pattern validation cases pass UNMODIFIED | UI | T1 | FR-75, FR-78 | UI |
| TC-8.3 | UC-8-EC1 | Long instruction containing `<script>`, `<img onerror>`, `javascript:` | TC-19.9 (mvp) passes UNMODIFIED: displayed escaped, no script executes — DOM-level behavior unaffected by class changes | UI | T1 | FR-78 | UI |

### 3.9 UC-9 Login

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-9.1 | UC-9 | Log in as Olivia on the modernized `/login` with network capture | Page renders from the token system in the refined nav-less shell; login executes over `POST` only with the same session/CSRF/cookie contract (TC-1.2 mvp reference passes UNMODIFIED); redirect to `/tasks` | UI | T1 | FR-71, FR-78 | BASE |
| TC-9.2 | UC-9-A1 | Rita logs in | TC-1.3 (mvp) passes UNMODIFIED; read-only nav modernized, controls absent | UI | T1 | FR-78 | BASE |
| TC-9.3 | UC-9-E1 | Wrong password, then unknown user | Identical generic 401 message in the FR-75-consistent error treatment; no enumeration difference (TC-1.4 mvp passes UNMODIFIED, message/timing contract intact) | UI | T1 | FR-75, FR-78 | BASE |
| TC-9.4 | UC-9-E2 | Exceed the login throttle | 429 `LOGIN_THROTTLED`; locked message + `Retry-After` present with the error-state treatment; counter/lock behavior unchanged (TC-1.7 mvp passes UNMODIFIED) | UI | T1 | FR-75, FR-78 | BASE |
| TC-9.5 | UC-9-E3 | Block JS hydration (init script disabling inline JS), fill the form, click login; capture requests | The submission goes out as `POST`; no `GET` request carries a query string containing credential parameters — the commit 1c20b14 guard must not regress under the restyled form | UI | T1 | FR-78, auth invariant | UI |
| TC-9.6 | UC-9-EC1 | Inspect the password field's DOM + attributes vs base | No changed `autocomplete`/visibility-toggle affordance that exposes the value; password value never appears outside the input element; no secret material in the rendered DOM | UI | T1 | FR-78, NFR-1(mvp) | UI |

### 3.10 UC-10 Restyled mock app (frozen DOM, inventory, identity)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-10.1 | UC-10-E1 | NEW module `tests/mock_app/test_frozen_dom_inventory.py` (stdlib HTML parse of responses from the existing `mock_ui` httpx fixture): for each page of §0.3 (dashboard, login, mfa, captcha, denied, customers/jobs/invoices × list/new/detail), resolve every frozen selector — header nav links, `table`/`th`/`td`, `#q`, `.alert`, `.field-error`, `nav.pager`, `dt`/`dd`, pager links, `injected` note — and compare to the machine-readable inventory encoded in the module (captured from base 58e14d6) | Byte-stable per selector: unchanged count, tag, id, `name` attribute, class list, and visible text — including header nav strings ("Mock Business App", Dashboard/Customers/Jobs/Invoices/Log out); any diff fails the test naming the page+selector (FR-80) | INT | T1 | FR-80, NFR-24 | mock_ui |
| TC-10.2 | UC-10-E1 | CSS static guard (same new module, static parse of `base.html`'s `<style>` + Jinja style partials): flag any declaration setting `display: none|contents`, `visibility: hidden|collapse`, `opacity: 0`, or `font-size: 0` on pre-existing nodes unless the rule is scoped inside a `@media (max-width: <1280px)` block | Zero unscoped hits. All four properties are checked because `worker/sanitizer/extract.py` `shown()` (lines 34–41) filters computed `display`, `visibility`, `opacity` AND `font-size` at the fixed 1280×800 viewport — hiding a node by any of the four at ≥1280 px would silently change the sanitized snapshot and the ref table (ruling 2a, condition 1) | UNIT | T0 | FR-80 | none |
| TC-10.3 | UC-10 | Dynamic computed-visibility proof: render each mock page in the worker's context (1280×800, the real Chromium, via the existing harness) and run the extract DOM-walk; compare the resulting visible-node inventory (tag/role/text sequence feeding the snapshot + `data-bp-ref` table) against the same capture taken at base 58e14d6 (baseline artifact committed with the feature) | Node sequence and texts identical — the restyle cannot flip computed visibility (incl. opacity/font-size collapse) of any existing node at ≥1280 px even via cascade/specificity effects the static guard cannot reason about; sanitized snapshot equals baseline (ruling 2a mechanical in the runtime) | INT | T2 | FR-80 | mock_ui, worker ctx |
| TC-10.4 (RETIRED) | UC-10-E1 | RETIRED (ci-first-green, 1c6811d): Gate check on the branch: `git diff 58e14d6 -- tests/ docs/qa/` parsed for hunks on paths existing at 58e14d6 (new files allowed — ruling 4); separately `git diff 58e14d6 -- package-lock.json uv.lock` empty | Zero hunks on pre-existing test/QA files; zero lockfile diffs (NFR-19, NFR-24, AC-32); the check runs as a CI step/vitest, fails the build, never a review note | UNIT | T1 | NFR-24, AC-32, AC-33, FR-80 | none |
| TC-10.5 | UC-10 | Run `make tracer` (T1 smoke) and the full TC-3.x/TC-4.x/TC-5.x/TC-7.x/TC-10.x (mvp) E2E legs plus the UI-tier suite on this branch | All pass UNMODIFIED, zero diffs — the behavioral half of the freeze proof: every worker step, verification read and login/MFA/captcha/denied page flow behaves as before the restyle | E2E | T2 | FR-80, NFR-24, AC-32 | SP:NEW |
| TC-10.6 | UC-10-A1 | Trigger MA faults (login_reject, validation_error_job, mfa_challenge, captcha_challenge, access_denied, inject_text); render the pages | `.alert`, `.field-error` and the `injected` note render with unchanged text/structure (TC-10.x mvp pass UNMODIFIED); computed contrast of each indicator on the light theme ≥ 4.5:1 (text) / ≥ 3:1 (boundaries) — AC-34 mock half; indicators perceivable without color alone (text present) | INT | T1 | FR-81, NFR-21, AC-34 | MA |
| TC-10.7 | UC-10-EC1 | Identity-separation check: capture mock dashboard + customers list and console `/tasks` at 1280; assert programmatically: mock `<body>` computed background is light (relative luminance > 0.5) and console's is dark (< 0.5); no token file or CSS served by either app is shared with the other (byte-path check) | The two apps are provably dissimilar in theme with zero shared styling surface; side-by-side captures committed for human confirmation (FR-81; evidence, not pixel diff) | UI | T2 | FR-81, AC-31 | UI |
| TC-10.8 | UC-10-EC2 | Load each mock page with request logging for all subresources; separately GET a hypothetical `/static/*.css` path | Zero stylesheet subresource requests (all CSS is the inline `<style>` block in `base.html` / inline-rendered partials); any such path 404s; no new route/mount exists in the diff (PRD 3.7, FR-79) | INT | T1 | FR-79, NFR-19 | mock_ui |
| TC-10.9 | UC-10 | Full scripted Acme run against the restyled mock app; compare DB rows (mock + BrowserPilot), step sequence and audit event-type sequence against the stored base-58e14d6 baseline | Identical in steps, rows and audit sequence (determinism NFR-12 of MVP preserved); task reaches `VERIFYING`→`SUCCEEDED` via the unchanged verifier path (TC-7.1 mvp reference); a diff attributable to the restyle is a DEFECT | E2E | T2 | FR-80, UC-10 postcondition | SP:NEW |
| TC-10.10 | UC-10-E1 | Security-flavored template checks (condition 7, security pre-review slice): grep diff for `\|\s*safe` in `mock_app/**/templates/**` (none may be added); assert every `<style>` block in the templates is a static literal — zero Jinja `{{`/`{%` interpolation inside; render a page echoing a hostile injected value and assert HTML escaping | No `\|safe` anywhere in templates; no request/DB data interpolated into CSS (CSS-injection sink closed); Jinja autoescape remains on (Starlette default, no override in diff); injected markup renders escaped | SEC | T1 | FR-79, FR-80 | mock_ui |
| TC-10.11 | UC-10-EC3 | Viewport 375 px, every mock page | No page-level horizontal scroll (same scrollWidth check as TC-1.9); narrow-viewport hiding is permitted ONLY for nodes absent from the worker selector set of `config/profiles.yaml` + the §0.3 inventory (cross-checked against TC-10.1's machine-readable inventory) | UI | T1 | NFR-23, FR-80 | mock_ui |

### 3.11 UC-11 Load-failure invariant (cross-surface, tri-state)

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-11.1 | UC-11 | AC-35 matrix: for EACH of the five async surfaces (task list, task detail/step trail, approval queue, approval detail, audit log, verification report — six pages, five surface kinds) with the api stopped AND with a forced-500 fixture at initial load | The FR-75 error state renders: names the failure, states the fix, includes a retry control, FR-48-consistent presentation; the empty-state selector set is absent from the DOM on every variant — never empty list, empty trail, blank report, or "unknown verdict" | E2E | T1 | FR-75, AC-35 | KILL(api) |
| TC-11.2 | UC-11 | Restore the api; (a) click retry on a failed surface; (b) on a live surface let polling recover; throughout, run a MutationObserver counting skeleton (`aria-busy`) mounts after the first resolve | Retry/poll reloads normal content; ZERO skeleton re-mounts after first resolve (skeletons are first-fetch only, NFR-20); recovery semantics match TC-19.5 (mvp, unmodified) | UI | T1 | NFR-20, FR-73 | KILL(api) |
| TC-11.3 | UC-11-E1 | Fetch a verification report for a `PENDING`-state and an unknown-id task under fault conditions | 409 renders "verification pending", 404 "no report" per TC-22.4/TC-22.6 (mvp) — server-stated states, DOM-distinct from the generic FR-75 load-failure state; the generic treatment never overwrites them | UI | T1 | FR-75 boundary | O |
| TC-11.4 | UC-11-EC1 | Per surface, drive all three states (pending via delay, empty via no rows, error via fault) and record the three selector fingerprints; run the existing `frontend/tests/e2e/load_failures.spec.ts` UNMODIFIED | The three DOM fingerprints are pairwise disjoint on every surface (no selector appears in two states' sets); approvals queue (highest-risk, scope-aware TC-20.10) explicitly included: error markup ≠ empty markup even restated | UI | T1 | FR-74, FR-75, NFR-24 | UI |
| TC-11.5 | UC-11-EC2 | Error state computed-style audit: `--state-err`/`--state-err-on` pairs on the error surface ≥ 4.5:1; repeat with reduced motion and at 375 px | Contrast AA on its surface in all modes; fix text present as visible text (no icon-only signaling — assert the fix copy node exists and is visible per design.md ban-list) | UI | T1 | NFR-21, NFR-22, NFR-23 | UI |

### 3.12 UC-12 Visual-evidence chain, accessibility runs, governance

| TC | UC | Test (steps) | Expected result | Lvl | Tier | Refs | Fixture |
|----|----|--------------|-----------------|-----|------|------|---------|
| TC-12.1 | UC-12 | Scripted capture (Playwright, under `frontend/tests/`, resolving URLs per design.md §Preview from the test stack): "before" set from a SEPARATE worktree checked out at 58e14d6 with its own `COMPOSE_PROJECT_NAME` (D-4); "after" set from this branch. Matrix: 8 console routes × {1280, 375} and 7 mock pages × {1280} — dashboard, customers list/detail, jobs list/detail, invoices list/detail (erratum 2026-11-11: the trailing ", login" was part of the same arithmetic slip as "all 30 paths" — mock login is NOT a capture cell; the console `/login` capture is the login-page evidence; 8×2+7 = 23) | Every PNG exists under `docs/design/ui-modernization/{before,after}/` at a deterministic filename derived from route+width+set; committed manifest lists 23 paths per set (46 before+after); capture is scripted and rerunnable (no manual step; the human reviews evidence, does not produce it) | UI | T3 | AC-31 | compose-test ×2 |
| TC-12.2 | UC-12-EC2 | Vitest file-existence check: enumerate the manifest against the capture matrix (8×2 + 7 pages, before+after) | Every matrix cell present; a missing capture makes AC-31 unmet and fails the check before the gate passes | UNIT | T1 | AC-31 | none |
| TC-12.3 | UC-12 | Per listed console route: axe-core run diffed against the base-58e14d6 violation baseline (stored artifact); both themes' contrast pairs recorded (TC-1.10 console half, TC-10.6 mock half) | Zero NEW axe violations on every route (existing TC-N.20 stays green unmodified as the floor); the AC-34 contrast artifact records every named pair at ≥ 4.5:1 / ≥ 3:1 | UI | T1 | NFR-21, AC-34 | UI |
| TC-12.4 | UC-12 | Reduced-motion instant-swap proof per async surface: emulate `prefers-reduced-motion`; double-frame capture across the skeleton→content boundary (pause-and-shoot in one animation frame pair) | Successive frames during the swap differ ONLY by content presence — zero in-between animation states; with motion enabled, skeleton pending indicator uses only `--duration-*`/`--ease-*` tokens (CSSOM check) | UI | T2 | FR-73, NFR-22, AC-37 | UI |
| TC-12.5 | UC-12-E1 | NEW `frontend/tests/unit/token_parity.test.ts` (vitest, in the same wave as the tokens.css/design.md amendment — condition 3): (a) bidirectional parity: every token name cited in `.claude/rules/design.md` is defined in `tokens.css` and vice versa; (b) every `var(--x)` referenced in `frontend/src/**` resolves to a `tokens.css` definition; (c) no raw hex/rgb outside `tokens.css` | All three assertions pass; FR-82/AC-38 hold mechanically; a stray hex or orphan token fails the build (UC-12-E1: gate failure, not a review note) | UNIT | T0 | FR-82, FR-69, AC-38 | none |
| TC-12.6 | UC-12-E1 | NEW vitest case mirroring the existing `eslint_guard.test.ts`/`fixtures/DangerousFixture.tsx` pattern: a NEW fixture file using a JSX `style` attribute is linted with the NEW `no-restricted-syntax` selector added to `frontend/eslint.config.mjs` | ESLint reports the error on the fixture (rule proven live); the product-source walk passes; the EXISTING guard fixture/test files are unchanged (NFR-24 — mirror, never modify) RE-ANCHORED (ci-first-green, 7fbf27c): sha256 pins of the 58e14d6 blobs. | UNIT | T0 | FR-69, FR-71, NFR-24 | none |
| TC-12.7 | UC-12-EC1 | Parallel-system scan of the diff: exactly one token source (`frontend/src/styles/tokens.css`) still exists and is imported first by `globals.css`; no new CSS pipeline/config (tailwind/postcss/sass) files appear in the diff; no `@import` of anything outside the repo's own files | Single-source-of-truth governance holds (FR-82, C12-adjacent hygiene); design.md + tokens.css remain the only declaration pair | UNIT | T1 | FR-82 | none |

---

## 4. Traceability: UC scenario → TC

| Scenario | TCs |
|---|---|
| UC-1 primary (steps 1–5) | 1.1, 1.2, 1.3, 1.4, 1.5, 1.12 |
| UC-1-A1 | 1.8 |
| UC-1-A2 | 1.6 |
| UC-1-E1 | 1.7 |
| UC-1-EC1 | 1.9 (+12.1 capture) |
| UC-1-EC2 | 1.10, 12.3 |
| UC-1-EC3 | 1.11 |
| UC-2 primary | 2.1, 2.2, 2.3 |
| UC-2-A1 / A2 | 2.4 / 2.5 |
| UC-2-E1 | 2.6 (canonical: 11.1) |
| UC-2-EC1 / EC2 | 2.7 / 2.8 |
| UC-3 primary | 3.1, 3.2, 3.3, 3.4 |
| UC-3-A1 | 3.5 |
| UC-3-E1 / E2 | 3.6 / 3.7 |
| UC-3-EC1 / EC2 | 3.8 / 3.4 |
| UC-4 primary | 4.1, 4.2, 4.3, 4.4, 4.12 |
| UC-4-A1 / A2 | 4.5 / 4.6 |
| UC-4-E1 / E2 | 4.7 / 4.8 |
| UC-4-EC1 / EC2 / EC3 | 4.9 / 4.10 / 4.11 |
| UC-5 primary (incl. step 5) | 5.1, 5.2, 5.5 |
| UC-5-E1 | 5.3 |
| UC-5-EC1 | 5.4 |
| UC-6 primary | 6.1, 6.2, 6.3 |
| UC-6-A1 / A2 | 6.4 / 6.5 |
| UC-6-E1 | 6.6 |
| UC-6-EC1 | 6.7 |
| UC-7 primary | 7.1, 7.2, 7.3 |
| UC-7-E1 / E2 | 7.4 / 7.5 |
| UC-7-EC1 | 7.6 |
| UC-8 primary | 8.1 |
| UC-8-E1 / EC1 | 8.2 / 8.3 |
| UC-9 primary | 9.1 |
| UC-9-A1 | 9.2 |
| UC-9-E1 / E2 / E3 | 9.3 / 9.4 / 9.5 |
| UC-9-EC1 | 9.6 |
| UC-10 primary | 10.1, 10.2, 10.3, 10.9 |
| UC-10-A1 | 10.6 |
| UC-10-E1 | 10.1, 10.4, 10.5, 10.10 |
| UC-10-EC1 / EC2 / EC3 | 10.7 / 10.8 / 10.11 |
| UC-11 primary (steps 1–4) | 11.1, 11.2 |
| UC-11-E1 | 11.3 |
| UC-11-EC1 / EC2 | 11.4 / 11.5 |
| UC-12 primary | 12.1, 12.3 (step 3), 12.4 |
| UC-12-E1 | 12.5, 12.6, 12.7 |
| UC-12-EC1 / EC2 | 12.7 / 12.2 |

All 12 primary flows, 11 alternative flows, 17 error flows and 22 edge cases of the use-case document map to ≥ 1 TC (the task briefing's "10/18/23" counts differ from the file by ±1 on A/E/EC — the file's enumerated flows above are authoritative; nothing is unmapped).

## 5. Traceability: requirements → TC

| Req | TCs | | Req | TCs |
|---|---|---|---|---|
| FR-69 | 1.1, 1.6, 12.5, 12.6 | | FR-76 | 5.2, 5.3, 8.1 |
| FR-70 | 1.2, 1.3, 6.3, 8.1 | | FR-77 | 1.4, 5.1 |
| FR-71 | 1.1, 1.3, 1.12, 8.1, 9.1 | | FR-78 | 1.7, 1.8, 2.2, 3.2–3.4, 4.2–4.12, 6, 7, 8.3, 9, 10.5, 5.5 |
| FR-72 | 1.5, 2.3, 4.2, 6.2, 7.2 | | FR-79 | 10.6–10.10 |
| FR-73 | 2.1, 2.5, 3.1, 4.1, 4.12, 6.1, 7.1, 11.2, 12.4 | | FR-80 | 10.1–10.5, 10.9, 10.10, 10.11 |
| FR-74 | 2.7, 4.9, 6.7, 11.4 | | FR-81 | 10.6, 10.7 |
| FR-75 | 2.6, 3.4, 3.7, 4.7, 4.8, 6.6, 7.4, 7.5, 8.2, 9.3, 9.4, 11.1–11.5 | | FR-82 | 12.5, 12.7, 2 (governance) |
| NFR-19 | 1.6, 10.4, 10.8 | | NFR-22 | 2.5, 5.4, 11.5, 12.4 |
| NFR-20 | 1.11, 2.8, 3.2, 11.2 | | NFR-23 | 1.9, 10.11 |
| NFR-21 | 1.8, 1.10, 5.2, 5.5, 10.6, 11.5, 12.3 | | NFR-24 | 10.4, 10.5, §2 register, 1.8, 3.2, 4.9, 5.5, 12.6 |
| AC-31 | 12.1, 12.2, 10.7 | | AC-35 | 11.1 (+2.6, 3.7, 4.7, 6.6, 7.4) |
| AC-32 | 10.4, 10.5 | | AC-36 | 5.1, 5.4, 1.4 |
| AC-33 | 1.6, 10.4 | | AC-37 | 2.1, 2.5, 4.9, 11.4, 12.4 |
| AC-34 | 1.10, 10.6, 11.5, 12.3 | | AC-38 | 12.5, 12.7 |

## 6. Gaps, waivers and honest limits

- **G-U1 (tolerated):** Hydration warnings (TC-2.8) and page errors can only be observed through the browser console channel. This is the one place §0.5's "never on log lines" touches a console stream; it is a user-observable runtime signal of the product itself, not a server log, and is accepted as such.
- **G-U2 (blocked-infra until the before-baseline artifacts exist):** TC-1.5, 10.3 and 12.3 compare against base-58e14d6 captures. The capture harness (TC-12.1) must run on the base worktree FIRST; until those committed baseline artifacts exist those comparisons are BLOCKED-INFRA. Sequencing is a planning matter (capture slice precedes them).
- **G-U3 (stated limit):** "Instant content swap" (FR-73) is proven by frame-pair equality (TC-12.4) and absence of transition/animation declarations (CSSOM), not by wall-clock timing — headless timing is nondeterministic per MVP determinism rules; no TC sleeps on wall-clock.
- **G-U4:** No automated pixel-comparison between before/after is asserted — by design (§1.3): AC-31 is an evidence chain reviewed by a human at the T3 gate; the machine half is TC-12.2's manifest completeness.
- Every TC above is automatable; TC-12.1's human review of captures is the only non-script step and it is an evidence gate, not a case.

## 7. Case counts

- **Total: 89 owned TCs (91 authored; TC-1.6, TC-10.4 retired by ci-first-green)** — UC-1: 11, UC-2: 8, UC-3: 8, UC-4: 12, UC-5: 5, UC-6: 8, UC-7: 6, UC-8: 3, UC-9: 6, UC-10: 10, UC-11: 5, UC-12: 7.
- **By tier:** **T0: 3** (10.2, 12.5, 12.6; 1.6 retired) · **T1: 79** (10.4 retired) · **T2: 6** (2.8, 10.3, 10.5, 10.7, 10.9, 12.4) · **T3: 1** (12.1).
- **New-file tests:** 1 Python module (`tests/mock_app/test_frozen_dom_inventory.py` — TC-10.1/10.2), N vitest/Playwright files under `frontend/tests/` (TC-1.1–1.5, 1.9–1.12, 2.1/2.3/2.5/2.7/2.8, 3.1/3.5, 4.12, 5.1–5.4, 6.1/6.2/6.7, 7.1, 9.1–9.6, 10.4/10.6–10.11, 11.1–11.5, 12.1–12.7); the rest are suite-reference (zero-diff) cases resolved by TC-10.4's gate.

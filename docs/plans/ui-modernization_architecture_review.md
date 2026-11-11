# Architecture Review — ui-modernization

Date: 2026-11-11 · Reviewer: architect · Branch: feat/ui-modernization @ base 58e14d6
Inputs: PRD §3, docs/use-cases/ui-modernization_use_cases.md, .claude/rules/{architecture,design,security}.md,
frontend/next.config.ts, frontend/src/middleware.ts, mock_app/src/mock_app/ui/, config/profiles.yaml,
backend/src/browserpilot/worker/, root pyproject.toml (import-linter), existing scripts/ + guard tests.

## Verdict: PASS-WITH-CONDITIONS

Presentation-only scope is architecturally sound: no contract (C1-C13), module-boundary, schema, endpoint,
or dependency violation exists in the plan as scoped. Conditions 1-7 below are mandatory.

## 1. Module-boundary neutrality — CONFIRMED

- No Python imports change: contracts/, domain/, worker/, verifier/, api/, orchestrator/ untouched;
  C1-C13 (import-linter, root pyproject.toml) cannot move. config/profiles.yaml is unchanged.
- Frontend CSP confirmed inline-style-hostile: frontend/src/middleware.ts emits default-src 'self' with
  NO style-src exception and a nonce only for Next-injected styles → style= attributes and hand-written
  <style> in frontend/ are runtime-blocked (FR-71 holds).
- Mock app sends NO CSP headers (verified mock_app/src/mock_app/ui/app.py) and is a separate uv workspace
  → inline <style> in base.html is legal there and only there. FR-79 confirmed safe.

## 2. DOM-freeze surface — enumeration + RULING (verification mechanism)

Consumers of mock-app DOM (all must stay green unmodified):

| Surface | Dependency | Safe because |
|---|---|---|
| config/profiles.yaml -> customer_search (table tbody tr, td:nth-child(1..2), id_href_regex, q), submit_label, field labels, login_failure_text, unrecoverable_errors | structural selectors + visible text | FR-80 freezes all of it |
| worker/executor.py:614-618 get_by_text(cond.text); :777 ".field-error, [role='alert']" | text + frozen classes | FR-80 |
| worker/sanitizer/extract.py DOM walk -> sanitized snapshot + data-bp-ref table | tag/role/text walk FILTERED BY COMPUTED STYLE (lines 35-37 skip display:none / visibility:hidden|collapse; line 182 skips 0x0 boxes) | CONDITION 1 — see 2a |
| tests/mock_app/test_mock_ui_and_faults.py | raw-HTML substrings (<dd>draft</dd>, >Log in</button>, data-captcha="true", action="/admin/invoices/1/send", "37 customers found (page 1 of 4)") | FR-80 markup freeze |
| safety/integration tests via snapshots (injected, redaction, steering) | escaped text through TB2 sanitizer | FR-80 text freeze |
| mock-verify | own DB, never DOM | unaffected |

No Playwright locator usage exists anywhere under tests/ (the worker is the only DOM consumer).

RULING (2a) — computed-visibility constraint. Because extract.py filters on computed style at the worker's
fixed 1280x800 viewport (worker/contexts.py:192), a CSS-only restyle can still change snapshot/ref-table
contents — and with them the sanitized payloads and the audit sequence UC-10 promises identical. The
mock-app CSS MUST NOT flip computed visibility (display:none/contents, visibility:hidden/collapse, or
zero-box collapse) of any pre-existing node at >=1280 px. Media queries at narrower widths are allowed
(the worker never runs there). Sub-case: adding DOM nodes (even hidden ones) is out — FR-80 already
limits changes to <style> content plus class hooks on existing elements.

RULING (2b) — the frozen-selector inventory check lives here (new files only):
1. tests/mock_app/test_frozen_dom_inventory.py (new, pytest, stdlib HTML parse + the existing mock_ui
   httpx fixture): per listed page, assert every frozen selector of use-case §0.3 resolves with unchanged
   count, tag, id, name attribute, classes, and visible text; the machine-readable inventory is encoded
   in the module. Plus the CSS static guard: scan base.html (+ style partials) and fail on unscoped
   display:(none|contents) / visibility:(hidden|collapse) rules — Condition 2a made mechanical.
2. Behavioural proof stays with the unchanged suites: make tracer + TC-3/4/5/7/10 E2E legs.
Tagged with new ui-modernization TC ids per the TC convention.

## 3. Token governance — RULING (AC-38 / FR-82 mechanized without a parallel system)

Extend the EXISTING frontend gates; no new top-level tooling:
- New frontend/tests/unit/token_parity.test.ts (vitest, already a gate via npm test):
  (a) every --token name cited in .claude/rules/design.md is defined in tokens.css and vice versa (AC-38);
  (b) every var(--x) referenced in frontend/src/** resolves to a tokens.css definition;
  (c) no raw hex/rgb outside tokens.css (file-scan assertion — the ban-list made mechanical).
- frontend/eslint.config.mjs: add a no-restricted-syntax selector rejecting the style JSX attribute,
  proved by a seeded fixture + case in a NEW frontend/tests/unit/ file (mirrors the
  DangerousFixture.tsx / eslint_guard.test.ts pattern; fixtures stay excluded from the product walk).
- AC-33's diff-grep remains the per-run gate check; the above are the standing checks.

## 4. NFR-24 wording — RULING the planner can cite

"Zero modifications to files under tests/ and docs/qa/" means ZERO MODIFICATION HUNKS ON FILES THAT EXIST
AT BRANCH BASE 58e14d6. Creating NEW files is not modifying one, and is required — an untestable feature
contradicts .claude/rules/testing.md ("the QA case ... precedes the test implementation"). Therefore:
- This feature's QA doc docs/qa/ui-modernization_test_cases.md is a new file — expected, not a violation.
- Console test additions land in frontend/tests/ (vitest + Playwright), outside the root tests/ tree
  entirely — the preferred home for all frontend-side coverage of this feature.
- Mock-app DOM-freeze coverage lands as a NEW module under tests/mock_app/ (ruling 2b).
- New TC ids go to a NEW docs/plans/ui-modernization_tc_assignment.md, consumed via
  check_tc_coverage.py --assignment <file> (the parameter exists — the script is NOT modified).
- AC-32 "no test-file diffs" is read identically: no diff to pre-existing test files.

## 5. Loading skeletons on a polling SPA — CONFIRMED pattern + one hazard

Pattern is implementable without touching usePolling: the skeleton gates on a per-surface "first fetch
resolved" flag (component state), never on PollStatus; poll ticks swap content with no skeleton
re-appearance and no arrival animation (NFR-20, design.md motion rule). Three-state discrimination stays
component-side on the existing pattern the suite already asserts (role="alert" error banner vs empty copy
— frontend/tests/e2e/load_failures.spec.ts proves the pair):
{ pending -> .skeleton (aria-busy, removed on content arrival, no frozen-needle text inside);
  failed -> role="alert" banner extended with fix copy; empty -> refined action-inviting empty state }.
role="alert" stays error-exclusive so UC-11-EC1 DOM assertions hold.
CONDITION: no existing asserted loading string may disappear — e.g. the approval card's
"Loading approval…" appears in frontend/tests/e2e/a11y.spec.ts (an existing test that must pass
unmodified, ruling 4); verify before replacing it with the skeleton.

## 6. Visual-evidence chain (AC-31) — RULING, no new infra

All plumbing exists since S9: frontend is the test-stack edge with Docker-assigned published ports
(docker-compose.test.yml; Makefile BP_EDGE_SERVICE=frontend:3000); mock-app publishes 8081 on a
non-internal network. Capture = reuse the existing Playwright devDependency via a script/spec under
frontend/tests/, resolving URLs per design.md §Preview. The "before" set runs from a separate worktree
checked out at 58e14d6 with its own COMPOSE_PROJECT_NAME (D-4). Land under
docs/design/ui-modernization/{before,after}/ with a committed manifest of the full matrix
(8 routes x {1280,375} + 7 mock pages @1280); UC-12-EC2 completeness = manifest paths exist (a vitest
file-existence check may assert it). No compose/CI change.

## 7. Security flags

- FLAG ONE SLICE: the mock-app base.html/template restyle — pre-review checklist: Jinja autoescape stays
  on (Starlette Jinja2Templates default — verified no override; no |safe anywhere in templates today;
  none may be added), the <style> block remains a static literal (interpolating request/DB data into CSS
  is a CSS-injection sink), no new response headers, no route added to serve CSS (FR-79).
- No other slice needs security pre-review: middleware.ts, api/, worker, verifier, and config are outside
  every changeset; the fixed-default sensitive paths are untouched by this feature's file set.

## Conditions / Action items

1. [STRUCTURAL] Mock-app CSS preserves computed visibility of every existing node at >=1280 px (ruling
   2a); encoded as the CSS-guard half of tests/mock_app/test_frozen_dom_inventory.py.
2. Ship the frozen-selector inventory check as new files per ruling 2b before any template slice merges.
3. Ship frontend/tests/unit/token_parity.test.ts + the eslint style-attribute rule (ruling 3) in the same
   wave as — not after — the tokens.css/design.md amendment (FR-82 drift is a defect).
4. Apply ruling 4's NFR-24 reading verbatim in the plan; gate check = git diff <base> -- tests/ docs/qa/
   contains no hunks on pre-existing paths.
5. Skeleton rollout must preserve existing asserted loading strings (ruling 5 hazard).
6. CORRECTED RECORD: the use-cases doc's "ambiguity 1" resolution is wrong — TC-N.20 IS a literal QA case
   (docs/qa/browserpilot-mvp_test_cases.md:954, axe a11y + keyboard-only approval smoke; S8-owned per
   browserpilot-mvp_tc_assignment.md:130; implemented in frontend/tests/e2e/a11y.spec.ts). qa-planner:
   key this feature's a11y assertions to TC-N.20 (it must pass unmodified) and add any new a11y cases
   only under new ui-modernization TC ids.
7. Security pre-review scoped to the mock-app template slice only (item 7).

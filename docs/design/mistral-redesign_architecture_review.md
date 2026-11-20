# Architecture Review — mistral-redesign

Date: 2026-11-20 · Reviewer: architect · Branch: feat/mistral-redesign @ base 726ed3f (ui-modernization final state)
Inputs: PRD §4 (docs/PRD.md:502-607), docs/use-cases/mistral-redesign_use_cases.md,
.claude/rules/{architecture,design,security}.md, .claude/CLAUDE.md, the real tree
(frontend/src/**, frontend/tests/**, mock_app/src/mock_app/ui/templates/**,
tests/mock_app/**, frontend/eslint.config.mjs, frontend/src/middleware.ts, docs/design/ui-modernization/**).

## Verdict: PASS-WITH-CONDITIONS

Presentation-only scope is architecturally sound as scoped: no C1-C13 import-boundary, module, schema,
endpoint or dependency rule is disturbed by a diff confined to frontend token/CSS/class files,
mock-app template style blocks, frontend test re-anchoring, design.md and docs. Conditions 1-9 below
are mandatory; 1 and 2 are documentation contradictions that must be fixed before slices are planned.

## 1. Module-boundary neutrality — CONFIRMED

- Claimed file set verified to exist and to be presentation-only:
  frontend/src/styles/tokens.css (38 token declarations), frontend/src/app/globals.css (239 lines),
  frontend/src/components/ (13 components — PRD "…~15" is loose wording), the eight routes under
  frontend/src/app/ (login, tasks, tasks/new, tasks/[id], tasks/[id]/verification, approvals,
  approvals/[id], audit — all present), mock_app/src/mock_app/ui/templates/base.html,
  .claude/rules/design.md, frontend/tests/**, docs/**. No contracts/, domain/, db/, api/,
  orchestrator/, providers/, worker/, verifier/ or mock_app router/module file is in scope;
  Python imports do not move, so C1-C13 (import-linter via `make lint`) cannot change and
  AC-47 re-runs them as the check.
- C12 holds structurally and stays untouched: NEXT_PUBLIC_* is exactly NEXT_PUBLIC_API_ORIGIN
  (frontend/src/lib/api.ts, app/api/[...path]/route.ts, app/logout/route.ts — server-side origin
  rewrite only); react/no-danger is an eslint error (frontend/eslint.config.mjs:21). No
  dangerouslySetInnerHTML exists in frontend/src today; none may be introduced.
- CSP interaction confirmed: frontend/src/middleware.ts:16-24 emits
  `default-src 'self'; script-src 'self' 'nonce-…'; …` with NO style-src exception. Consequence
  carried into Condition 6: `view-transition-name` and all View Transition CSS must come from
  classes in globals.css — a JSX `style=` attribute, a `style.setProperty()` call, or a
  script-created `<style>` tag would be runtime-blocked and is an eslint/TC-C.12 failure at
  build time as well. Mock app serves no CSP (confirmed in the ui-modernization review, §1) —
  inline `<style>` in base.html is legal there and only there.
- NFR-25 "zero behavior" is consistent with the tree: nothing in the claimed set executes
  state-machine, guard, auth or model-path logic.

## 2. Mock-app DOM freeze — mechanism verified, with one CONTRADICTION (Condition 1)

What actually enforces the freeze today (all under tests/, none may be edited this feature):
- TC-10.1 test_frozen_dom_inventory (tests/mock_app/test_frozen_dom_inventory.py:583-588):
  selector-level inventory (tag/id/name/classes/visible text) of the 13 frozen selectors per page,
  compared against a committed INVENTORY captured at ui-modernization. A `<style>`-only edit passes;
  any change to a frozen selector's structure, classes or text fails. Attribute VALUES are not
  frozen (by design).
- TC-10.2 test_css_no_unscoped_hiding (:659-666): static parse of every `<style>` block in every
  template; bans display:none|contents, visibility:hidden|collapse, opacity:0, font-size:0 outside
  `@media` max-width<1280px — the sanitizer-visibility invariant (worker/sanitizer/extract.py shown()).
- TC-10.8 test_no_stylesheet_subresources (:673-687): zero `<link rel=stylesheet>`, /static/*.css
  404s, AND the hard file-set assertion
  `git diff 58e14d6 --name-only -- mock_app/ == ["mock_app/src/mock_app/ui/templates/base.html"]`.
- TC-10.10 test_template_injection_closed (:695-712): no `|safe`; **no Jinja (`{{`/`{%`) inside any
  `<style>` block**; hostile injection still escaped.
- TC-10.3 (tests/mock_app/test_worker_visibility_baseline.py): replays the worker's visibility walk
  against docs/design/ui-modernization/baselines/worker.json — a CSS-only restyle that flips any
  node's computed visibility fails with a diff.

Templates surveyed: only base.html carries a `<style>` block (lines 7-74); the 14 per-page
templates carry none.

**Contradiction**: FR-92 / PRD 4.3 / 4.9 / UC-0.4 / UC-7-EC1 permit "per-template inline-rendered
style blocks". Any edit to customers.html et al. (direct `<style>`, or a Jinja include inside one —
also banned by TC-10.10) breaks TC-10.8's base.html-only name diff — and FR-93/NFR-30 require that
test to pass UNCHANGED. One of the two must go; see Condition 1.

**Byte-identical caveat**: no automated check diffs non-style markup byte-for-byte. Frozen-selector
inventory + file-name diff + visibility replay cover the listed selectors, the file set and computed
visibility; an unlisted DOM tweak (a new wrapper element, text in a non-frozen node) would slip
through every automated guard and be caught only by AC-41's manual git-diff review. See Condition 3.

## 3. Token architecture — single source confirmed; rename enumeration REQUIRED (Conditions 4, 5)

- Source-of-truth chain verified: one tokens.css (TC-12.7 enforces one file, imported first by
  globals.css), bidirectional design.md↔tokens.css parity plus "every var(--x) resolves"
  (frontend/tests/unit/token_parity.test.ts (a)-(c), [TC-12.5]). Today: ~38 defined tokens, ~55
  var() references across globals.css (75 in-file refs counted; dominant: --border 14,
  --on-surface-muted 9, --state-err 7, --state-warn 6, ok/info 5, --rail 4…). The old palette is
  raw hex (#0f1115 etc.); hex→oklch is a pure value change and passes the parity guards as long as
  only tokens.css carries literals.
- The state mapping is NOT a pure rename of five families: the new law is role-keyed
  (proposed/waiting/approved/verified/failed/neutral = violet/amber/azure/teal/coral/slate) while
  the code today keys tones ok/warn/err/info/neutral (frontend/src/lib/format.ts:18-26) and
  `badge-${tone}` classes (StatusBadge.tsx, FlagChip.tsx). recommended strategy: KEEP the existing
  physical token names (--state-ok/warn/err/info/neutral, --accent, surfaces) and retune their
  values onto the six hues — warn=amber, err=coral, ok=teal, info=azure, neutral=slate — then
  resolve the one uncovered role (proposed=violet) either by an alias layer
  (--state-proposed: var(--state-…)) or by adding --state-violet. Whichever way: the plan MUST
  ship an explicit keep/rename/add table and land token names, every var() call-site and the
  design.md Token Registry in the SAME commit — otherwise parity tests (a) and (b) fail mid-feature.
- --accent must be retargeted (ink on paper) since Decision 1/4 move primary chrome to ink; the
  focus ring today is `2px solid var(--accent)` (globals.css:31) and
  a11y_diff_axe.spec.ts:233 / modernization_nav.spec.ts:132 read the ring color from the token at
  runtime — those re-anchor themselves; they also prove FR-94's surface is bounded.
- Gap: the tone-mapping change lives in frontend/src/lib/format.ts, which PRD 4.9 does not list
  (see Condition 4). format.test.tsx asserts no tone values, so only the lib file changes.

## 4. View-transition route fade — feasible without dependencies or config (Condition 6)

- Installed Next is 15.5.29; `startViewTransition` appears in its dist only inside the
  `app-page-experimental` runtimes — framework-level route-transition integration needs an
  experimental next.config.ts flag, which is a CONFIG change PRD 4.8 itself forbids. So the
  acceptable mechanism is the one FR-89 implies: a minimal client component under
  frontend/src/app/ (layout level) that calls `document.startViewTransition` around navigation,
  plus CSS `::view-transition-old(root)/::view-transition-new(root)` duration rules in
  globals.css keyed to --duration tokens, and `@media (prefers-reduced-motion: reduce) { ::view-transition-* { animation: none } }`.
  If the stack's Chromium supports same-document `@view-transition { navigation: auto }`,
  the pure-CSS variant is preferred (zero JS) — the implementing slice must verify the
  bundled build, not assume it.
- Constraint fit: no new dependency, no new DOM contract (a wrapper client component around the
  existing SessionProvider/main tree must preserve the nav-after-main DOM order, layout.tsx:22-25,
  TC-23.1) and must not set `view-transition-name` via inline style (CSP/eslint; Condition 6).
  A5's degrade-to-instant is the right fallback; UC-3-EC2 makes it testable.
- The fade must not animate data arrival: it fires only on route navigation, never on the 2s poll
  re-render (FR-41/NFR-17 preserved — UC-3 step 2 states this correctly).

## 5. Evidence tooling — reusable as-is (Condition 7)

frontend/tests/tools/capture_evidence.mjs is fully parameterized (--console-url/--mock-url/--out/
--baselines; set name derived from the out dir; manifest written beside it; seed and loop-pause run
through `docker compose -p $COMPOSE_PROJECT_NAME`, so it drives any stack). A before/after set under
docs/design/mistral-redesign/ needs ZERO product-code or tool change. "Before" from 726ed3f is valid
provided the stack is brought up from a 726ed3f worktree (D-4) and tests/fixtures/ui_seed.py +
docker-compose*.yml remain zero-diff on this branch — true by scope (backend/config untouched), and
the ui-modernization precedent (tool header note) confirms the pattern. Two bookkeeping flaws: the
mistral manifest/release entry will still be tagged tc:"TC-12.1", and
frontend/tests/unit/evidence_manifest.test.ts:12 hard-codes docs/design/ui-modernization, so the new
manifest gets no mechanical completeness check.

## 6. Accessibility on paper — carry-forward matrix is adequate; two named risk pairs (Condition 8)

UC-10 step 2's 6-hue × 3-pair enumeration is the right register. The risky pairs the QA matrix must
flag before tokens.css is frozen: (a) waiting=amber as TEXT or border on the warm base and on
white — amber rarely clears 4.5:1 at 15-16px; (b) proposed=violet on its tint wash — the ui's loudest
semantic claim. Mitigation to record in design.md: hues carry rails/fills/chips (3:1 non-text is
achievable); text always uses the `-on` ink partner. Also: hairline borders `oklch(0 0 0 / 0.08)` are
decorative (exempt from 3:1) and must not become a control's only boundary — pills keep the ink
border, which satisfies that.

## 7. §3 surviving clauses — no textual contradiction found; three silent-loss risks (Condition 9)

PRD §4 explicitly keeps the state-color law and rail (FR-91) and UC-2-A2/EC3 explicitly carry the
.table-scroll 640px floor and nowrap guards. The rewrite of globals.css (239 lines) endangers rules
that no use case names: the sticky header's opaque background (globals.css:145-146 — must be opaque
white on paper, not transparent), the tabIndex keyboard-scroll wrappers (ApprovalCard.tsx:135/158,
VerificationReportView.tsx:31, StepTimeline.tsx:12), and the aria-current underline (globals.css:71).
Each is preserved by an AC-41-style grep/behavior check, not by memory.

## Conditions (mandatory for slice planning)

1. **[BLOCKER] Resolve the mock-app style-location contradiction.** Delete "per-template
   inline-rendered style blocks" from FR-92/§4.3/§4.9/UC-0.4/UC-7-EC1 and confine the mock restyle
   to base.html's `<style>` (matching what actually passes TC-10.8 + TC-10.10 unchanged), OR amend
   TC-10.8's base.html-only assertion — but the latter violates FR-93/NFR-30 "keep passing
   unchanged". First option is the only self-consistent one. `docs/PRD.md` is a fixed-default
   sensitive path; this edit routes through the full-tier doc pipeline.
2. **[BLOCKER] TC-10.7 re-anchor must change the discriminant, not just the threshold.**
   modernization_mock_identity.spec.ts:262 asserts `console body background must be dark` (lum<0.5)
   — paper fails it unmodified. It is FR-94-eligible (presentation fact), but the identity-separation
   INTENT (FR-81) survives only if the re-anchor replaces "light vs dark" with a different
   separation measure (distinct base tone/chrome/structure), and only if the use-case register text
   (§0.5) stops implying TC-10.7 is untouched. Explicitly: TC-10.1/10.2/10.3/10.8/10.10 are the
   zero-edit governance set; TC-10.7 is the sole sanctioned re-anchor among TC-10.x.
3. Add an automated byte-identity check for the mock templates outside `<style>` (style-stripped
   comparison against the 726ed3f blobs) as a NEW frontend/tests/unit file, or elevate AC-41's
   git-diff review to a scripted gate step — do not edit tests/mock_app files to achieve it.
4. Add `frontend/src/lib/format.ts` (STATUS_TONE/APPROVAL_TONE tone keys) to PRD §4.9's file set;
   the six-role mapping is unreachable through class/CSS edits alone.
5. The plan must contain the token keep/rename/add table (design.md Registry ↔ tokens.css ↔ every
   var() call-site) and land each rename atomically with the design.md amendment (FR-96/97, TC-12.5
   bidirectional parity). Recommended: keep physical names, retune values, add an alias layer for
   the six roles; rename `--accent`'s value to ink, keep its name.
6. FR-89 mechanism locked to: client wrapper calling document.startViewTransition +
   `::view-transition-*` CSS in globals.css (or CSS-only `@view-transition` if the test stack's
   Chromium supports same-document VTs — verify first); NO next.config.ts experimental flag
   (4.8 config-forbidden); view-transition-name via classes only — inline style is CSP- and
   eslint-blocked (C12). Reduced-motion + unsupported-API captures required by AC-45/UC-3-EC2.
7. Evidence: bring up the 726ed3f "before" stack from a separate worktree (D-4); add a parallel
   completeness check for docs/design/mistral-redesign/manifest.json inside frontend/tests (the
   existing evidence_manifest.test.ts stays pointed at ui-modernization); accept/note that the new
   manifest carries the TC-12.1 tag until the QA team defines the mistral TC ids.
8. UC-10's contrast record must be produced BEFORE tokens.css hues are frozen; amber-on-paper and
   violet-on-tint as text are the named risk pairs — if they miss AA, text uses the `-on` partner
   and the hue stays non-text-only (3:1).
9. Globals.css rewrite must carry forward, each with a named check: `.table-scroll` 640px
   min-inline-size (globals.css:137), `td code.mono`/check-row nowrap (:142-143), sticky header
   opaque background (:144-146), tabIndex scroll-region wrappers in ApprovalCard/
   VerificationReportView/StepTimeline, aria-current underline (:71), nav-after-main DOM order
   (layout.tsx:22-25, TC-23.1), `.skeleton` + reduced-motion off (:157, :237).

## Security pre-review flags (per .claude/rules/security.md declared globs + fixed defaults)

- `frontend/src/app/approvals/**` is a declared sensitive path → the approvals-routes re-skin slice
  gets security pre-review (hash-echo buttons, decision UI — presentation edits near the approval
  gate; TC-20.x must stay green).
- The view-transition slice → security pre-review (CSP/C12 temptation surface described in Condition 6).
- The mock-app `base.html` slice: NOT sensitive by any declared glob (the list names
  mock_app/.../testing/**, mock_app/.../verify/**, mock_app/alembic/** — no blanket mock_app/**) and
  no fixed-default segment matches; but it sits on the TB2 snapshot boundary — its protection is
  mechanical (TC-10.2/10.3), so pre-review is optional; the guard suite is the control.
- Condition 1's PRD edit touches `docs/PRD.md` (fixed-default sensitive).
- Untouched-and-must-stay-zero-diff: frontend/src/middleware.ts, frontend/src/lib/session.ts,
  frontend/src/lib/csrf.ts (declared sensitive), all backend/**, config/profiles.yaml,
  docker-compose*.yml, .env.example, tests/fixtures/compose-test.env.

## Verdict restated

PASS-WITH-CONDITIONS — architecture is sound; Conditions 1 and 2 are doc contradictions that must be
fixed before planner decomposition; 3-9 bind the slices.

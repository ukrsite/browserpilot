# Design Rules

## Identity Supersession (mistral-redesign, 2026-11-20)

The feature `mistral-redesign` re-grounds the product identity in the Mistral editorial pattern and
**supersedes** the following earlier clauses of this file (the user decisions of 2026-11-19 are
authoritative; this record exists so Gate 7 parity checks read the amendment as the declaration,
not as drift):

- **Ground:** the graphite "strict functional monochrome / dark-neutral console plane" is superseded
  by the MISTRAL PAPER GROUND — warm off-white `--bg` oklch(0.982 0.005 85) with white raised
  surfaces, near-black ink `--on-surface` with opacity-muted steps, 1px hairline borders `--border`,
  flat surfaces; elevation tokens are retained but reserved for overlays only.
- **Typography:** the "12–18px dense console / 13px body / 16px page titles / 13px uppercase
  letter-spaced section labels" scale is superseded by full editorial density — page titles 32px
  (`--text-title`, tracking `--tracking-title`), section headings 24px (`--text-heading`), body
  16px (`--text-body`), mono data 12px; sentence case everywhere, uppercase letter-spaced labels
  retired.
- **State-color law: SURVIVES (the one principle).** The six hues are the only chromatic color:
  proposed=violet, waiting=amber, approved=azure (info), verified=teal (ok), failed=coral (err),
  neutral=slate; each family has an `-on` ink and a `-tint` wash, re-tuned for contrast AA on paper
  (frozen evidence: `docs/design/mistral-redesign/contrast.json`, 61/61 pairs, tool-arbitrated).
  Mistral's brand vermilion is NOT imported — the hot hue belongs to failed/coral. The 3px status
  rail stays the signature element.
- **Component vocabulary:** pill buttons (999px radius, 1px ink border, invert on hover; primary =
  ink-filled pill), hairline bento panels instead of soft-shadow cards, login gets an editorial
  hero moment. System sans/mono stacks are unchanged (Söhne unlicensed).
- **Motion:** one view-transition route fade (respects `prefers-reduced-motion`), hover-only
  transitions; the "nothing animates data arrival" law is unchanged.

## Design System Source of Truth

- Token file: `frontend/src/styles/tokens.css` (imported first by `frontend/src/app/globals.css`).
- Naming convention: semantic pairs — `--surface` / `--on-surface`, `--surface-raised` /
  `--on-surface-muted`, `--accent` / `--on-accent`, state colors `--state-ok` / `--state-warn` /
  `--state-err` / `--state-info` (each with an `-on` foreground partner and a `-tint` background wash).
- Rule: new UI extends these tokens and the utility classes in `globals.css`; introducing a
  parallel token system, raw hex colors outside `tokens.css`, or inline `style` attributes is a
  defect (inline styles are also structurally impossible here: the CSP has no `style-src`
  exception, and `frontend/eslint.config.mjs` enforces the JSX `style` ban mechanically).
- Completeness: the full token set is enumerated in the Token Registry below; the pair is kept in
  parity by `frontend/tests/unit/token_parity.test.ts` (a gate failure, never a review note).

## Component Library

- In-repo only: `frontend/src/components/` (StatusBadge, StepTimeline, ApprovalCard,
  ValueCell, HashDisplay, SecretChip, FlagChip, Nav, PollStatus, VerificationReportView,
  Fr48Code, Announcer, SessionProvider). No external registry.
- Rule: new UI composes these before adding a component; a new component is justified only by a
  genuine gap.

## Typography

- Body/UI: system sans stack (`-apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif`).
- Data/code: system mono stack (`ui-monospace, "SF Mono", Menlo, Consolas, monospace`) — all
  hashes, ids, timestamps, record values and `<pre>` snapshots use it with `font-variant-numeric: tabular-nums`.
- Declared once in `tokens.css` as `--font-sans` / `--font-mono`.
- Scale (editorial, mistral-redesign): 12px mono data, 16px body (`--text-body`), 24px section
  headings (`--text-heading`), 32px page titles (`--text-title`) with `--tracking-title` negative
  tracking. Sentence case everywhere — uppercase letter-spaced section labels are retired
  (see Identity Supersession; this clause supersedes the dense-console scale above it in history).

## Motion Tokens

- `--duration-fast: 120ms` (hover/focus feedback), `--duration-base: 200ms` (state transitions,
  expander reveal), `--duration-slow: 320ms` (banner entrance).
- `--ease-out: cubic-bezier(0.2, 0.8, 0.2, 1)`, `--ease-in-out: cubic-bezier(0.4, 0, 0.2, 1)`.
- Rule: all animation uses these tokens; nothing animates data arrival (polling updates apply
  instantly — the operator reads facts, not theater). `prefers-reduced-motion` disables transitions.

## Token Registry (complete — extended in ui-modernization S2, again in mistral-redesign S1)

Every token defined in `frontend/src/styles/tokens.css`, named here for mechanical parity
(`frontend/tests/unit/token_parity.test.ts`): surfaces and text `--bg`, `--surface`,
`--surface-raised`, `--surface-sunken`, `--on-surface`, `--on-surface-muted`, `--on-surface-faint`,
`--border`, `--accent`, `--on-accent`; state families (color, `-on` partner, `-tint` wash)
`--state-ok`, `--state-ok-on`, `--state-ok-tint`, `--state-warn`, `--state-warn-on`,
`--state-warn-tint`, `--state-err`, `--state-err-on`, `--state-err-tint`, `--state-info`,
`--state-info-on`, `--state-info-tint`, `--state-neutral`, `--state-neutral-on`,
`--state-neutral-tint`; the sixth family `--state-violet`, `--state-violet-on`,
`--state-violet-tint` with its role aliases `--state-proposed`, `--state-proposed-on`,
`--state-proposed-tint` (declared as `var()` references to the violet values, never parallel
literals); editorial type scale `--text-title`, `--text-heading`, `--text-body`,
`--tracking-title`; fonts `--font-sans`, `--font-mono`; motion `--duration-fast`,
`--duration-base`, `--duration-slow`, `--ease-out`, `--ease-in-out`; status rail (signature)
`--rail`; spacing scale `--space-1`, `--space-2`, `--space-3`, `--space-4`, `--space-5`,
`--space-6`, `--space-7`, `--space-8`; line heights `--lh-tight`, `--lh-snug`, `--lh-base`,
`--lh-loose`; section rhythm `--section-gap-sm`, `--section-gap-md`, `--section-gap-lg`;
elevation (overlay-only under the paper identity) `--elev-1`, `--elev-2`.

## Spacing, Type Rhythm and Elevation (ui-modernization S2)

- Spacing follows the 4px rhythm scale `--space-1` (4px) through `--space-8` (48px); new UI uses
  scale steps rather than ad-hoc pixel literals.
- Type sizes follow the declared editorial scale (12–32px, mistral-redesign); line heights come
  from `--lh-tight`, `--lh-snug`, `--lh-base`, `--lh-loose`.
- Section-to-section gaps use `--section-gap-sm`, `--section-gap-md`, `--section-gap-lg`; the
  editorial ground reads generous — page chrome prefers larger scale steps.
- Elevation is two-step (`--elev-1`, `--elev-2`) and ink-neutral: neutral shadows only, no new
  colors. Under the paper identity surfaces are FLAT — cards take a hairline border, not a shadow;
  only overlays (menus, dialogs, popovers) may use elevation tokens.

## List Surfaces (ui-modernization S1, extended by later slices)

- Shared utilities in `globals.css`: `.table-scroll` (sticky header row on `--surface-raised`; the
  container itself carries the 640px `min-inline-size` floor and scrolls horizontally, so narrow
  viewports scroll the region — never squeeze columns into shredded wraps; identifier cells — `td code.mono` and the
  verification Record column — are `white-space: nowrap`, so their min-content pushes the table
  past the floor instead of starving a short column mid-word), `.skeleton` (loading placeholder, `aria-busy`, pulse
  is a loading affordance — motion tokens only, off under `prefers-reduced-motion`; `.skeleton-list`
  sizes it to a table region so the swap-in shifts nothing), `.empty-state`, `.error-state` (the
  status rail in the error color, so a failed load never masquerades as empty).

## Aesthetic Direction

- Subject: a back-office control room for a browser automation agent — operators submit tasks,
  hold the approval gate, and auditors trace exactly what was proposed and what the database says.
- Audience: one operator at a desk, all day; and an auditor reviewing history under scrutiny.
- The page's job: on every surface, make the difference between *proposed*, *approved* and
  *verified-by-database* unmistakable at a glance.
- Signature element: the **status rail** — every task row, card and timeline node carries a 3px
  left rail in its state color, so the whole console reads as one machine-status panel; the approval
  card renders its `payload_hash` as a mono fingerprint strip that ties the displayed fields to
  the database decision.
- Deliberate aesthetic risk (as amended by mistral-redesign, superseding the earlier graphite
  monochrome): a warm PAPER ground with near-colorless ink — the console is black-on-cream editorial
  typography, with color reserved exclusively for the six state hues and diff highlights. No
  decorative color anywhere, and the hot hue belongs to failure alone; a mismatch or failure is
  instantly loud precisely because nothing else is colored.

## Ban-List (optional, project-authored)

- Raw hex/rgb colors outside `tokens.css` — token authority.
- Inline `style` attributes — CSP forbids them; classes only.
- Emoji or icons that are not inline SVG with `aria-hidden` + adjacent text — screen readers and
  the auditor export must stay text-truthful.

## Preview

- Launch: `make up-test` (requires `COMPOSE_PROJECT_NAME`; the frontend is part of the test stack since S9).
- URL: `http://127.0.0.1:<docker-assigned-port>` — resolve with
  `docker compose -p $COMPOSE_PROJECT_NAME port frontend 3000`.
- Routes worth capturing: `/login`, `/tasks`, `/tasks/new`, `/tasks/<id>`,
  `/tasks/<id>/verification`, `/approvals`, `/approvals/<id>`, `/audit`.
- Accounts: `olivia` (operator) / `rita` (auditor), passwords per `tests/fixtures/compose-test.env`.

## AI Interface Patterns (optional)

- Human-in-the-loop approval cards: `frontend/src/components/ApprovalCard.tsx` — every hashed
  field, param diff highlights, `[secret:<ref>]` chips via `SecretChip`, countdown, hash echo on
  the decision buttons.
- Polling/streaming state: `frontend/src/lib/usePolling.ts` + `PollStatus` ("Reconnecting…" after
  two consecutive failed polls; terminal states stop polling).
- Tool-call chips: step timeline action chips (type + validation verdict) in `StepTimeline.tsx`.
- Diff presentation: `param_checks` expected-vs-observed rows with `.diff-mismatch` highlight.
- Thinking/reasoning traces and confidence displays: not used — the product shows deterministic
  evidence only.

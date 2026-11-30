# Instincts

## Meta

Feature counter: 5

## Prevention Rules

### worktree-guard-rejects-chained-shell
- Confidence: 0.65
- Category: general
- Pattern: *
- Rule: WHEN a slice verification chain runs in a worktree THEN invoke each step as a separate command prefixed with COMPOSE_PROJECT_NAME (the isolation guard refuses trap-form/complex constructs) and `make down` explicitly last
- Trigger: Repeated Deviation Rule
- Occurrences: 3 (features: browserpilot-mvp, ui-modernization)
- Last confirmed at: 2
- Retires at: 12
- Note: same rule was also applied by the orchestrator post-Wave-2 (combined verify used per-step env-prefixed commands); elevated at ui-modernization Finalization (counter 1→2)

## Instincts Log

### credential-form-get-serialization
- Confidence: 0.7
- Category: security
- Pattern: frontend/src/app/**/page.tsx
- Rule: WHEN a client-rendered form carries credential inputs THEN declare method="post" on the <form> — an un-hydrated native submit falls back to GET and serializes values into the URL (browser history, proxy logs); test helpers wait on waitUntil:"load" so hydration completes before clicking
- Trigger: Gate Auto-Fix (observed live in suite run 2; fixed 1c20b14)
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 2
- Retires at: 12

### copy-rename-test-assertion-drift
- Confidence: 0.6
- Category: general
- Pattern: frontend/tests/**
- Rule: WHEN product copy or user-visible strings are renamed THEN grep the superseded string across all test trees, not just src — delta-review greps that only swept source files missed a live assertion and the suite caught it
- Trigger: Gate Auto-Fix (TC-20.10, fixed 8c19cdd)
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 2
- Retires at: 12

### fresh-stack-login-needs-seeded-users
- Confidence: 0.6
- Category: general
- Pattern: frontend/tests/e2e/**
- Rule: WHEN UI e2e specs log in through the browser on a fresh compose stack THEN run the ui_seed ensure-users path first (e.g. cancel-live) — a bare make up-test seeds no users and browser login 401s on every spec
- Trigger: Gate Auto-Fix (bp-mr3 first attempt 4F/1P)
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 2
- Retires at: 12

### subagent-findings-verify-before-acting
- Confidence: 0.6
- Category: general
- Pattern: *
- Rule: NEVER act on a review agent's finding without reading the cited file:line in the real tree — a delta auditor in this run reported 1 HIGH + 1 MEDIUM + 3 LOWs against code that does not exist here (fabricated CSV export, Redis limiter); completion claims are not evidence
- Trigger: Gate Retry Exhausted avoided via orchestrator verification
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 2
- Retires at: 12

### product-edits-in-test-slices-recheck-interaction-specs
- Confidence: 0.3
- Category: general
- Pattern: frontend/src/**/*.tsx
- Rule: WHEN a test-only slice surfaces a product gap and the fix adds or moves a focusable element THEN re-grep every committed spec that counts Tab/Shift-Tab steps or asserts DOM order before accepting the edit, and never accept a latent product tweak on the premise "no test asserts it" — S9 proved two interaction-counting specs assert exactly that (the wave-3 tabIndex sweep slept on that false premise for two waves)
- Trigger: Repeated Deviation Rule (ui-modernization rule2 reached 3: S2-era config add + S9 tasks retry + S9 VerificationReportView tabIndex)
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 2
- Retires at: 12

### docker-concurrent-stacks-exhaust-address-pools
- Confidence: 0.3
- Category: general
- Pattern: docker-compose*.yml
- Rule: WHEN a slice verification needs a base-code stack alongside the branch stack THEN bring them up strictly one at a time — two full compose projects concurrently exhaust the Docker Desktop address pool and the second project's later networks fail to create ("all predefined address pools fully subnetted"); remove orphan networks from failed attempts before retrying
- Trigger: Repeated Deviation Rule (ui-modernization rule3 reached 2: S5-era config resolution fix + S8 parallel base+branch bring-up failure)
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 1
- Retires at: 11
- Note: recaptured again in this run's Gate 5 — force-recreated containers shift published host ports (mock-app moved and capture died with ERR_CONNECTION_REFUSED); always re-resolve with docker compose port after any build or recreate, and verify a recreate actually swapped the image id before trusting a rebuild

### frontend-tests-compile-slips-before-stack
- Confidence: 0.3
- Category: general
- Pattern: frontend/tests/**/*.{ts,tsx}
- Rule: WHEN authoring frontend TS or JSX tests THEN typecheck and lint before the first stack launch, and in e2e wait on async-mounted DOM nodes before reading them. Compile-green does not mean the node exists (8a red: caption evaluated before the table mounted past the skeleton)
- Trigger: Repeated Deviation Rule (ui-modernization rule1 reached 5: S2 filePath typing, S6 spec syntax/narrowing/JSX-comment, S8a missing-mount-wait. Recaptured same feature, no increment)
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 2
- Retires at: 12

### parallel-layer-label-drift
- Confidence: 0.3
- Category: general
- Pattern: tests/fixtures/scripts/
- Rule: WHEN parallel layers share UI labels or env var names THEN pin the exact strings in the plan before fan-out
- Trigger: Repeated Deviation Rule
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 0
- Retires at: 10

### compose-exec-argv-credential-exposure
- Confidence: 0.3
- Category: security
- Pattern: tests/tooling/**
- Rule: WHEN a test helper passes a secret into a containerized process THEN pipe it via stdin with the --password-stdin convention, never compose-exec argv — exec argv is readable host-side via docker inspect and ps (Gate 3 LOW, fixed 302cbc9)
- Trigger: Gate Auto-Fix
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 1
- Retires at: 11

### bare-commit-folds-user-staged-entries
- Confidence: 0.3
- Category: general
- Pattern: *
- Rule: WHEN committing pipeline changes in a worktree whose index carries the user's pre-staged entries THEN always commit with an explicit pathspec (git commit -- PATHS), never a bare commit — a bare commit silently folds those entries into the pipeline history (observed 2026-11-13, reverted via reset --soft)
- Trigger: Gate Auto-Fix
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 2
- Retires at: 12

### release-report-needs-explicit-input-flags
- Confidence: 0.3
- Category: general
- Pattern: scripts/release_gate_report.py
- Rule: WHEN running the T3 release report in a fresh worktree THEN pass every junit and playwright input explicitly via --junit and --playwright-json flags — default globs point at report files a branch checkout does not carry, and gates then read as no-result FAILs that look like regressions
- Trigger: Gate Auto-Fix
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 1
- Retires at: 11

### same-class-fixes-apply-repo-wide
- Confidence: 0.3
- Category: general
- Pattern: frontend/src/**
- Rule: WHEN a fix addresses a structural class of defect THEN sweep every instance of that class in the repo in the same change — a half-applied pattern fix reappeared as the next gate round's finding
- Trigger: Gate Auto-Fix (ui-modernization Gate 8 r1 MAJOR + r2 f1, same class)
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 2
- Retires at: 12

### seeded-capture-keeps-loops-paused
- Confidence: 0.3
- Category: general
- Pattern: frontend/tests/tools/capture_evidence.mjs
- Rule: WHEN scripted evidence capture relies on seeded state THEN keep background automation loops paused for the whole walk — a seed helper that resumes loops in its finally-block reopens a cancel race that only looks deterministic
- Trigger: Gate Auto-Fix (ui-modernization Gate 8 r3 WARNING, fixed 51bf281)
- Occurrences: 1 (features: ui-modernization)
- Last confirmed at: 2
- Retires at: 12

### table-floor-belongs-on-the-table
- Confidence: 0.3
- Category: general
- Pattern: frontend/src/app/globals.css
- Rule: WHEN adding a min-inline-size floor for narrow viewports THEN put it on the table element, not the scroll wrapper or panel, and check every nested table (key/value, diff) at 375 — a floor on the panel spilled out of main and the next round's nested table inherited it
- Trigger: Gate Auto-Fix (mistral-redesign Gate 8 MAJOR, three delta rounds)
- Occurrences: 1 (features: mistral-redesign)
- Last confirmed at: 3
- Retires at: 13
### ruff-e741-ambiguous-loop-variable-names
- Confidence: 0.3
- Category: general
- Pattern: **/*.py
- Rule: WHEN writing Python loops or comprehensions THEN never use the ambiguous single-letter names l, O or I — ruff E741 flags them and make lint (the T0 gate) fails on the first commit that carries one
- Trigger: Gate Auto-Fix (ci-reports-barriers Gate 2: 4× E741 in a new tooling test, fixed 83fc3b2)
- Occurrences: 1 (features: ci-reports-barriers-fix)
- Last confirmed at: 1
- Retires at: 11

### verification-commands-assume-gnu-flags
- Confidence: 0.3
- Category: general
- Pattern: scripts/*
- Rule: WHEN writing shell verification commands for macOS THEN avoid GNU-only flags such as uniq -w and test every grep or git flag variant once before relying on its exit code
- Trigger: Repeated Deviation Rule (ci-first-green: rule 1 fired 6 times across slices)
- Occurrences: 1 (features: ci-first-green)
- Last confirmed at: 4
- Retires at: 14

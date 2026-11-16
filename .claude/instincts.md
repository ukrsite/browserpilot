# Instincts

## Meta

Feature counter: 2

## Prevention Rules

## Instincts Log

### credential-form-get-serialization
- Confidence: 0.7
- Category: security
- Pattern: frontend/src/app/**/page.tsx
- Rule: WHEN a client-rendered form carries credential inputs THEN declare method="post" on the <form> — an un-hydrated native submit falls back to GET and serializes values into the URL (browser history, proxy logs); test helpers wait on waitUntil:"load" so hydration completes before clicking
- Trigger: Gate Auto-Fix (observed live in suite run 2; fixed 1c20b14)
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 1
- Retires at: 11

### copy-rename-test-assertion-drift
- Confidence: 0.6
- Category: general
- Pattern: frontend/tests/**
- Rule: WHEN product copy or user-visible strings are renamed THEN grep the superseded string across all test trees, not just src — delta-review greps that only swept source files missed a live assertion and the suite caught it
- Trigger: Gate Auto-Fix (TC-20.10, fixed 8c19cdd)
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 1
- Retires at: 11

### fresh-stack-login-needs-seeded-users
- Confidence: 0.6
- Category: general
- Pattern: frontend/tests/e2e/**
- Rule: WHEN UI e2e specs log in through the browser on a fresh compose stack THEN run the ui_seed ensure-users path first (e.g. cancel-live) — a bare make up-test seeds no users and browser login 401s on every spec
- Trigger: Gate Auto-Fix (bp-mr3 first attempt 4F/1P)
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 1
- Retires at: 11

### subagent-findings-verify-before-acting
- Confidence: 0.6
- Category: general
- Pattern: *
- Rule: NEVER act on a review agent's finding without reading the cited file:line in the real tree — a delta auditor in this run reported 1 HIGH + 1 MEDIUM + 3 LOWs against code that does not exist here (fabricated CSV export, Redis limiter); completion claims are not evidence
- Trigger: Gate Retry Exhausted avoided via orchestrator verification
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 1
- Retires at: 11

### worktree-guard-rejects-chained-shell
- Confidence: 0.6
- Category: general
- Pattern: *
- Rule: WHEN a slice verification chain runs in a worktree THEN invoke each step as a separate command prefixed with COMPOSE_PROJECT_NAME (the isolation guard refuses trap-form/complex constructs) and `make down` explicitly last
- Trigger: Repeated Deviation Rule
- Occurrences: 2 (features: browserpilot-mvp)
- Last confirmed at: 0
- Retires at: 10
- Note: same rule was also applied by the orchestrator post-Wave-2 (combined verify used per-step env-prefixed commands)

### parallel-layer-label-drift
- Confidence: 0.3
- Category: general
- Pattern: tests/fixtures/scripts/
- Rule: WHEN parallel layers share UI labels or env var names THEN pin the exact strings in the plan before fan-out
- Trigger: Repeated Deviation Rule
- Occurrences: 1 (features: browserpilot-mvp)
- Last confirmed at: 0
- Retires at: 10

### ruff-e741-ambiguous-loop-variable-names
- Confidence: 0.3
- Category: general
- Pattern: **/*.py
- Rule: WHEN writing Python loops or comprehensions THEN never use the ambiguous single-letter names l, O or I — ruff E741 flags them and make lint (the T0 gate) fails on the first commit that carries one
- Trigger: Gate Auto-Fix (ci-reports-barriers Gate 2: 4× E741 in a new tooling test, fixed 83fc3b2)
- Occurrences: 1 (features: ci-reports-barriers-fix)
- Last confirmed at: 1
- Retires at: 11

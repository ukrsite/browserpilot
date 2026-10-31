# Instincts

## Meta

Feature counter: 0

## Prevention Rules

## Instincts Log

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

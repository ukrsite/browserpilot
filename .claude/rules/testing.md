# Testing Rules

## Test Locations

- `tests/unit/` — domain, contracts, redaction, sanitizer rules (pure, no I/O).
- `tests/integration/` — DB/API/queue/audit wiring with real services (per S7: `core/`, `resilience/`, `scan/` sub-dirs).
- `tests/e2e/` — full compose stack vs mock app with the scripted provider.
- `tests/db/` — role/grant/guard/CHECK/definer-function matrices against real PostgreSQL 16, acting as each role.
- `tests/safety/` — one module per SI-n / ST-n; canary-secret scans; import-boundary checks.
- `tests/nfr/` — non-functional; `tests/nfr/release/` holds T3-only tests excluded from pre-release runs.
- `tests/worker/`, `tests/api/`, `tests/verifier/`, `tests/providers/`, `tests/mock_app/`, `tests/tooling/` — per-component suites.
- `tests/fixtures/plugins/*.py` — pytest plugins auto-loaded by `tests/conftest.py` (BASE fixture, `ROLE:*` fixtures, `tc_marker`), so parallel slices never edit a shared conftest; `tests/fixtures/scripts/`, `tests/fixtures/compose-test.env`.
- QA case docs: `docs/qa/browserpilot-mvp_test_cases.md`; per-slice ownership: `docs/plans/browserpilot-mvp_tc_assignment.md`.

## Markers And Tiers

- Ten markers: `unit db con int e2e ui sec flt allows_decoy tc`, registered by the `tc_marker` plugin's `pytest_configure` — NOT by `pyproject.toml`; slices never edit pyproject for markers.
- Markers classify test tiers only; coverage runs select tests by path, never by `-m`. `make test-fast` uses `-m "unit or con or db"` as a regression selector and its `reports/junit-fast.xml` is never a coverage input.
- Tiers (QA §1.3): **T0** pre-commit — ruff, mypy, lint-imports, unit tests (<3 min). **T1** PR — plus DB, CON, INT core, SEC fast set (<20 min). **T2** merge/nightly — full INT/E2E/UI, fault injection, performance, extended fuzz. **T3** release candidate — `make release-run`; release-tier TCs count only via a `--release-report` JSON.

## TC Convention

- Every automated test declares the QA case(s) it implements: `@pytest.mark.tc("TC-6.17")`. TC ids come from `docs/qa/browserpilot-mvp_test_cases.md`; each TC has exactly one owning slice in `docs/plans/browserpilot-mvp_tc_assignment.md` (split UI parts use the tag `TC-x.y#ui`).
- A slice's coverage check: run its tests by path with `--junitxml=reports/junit-sN.xml`, then
  `uv run python scripts/check_tc_coverage.py <SLICE-ID> --junit reports/junit-sN.xml [--playwright-json <file>] [--defer-release-run]`
  — it fails unless every owned TC was collected and passed. Report paths are passed explicitly; globs are not searched.

## Stack Isolation (plan decision D-4)

- Every Verify starts `export COMPOSE_PROJECT_NAME=bp-sN-$(date +%s); trap 'make down' EXIT`.
- Host ports are Docker-assigned (the test override publishes `127.0.0.1::<container-port>`); resolve with `docker compose -p $COMPOSE_PROJECT_NAME port <service> <port>`. `make up-test` / `down` / `tracer` refuse to run without a project name.
- Parallel-wave slices run in separate git worktrees with separate compose projects; no shared stack.

## Commands

```bash
make lint            # ruff + mypy + lint-imports (TC-C checks)
make test-fast       # earlier suites: -m "unit or con or db" over tests; INT_DIRS="dirs" adds int/e2e
make tracer          # e2e walking skeleton through the test stack
make test-<marker>   # pytest -m <marker>
uv run pytest tests/<path> -x --junitxml=reports/junit-sN.xml   # coverage inputs select by path
```

## Requirements

- No real LLM in CI: scripted fake provider only, egress network removed (`docker-compose.test.yml`).
- Determinism: same script + seed gives same steps and audit sequence; poll with bounded timeouts or shift the DB clock — never sleep on wall-clock for correctness.
- Assert on DB rows, audit events, captured traffic and mock-app counts — never on log lines.
- Every new endpoint and domain behaviour needs tests covering happy path, error, edge and auth-boundary cases; the QA case (or a documented gap) precedes the test implementation.

# BrowserPilot MVP — Waiver log (QA gate G8)

Evidence file for gate **G8** (QA §11): every waived test case is listed below with the gap reference
from QA §12.2, a named owner, and a revisit date. `scripts/release_gate_report.py --tier T3` parses this
table and fails the gate if any row lacks an owner or a revisit date, or if a waived TC is FAILED in the
provided reports. A waived case may not also be silently red.

## Status of the §12.2 gaps at the S9 point

- **G-1 — unblocked, not waived.** The TAP proxy fixture (`tests/fixtures/plugins/tap.py`, added in S7b)
  now injects worker-RPC delay/drop/reset, so TC-6.21, TC-12.12, TC-14.9, TC-15.9 and TC-N.9 run for real.
  No waiver entries are needed for the `BLOCKED-INFRA` flag: the infrastructure exists.
- **G-2, G-3, G-4, G-23, G-24, G-25 — closed by fixtures** (mock fault flags, the DB-clock shift plugin,
  the `mock_owner` freshness harness, WFX, the wire server, and the second-operator/disabled-user/
  role-switch fixtures). Their affected TCs execute in the suites; no waivers.
- **G-6, G-7, G-8, G-9, G-10, G-11, G-12, G-13, G-14, G-15, G-16, G-21, G-22, G-27 — RESOLVED in PRD v0.6**
  per QA §12.2. No waivers.
- Remaining open items are waived below.

## Waiver table

| TC | Gap | Owner | Revisit |
|----|-----|-------|---------|
| TC-16.3 | G-5 (query/field/error reflection asserted only at worker level via WFX; mock-app end-to-end reflection fault `reflect_secret` does not exist) | qa-lead | 2026-12-15 |
| TC-16.8 | G-5 (same partial coverage as TC-16.3) | qa-lead | 2026-12-15 |
| TC-16.17 | G-5 (same partial coverage as TC-16.3) | qa-lead | 2026-12-15 |
| TC-P.5 | G-17 (Anthropic explicit-refusal wire signal is an implementation-time decision; the scripted fake maps a fixed refusal marker) | qa-lead | 2027-01-31 |
| TC-P.20 | G-18 (OpenAI temperature-rejection detection and fallback value unspecified; the wire server asserts the current adapter behavior) | qa-lead | 2027-01-31 |
| TC-P.27 | G-19 (gateway backoff jitter bounds unspecified; asserted with a permissive window) | qa-lead | 2027-01-31 |
| TC-N.4 | G-20 (QA-proposed working budget, not yet ratified in the PRD — recorded via `soft_budget`, never gates) | qa-lead | 2026-12-15 |
| TC-N.5 | G-20 (QA-proposed working budget, not yet ratified in the PRD — recorded via `soft_budget`, never gates) | qa-lead | 2026-12-15 |
| TC-N.6 | G-20 (QA-proposed working budget, not yet ratified in the PRD — recorded via `soft_budget`, never gates) | qa-lead | 2026-12-15 |
| TC-N.13 | G-20 (QA-proposed working budget, not yet ratified in the PRD — recorded via `soft_budget`, never gates) | qa-lead | 2026-12-15 |

## Rules of use

1. A waiver is granted only for a documented §12.2 gap, never for a failing test.
2. Revisiting a waiver: run its TCs, record the outcome here or remove the row when the gap closes;
   an expired revisit date fails G8 at the next release candidate review.
3. Waiving does not remove the TC from coverage counting — the case still needs an implemented,
   passing test (`check_tc_coverage.py` is unaffected by this file).

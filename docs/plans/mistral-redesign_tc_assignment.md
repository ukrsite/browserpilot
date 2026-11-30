# Mistral Redesign: TC-to-slice assignment

Companion to `docs/plans/mistral-redesign_implementation_plan.md`. Of the 88 test cases authored in `docs/qa/mistral-redesign_test_cases.md`, 85 are owned (TC-7.3, TC-11.4 and TC-11.6 are retired, see `## Retired TCs`), each by exactly one slice (S1–S9), and each is owned by the earliest slice after all of its fixtures and behaviours exist. Exactly-once ownership is enforced mechanically by `scripts/check_tc_coverage.py` (duplicate ownership exits 3; per-slice coverage against consumed reports); `tests/tooling/test_tc_assignment_completeness.py` covers ui-modernization only.

**Machine-readable format** (parsed by `scripts/check_tc_coverage.py <slice-id> --assignment docs/plans/mistral-redesign_tc_assignment.md`, which reads only the `## Assignment` table below and the `## Report sources` table): each Assignment row is `| family | slice | TC tokens |`. A token is `TC-<fam>.<n>` or a range `TC-<fam>.<a>..<b>` (inclusive, same family; zero padding is kept from the start token's width — range ends carry no family prefix). Slice ids are `S1`..`S9`, compared case-insensitively. Cross-references to browserpilot-mvp or ui-modernization cases (`TC-N.x (mvp)`, `TC-N.x (ui-m)`) appear only in prose and in non-assignment tables — they are never read as ownership.

D-8 phantom-pass rule: the consumed reports listed below contain ONLY the carrier files named in the plan's per-slice Verify commands. Legacy ui-m/mvp suites carry colliding bare tags (`[TC-2.1]` in `modernization_tracer.spec.ts`, `[TC-10.7]` in `modernization_mock_identity.spec.ts`, `[TC-5.x]` in `a11y_diff_axe.spec.ts`, `[TC-10.4]` in `diff_guards`, a file since retired by ci-first-green) and run as unconsumed legs of the same stack, never as coverage input for a mistral slice.

## Assignment

| Family | Slice | TC tokens |
|---|---|---|
| 1 | S4 | TC-1.1..9 |
| 2 | S1 | TC-2.1..7, TC-2.9, TC-2.10 |
| 2 | S4 | TC-2.8, TC-2.11 |
| 3 | S2 | TC-3.1, TC-3.2, TC-3.7..9 |
| 3 | S7 | TC-3.3..6 |
| 4 | S3 | TC-4.1..11 |
| 5 | S5 | TC-5.1..9 |
| 6 | S2 | TC-6.1..4 |
| 7 | S1 | TC-7.5 |
| 7 | S6 | TC-7.1, TC-7.2, TC-7.4, TC-7.6..9 |
| 8 | S7 | TC-8.1..5 |
| 9 | S2 | TC-9.1..5 |
| 10 | S1 | TC-10.1..3, TC-10.5..7 |
| 10 | S7 | TC-10.4 |
| 11 | S8 | TC-11.9 |
| 11 | S9 | TC-11.1..3, TC-11.5, TC-11.7, TC-11.8 |

## Report sources

Consumed per slice; the checker reads `--junit` / `--playwright-json` reports resolved against these paths, and the `release-run` row defers its tokens to `reports/release-run.json` (TC-11.1 is release-tier — QA §0.5; it counts only via a `--release-report`).

| Source | Slice | TC tokens | Artifact |
|---|---|---|---|
| vitest | S1 | TC-2.5, TC-2.6, TC-10.2, TC-10.3, TC-10.5 | reports/junit-s1-vitest.xml |
| playwright | S1 | TC-2.1..4, TC-2.7, TC-2.9, TC-2.10, TC-7.5, TC-10.1, TC-10.6, TC-10.7 | reports/pw-s1.json |
| playwright | S2 | TC-3.1, TC-3.2, TC-3.7..9, TC-6.1..4, TC-9.1..5 | reports/pw-s2.json |
| playwright | S3 | TC-4.1..11 | reports/pw-s3.json |
| playwright | S4 | TC-1.1..9, TC-2.8, TC-2.11 | reports/pw-s4.json |
| playwright | S5 | TC-5.1..9 | reports/pw-s5.json |
| vitest | S6 | TC-7.2, TC-7.7 | reports/junit-s6-vitest.xml |
| playwright | S6 | TC-7.1, TC-7.4, TC-7.6, TC-7.8, TC-7.9 | reports/pw-s6.json |
| vitest | S7 | TC-10.4 | reports/junit-s7-vitest.xml |
| playwright | S7 | TC-3.3..6, TC-8.1..5 | reports/pw-s7.json |
| vitest | S8 | TC-11.9 | reports/junit-s8-vitest.xml |
| vitest | S9 | TC-11.2 | reports/junit-s9-vitest.xml |
| playwright | S9 | TC-11.3, TC-11.5, TC-11.7, TC-11.8 | reports/pw-s9.json |
| release-run | S9 | TC-11.1 | reports/release-run.json |

Carrier files per the plan's Verify commands: S1 consumes only `frontend/tests/unit/contrast_matrix.test.ts`, `frontend/tests/unit/color_purity.test.ts`, `frontend/tests/unit/token_parity.test.ts` and `frontend/tests/e2e/mistral_identity.spec.ts` (plus the full-suite pass as an untagged regression leg); every other mistral spec is owned by its own slice.

## Retired TCs

The checker ignores this section: it reads only `## Assignment` and `## Report sources`. These TCs are no longer owned by any slice.

| TC | former slice | reason | retiring commit | feature |
|---|---|---|---|---|
| TC-7.3 | S6 | feature-scoped base-diff audit; residual gap PRD §5 R6 | `3d10cac` | ci-first-green |
| TC-11.4 | S8 | carrier `scope_guard.test.ts` retired | `914a31e` | mistral-redesign (recorded by ci-first-green) |
| TC-11.6 | S8 | carrier `scope_guard.test.ts` retired | `914a31e` | mistral-redesign (recorded by ci-first-green) |
| TC-10.4 (frozen-file leg only; TC stays owned by S7) | S7 | S7-only freeze of 4 files; FR-89 guard survives | `7fbf27c` | ci-first-green |

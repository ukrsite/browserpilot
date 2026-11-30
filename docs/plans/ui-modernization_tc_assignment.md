# UI Modernization: TC-to-slice assignment

Companion to `docs/plans/ui-modernization_implementation_plan.md`. 91 authored, 89 owned: of the test cases in `docs/qa/ui-modernization_test_cases.md`, every owned one is owned by exactly one slice (S1–S9 plus the wave-4 amendment S8a), and each is owned by the earliest slice after all of its fixtures and behaviours exist. Mechanical exactly-once enforcement: `tests/tooling/test_tc_assignment_completeness.py`.

**Machine-readable format** (parsed by `scripts/check_tc_coverage.py <slice-id> --assignment docs/plans/ui-modernization_tc_assignment.md`, which reads only the `## Assignment` table below and the `## Report sources` table): each Assignment row is `| family | slice | TC tokens |`. A token is `TC-<fam>.<n>` or a range `TC-<fam>.<a>..<b>` (inclusive, same family; zero padding is kept from the start token's width — range ends carry no family prefix). Slice ids are `S1`..`S9` plus the amendment `S8a`, compared case-insensitively. Cross-references to browserpilot-mvp cases (`TC-N.x (mvp)`) appear only in prose and in non-assignment tables — they are never read as ownership.

## Assignment

| Family | Slice | TC tokens |
|---|---|---|
| 1 | S6 | TC-1.7, TC-1.8 |
| 1 | S7 | TC-1.4 |
| 1 | S8a | TC-1.12 |
| 1 | S9 | TC-1.1..3, TC-1.5, TC-1.9..11 |
| 2 | S1 | TC-2.1..3, TC-2.7 |
| 2 | S9 | TC-2.4..6, TC-2.8 |
| 3 | S5 | TC-3.1..8 |
| 4 | S4 | TC-4.1..12 |
| 5 | S9 | TC-5.1..5 |
| 6 | S6 | TC-6.1..8 |
| 7 | S5 | TC-7.1..6 |
| 8 | S6 | TC-8.1..3 |
| 9 | S6 | TC-9.1..6 |
| 10 | S3 | TC-10.1, TC-10.2, TC-10.8, TC-10.10 |
| 10 | S9 | TC-10.3, TC-10.5..7, TC-10.9, TC-10.11 |
| 11 | S5 | TC-11.3 |
| 11 | S9 | TC-11.1, TC-11.2, TC-11.4, TC-11.5 |
| 12 | S2 | TC-12.5..7 |
| 12 | S8 | TC-12.1, TC-12.2 |
| 12 | S9 | TC-12.3, TC-12.4 |

## Report sources

Which report file each slice's evidence is judged from. Playwright legs are JSON (`PLAYWRIGHT_JSON_OUTPUT_NAME=../reports/pw-sN.json npm --prefix frontend run test:ui -- <specs> --reporter=json`); vitest legs are JUnit (`npm --prefix frontend run test -- --reporter=junit --outputFile=../reports/junit-sN-vitest.xml`); pytest legs are JUnit (`uv run pytest tests/<path> -x --junitxml=reports/junit-sN.xml`). TC-12.1 (T3) is resolved only by a release run, never by a slice-time junit.

| Source | Slice | TC tokens | Report |
|---|---|---|---|
| playwright | S1 | TC-2.1..3, TC-2.7 | reports/pw-s1.json |
| vitest | S2 | TC-12.5..7 | reports/junit-s2-vitest.xml |
| pytest | S3 | TC-10.1, TC-10.2, TC-10.8, TC-10.10 | reports/junit-s3.xml |
| playwright | S4 | TC-4.1..12 | reports/pw-s4.json |
| playwright | S5 | TC-3.1..8, TC-7.1..6, TC-11.3 | reports/pw-s5.json |
| playwright | S6 | TC-1.7, TC-1.8, TC-6.1..8, TC-8.1..3, TC-9.1..6 | reports/pw-s6.json |
| playwright | S7 | TC-1.4 | reports/pw-s7.json |
| playwright | S8a | TC-1.12 | reports/pw-s8a.json |
| vitest | S8 | TC-12.2 | reports/junit-s8-vitest.xml |
| release-run | S8 | TC-12.1 | reports/release-run.json |
| playwright | S9 | TC-1.1..3, TC-1.5, TC-1.9..11, TC-2.4..6, TC-2.8, TC-5.1..5, TC-10.3, TC-10.5..7, TC-10.9, TC-10.11, TC-11.1, TC-11.2, TC-11.4, TC-11.5, TC-12.3, TC-12.4 | reports/pw-s9.json |

## Retired TCs

The checker ignores this section: it reads only `## Assignment` and `## Report sources`. These TCs are no longer owned by any slice.

| TC | former slice | reason | retiring commit | feature |
|---|---|---|---|---|
| TC-1.6 | S2 | phantom pass of `diff_guards.test.ts`, feature-scoped branch audit | `1c6811d` | ci-first-green |
| TC-10.4 | S2 | phantom pass of `diff_guards.test.ts`, feature-scoped branch audit | `1c6811d` | ci-first-green |

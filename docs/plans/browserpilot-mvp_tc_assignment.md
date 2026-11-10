# BrowserPilot MVP: TC-to-slice assignment

Companion to `docs/plans/browserpilot-mvp_implementation_plan.md`. Every one of the 585 test cases in `docs/qa/browserpilot-mvp_test_cases.md` is owned by exactly one slice. A TC is owned by the earliest slice after all of its fixtures and behaviours exist, and an umbrella TC (a row that lists `Members ...`) is owned by the slice owning its latest member (TC reassignment rule, plan "Plan decisions" D-3).

**Machine-readable format** (parsed by `scripts/check_tc_coverage.py <slice-id>`, which reads only the `## Assignment` table below and the `## Report sources` table): each Assignment row is `| family | slice | TC tokens |`. A token is `TC-<fam>.<n>` or a range `TC-<fam>.<a>..<b>` (inclusive, same family; zero padding is kept for families A, I and S). Slice ids are `S1`, `S2`, `S3`, `S4`, `S5`, `S6`, `S7a`, `S7b`, `S7c`, `S8`, `S9` and are compared case-insensitively. S1 owns no TCs (it builds and self-tests the tool); its tracer only smoke-exercises TC-2.1, 2.3, 3.1, 6.1, 6.3, 7.3, 10.1, 17.1 and 24.1, whose ownership sits in later slices (see plan Slice 1).

## Assignment

| Family | Slice | TC tokens |
|---|---|---|
| 1 | S6 | TC-1.2, TC-1.4, TC-1.5, TC-1.7..9, TC-1.10 |
| 1 | S7a | TC-1.6 |
| 1 | S8 | TC-1.1, TC-1.3 |
| 2 | S2 | TC-2.23 |
| 2 | S6 | TC-2.4, TC-2.7, TC-2.8, TC-2.11, TC-2.15, TC-2.16, TC-2.18 |
| 2 | S7a | TC-2.1, TC-2.3, TC-2.5, TC-2.6, TC-2.9, TC-2.10, TC-2.14, TC-2.20, TC-2.24 |
| 2 | S7b | TC-2.12, TC-2.13, TC-2.17, TC-2.21, TC-2.22 |
| 2 | S8 | TC-2.2, TC-2.19 |
| 3 | S7a | TC-3.1..4, TC-3.6, TC-3.8, TC-3.9, TC-3.10, TC-3.12 |
| 3 | S7b | TC-3.5, TC-3.7, TC-3.11 |
| 4 | S7a | TC-4.1, TC-4.2, TC-4.5..7 |
| 4 | S7b | TC-4.3, TC-4.4 |
| 5 | S3 | TC-5.2, TC-5.8 |
| 5 | S7a | TC-5.1, TC-5.3..7 |
| 5 | S7b | TC-5.9 |
| 6 | S2 | TC-6.17, TC-6.18 |
| 6 | S5 | TC-6.11 |
| 6 | S6 | TC-6.13, TC-6.14, TC-6.22 |
| 6 | S7a | TC-6.1, TC-6.3..5, TC-6.7, TC-6.12, TC-6.15, TC-6.16, TC-6.19, TC-6.25 |
| 6 | S7b | TC-6.6, TC-6.8..10, TC-6.20, TC-6.21, TC-6.23, TC-6.24, TC-6.26..29 |
| 6 | S8 | TC-6.2 |
| 7 | S2 | TC-7.12, TC-7.13, TC-7.15 |
| 7 | S3 | TC-7.17, TC-7.23 |
| 7 | S6 | TC-7.7, TC-7.9, TC-7.14, TC-7.18, TC-7.19, TC-7.22 |
| 7 | S7a | TC-7.1..6, TC-7.8, TC-7.10, TC-7.11, TC-7.20, TC-7.21 |
| 7 | S7b | TC-7.16 |
| 8 | S3 | TC-8.4, TC-8.5, TC-8.7, TC-8.8, TC-8.10, TC-8.13, TC-8.16, TC-8.18, TC-8.19 |
| 8 | S7a | TC-8.1, TC-8.2, TC-8.3, TC-8.6, TC-8.11, TC-8.14, TC-8.15, TC-8.17, TC-8.20 |
| 8 | S7b | TC-8.9, TC-8.12 |
| 9 | S5 | TC-9.9, TC-9.11 |
| 9 | S7a | TC-9.1..8, TC-9.10 |
| 10 | S5 | TC-10.13 |
| 10 | S7a | TC-10.1, TC-10.2 |
| 10 | S7b | TC-10.3..12 |
| 11 | S3 | TC-11.8, TC-11.9, TC-11.14 |
| 11 | S7a | TC-11.1..6, TC-11.10, TC-11.11, TC-11.16, TC-11.17, TC-11.18 |
| 11 | S7b | TC-11.7, TC-11.12, TC-11.15 |
| 11 | S7c | TC-11.13 |
| 12 | S7a | TC-12.17 |
| 12 | S7b | TC-12.1..16, TC-12.19, TC-12.20 |
| 12 | S8 | TC-12.18 |
| 13 | S2 | TC-13.6..9, TC-13.13, TC-13.14 |
| 13 | S6 | TC-13.12 |
| 13 | S7b | TC-13.1..5, TC-13.10, TC-13.11 |
| 14 | S6 | TC-14.6..8 |
| 14 | S7b | TC-14.1, TC-14.3..5, TC-14.9..12 |
| 14 | S8 | TC-14.2 |
| 15 | S2 | TC-15.11 |
| 15 | S7a | TC-15.1..5 |
| 15 | S7b | TC-15.8..10 |
| 15 | S7c | TC-15.7 |
| 15 | S8 | TC-15.6 |
| 16 | S3 | TC-16.11 |
| 16 | S5 | TC-16.6, TC-16.9, TC-16.12, TC-16.13, TC-16.16 |
| 16 | S6 | TC-16.15 |
| 16 | S7a | TC-16.2..4, TC-16.7, TC-16.8 |
| 16 | S7c | TC-16.1, TC-16.5, TC-16.14, TC-16.17 |
| 16 | S9 | TC-16.10 |
| 17 | S2 | TC-17.15 |
| 17 | S7a | TC-17.1, TC-17.6..9 |
| 17 | S7b | TC-17.2..5, TC-17.10..14 |
| 18 | S7a | TC-18.9, TC-18.11 |
| 18 | S7b | TC-18.1..8, TC-18.10 |
| 19 | S6 | TC-19.3, TC-19.4 |
| 19 | S7a | TC-19.2 |
| 19 | S8 | TC-19.1, TC-19.5..11 |
| 20 | S8 | TC-20.1..14 |
| 21 | S6 | TC-21.4..7, TC-21.9 |
| 21 | S7a | TC-21.2, TC-21.3, TC-21.8, TC-21.10 |
| 21 | S8 | TC-21.1 |
| 22 | S6 | TC-22.4, TC-22.5 |
| 22 | S8 | TC-22.1..3, TC-22.6..8 |
| 23 | S2 | TC-23.3, TC-23.7 |
| 23 | S6 | TC-23.4..6 |
| 23 | S8 | TC-23.1, TC-23.2 |
| 24 | S4 | TC-24.2, TC-24.4, TC-24.5, TC-24.8 |
| 24 | S7a | TC-24.1, TC-24.3, TC-24.6, TC-24.7 |
| 24 | S7b | TC-24.9 |
| 25 | S2 | TC-25.1..4, TC-25.6..12, TC-25.14, TC-25.16..19 |
| 25 | S4 | TC-25.13 |
| 25 | S7a | TC-25.5, TC-25.15 |
| 26 | S2 | TC-26.7 |
| 26 | S6 | TC-26.2 |
| 26 | S7a | TC-26.1 |
| 26 | S7b | TC-26.3..6 |
| 26 | S8 | TC-26.8 |
| A | S2 | TC-A.26 |
| A | S7a | TC-A.01..4, TC-A.06, TC-A.07, TC-A.09, TC-A.15..18, TC-A.24, TC-A.29 |
| A | S7b | TC-A.08, TC-A.10, TC-A.12, TC-A.14, TC-A.19..23, TC-A.25, TC-A.28, TC-A.30 |
| A | S7c | TC-A.05, TC-A.27 |
| A | S9 | TC-A.11, TC-A.13 |
| C | S3 | TC-C.1..9, TC-C.11, TC-C.13 |
| C | S8 | TC-C.12 |
| C | S9 | TC-C.10 |
| D | S2 | TC-D.1..6, TC-D.8, TC-D.10..15, TC-D.17..24, TC-D.28, TC-D.29 |
| D | S4 | TC-D.25, TC-D.26 |
| D | S7a | TC-D.9, TC-D.27 |
| D | S7b | TC-D.16 |
| D | S9 | TC-D.7 |
| F | S3 | TC-F.1, TC-F.2 |
| F | S7b | TC-F.3..6 |
| I | S2 | TC-I.17, TC-I.24 |
| I | S3 | TC-I.03 |
| I | S4 | TC-I.11 |
| I | S6 | TC-I.08 |
| I | S7a | TC-I.04, TC-I.06, TC-I.07, TC-I.13, TC-I.14, TC-I.16, TC-I.18, TC-I.19, TC-I.22, TC-I.23 |
| I | S7b | TC-I.05, TC-I.09, TC-I.10, TC-I.12, TC-I.20, TC-I.21 |
| I | S7c | TC-I.01, TC-I.02, TC-I.15 |
| L | S3 | TC-L.8, TC-L.12, TC-L.14 |
| L | S5 | TC-L.3, TC-L.9, TC-L.11, TC-L.13 |
| L | S6 | TC-L.10 |
| L | S7a | TC-L.6 |
| L | S7c | TC-L.1, TC-L.2, TC-L.4, TC-L.7 |
| L | S9 | TC-L.5 |
| M | S2 | TC-M.1..6 |
| M | S7b | TC-M.7 |
| N | S5 | TC-N.5 |
| N | S7b | TC-N.9..11, TC-N.13, TC-N.14, TC-N.16, TC-N.17, TC-N.21 |
| N | S7c | TC-N.8, TC-N.19 |
| N | S8 | TC-N.20 |
| N | S9 | TC-N.1..4, TC-N.6, TC-N.7, TC-N.12, TC-N.15, TC-N.18, TC-N.22, TC-N.23 |
| P | S3 | TC-P.1..18, TC-P.21..23, TC-P.25..28, TC-P.30 |
| P | S7a | TC-P.19, TC-P.20 |
| P | S6 | TC-P.24 |
| P | S7b | TC-P.29 |
| S | S2 | TC-S.22, TC-S.47 |
| S | S3 | TC-S.03, TC-S.14 |
| S | S4 | TC-S.39 |
| S | S5 | TC-S.04, TC-S.35 |
| S | S6 | TC-S.20, TC-S.29..32 |
| S | S7a | TC-S.02, TC-S.05, TC-S.10, TC-S.17, TC-S.21, TC-S.24, TC-S.25, TC-S.43, TC-S.45 |
| S | S7b | TC-S.13, TC-S.15, TC-S.16, TC-S.18, TC-S.23, TC-S.26, TC-S.38, TC-S.40..42, TC-S.44, TC-S.46 |
| S | S7c | TC-S.01, TC-S.07..9, TC-S.12, TC-S.27 |
| S | S8 | TC-S.19, TC-S.28, TC-S.33 |
| S | S9 | TC-S.06, TC-S.11, TC-S.34, TC-S.36, TC-S.37 |

## Counts per family (assigned vs QA file)

| Family | QA count | Assigned | Match |
|---|---|---|---|
| 1 | 10 | 10 | yes |
| 2 | 24 | 24 | yes |
| 3 | 12 | 12 | yes |
| 4 | 7 | 7 | yes |
| 5 | 9 | 9 | yes |
| 6 | 29 | 29 | yes |
| 7 | 23 | 23 | yes |
| 8 | 20 | 20 | yes |
| 9 | 11 | 11 | yes |
| 10 | 13 | 13 | yes |
| 11 | 18 | 18 | yes |
| 12 | 20 | 20 | yes |
| 13 | 14 | 14 | yes |
| 14 | 12 | 12 | yes |
| 15 | 11 | 11 | yes |
| 16 | 17 | 17 | yes |
| 17 | 15 | 15 | yes |
| 18 | 11 | 11 | yes |
| 19 | 11 | 11 | yes |
| 20 | 14 | 14 | yes |
| 21 | 10 | 10 | yes |
| 22 | 8 | 8 | yes |
| 23 | 7 | 7 | yes |
| 24 | 9 | 9 | yes |
| 25 | 19 | 19 | yes |
| 26 | 8 | 8 | yes |
| A | 30 | 30 | yes |
| C | 13 | 13 | yes |
| D | 29 | 29 | yes |
| F | 6 | 6 | yes |
| I | 24 | 24 | yes |
| L | 14 | 14 | yes |
| M | 7 | 7 | yes |
| N | 23 | 23 | yes |
| P | 30 | 30 | yes |
| S | 47 | 47 | yes |
| total | 585 | 585 | yes |

## Counts per slice

| Slice | TCs owned |
|---|---|
| S1 | 0 |
| S2 | 67 |
| S3 | 62 |
| S4 | 9 |
| S5 | 16 |
| S6 | 49 |
| S7a | 149 |
| S7b | 143 |
| S7c | 23 |
| S8 | 45 |
| S9 | 22 |

## Split TCs

A TC whose expected result has a UI half that cannot run in the owner slice declares required split parts here (D-11). The TC keeps exactly one owner in the Assignment table (the API or non-UI half); the part is NOT a second owner and is not counted in any ownership count. `scripts/check_tc_coverage.py <slice-id>` reads this table: the owner slice's run requires the base tag `TC-x.y`; the part slice's run additionally requires the part tag (for example `TC-1.6#ui`, written in a Playwright title as `[TC-1.6#ui]`) to be collected and passed. A part tag is matched as a whole token and never satisfies the base tag, and the base tag never satisfies the part. These rows deliberately do not follow the Assignment row format and are never read as ownership.

| TC | Owner slice | Part tag | Part slice | Part |
|---|---|---|---|---|
| TC-1.6 | S7a | TC-1.6#ui | S8 | UI redirects to login after the session expires or is revoked, on reload |
| TC-6.25 | S7a | TC-6.25#ui | S8 | the approval view shows `[secret:mock_app_password]`, never the secret |
| TC-7.6 | S7a | TC-7.6#ui | S8 | the UI shows the safety-violation banner |
| TC-21.7 | S6 | TC-21.7#ui | S8 | the audit view shows the empty state for a filter matching nothing |
| TC-22.4 | S6 | TC-22.4#ui | S8 | the verification page shows "verification pending" or "no report" |
| TC-A.21 | S7b | TC-A.21#ui | S9 | the UI flags "partially completed" and the `AUDIT_WRITE_FAILED` executed action |

## Report sources

Where `scripts/check_tc_coverage.py` looks for the result of a TC. Default for every TC: a pytest JUnit report (`tc` property), a JS JUnit report or a Playwright JSON report (title tag `[TC-x.y]`) passed on the command line. The rows below are exceptions. These rows deliberately do not follow the Assignment row format, and the tool never reads them as ownership.

| Source | Slice | TC tokens | Report |
|---|---|---|---|
| release-run | S9 | TC-N.1..3, TC-N.7, TC-N.12, TC-N.15, TC-N.22, TC-L.5 | `reports/release-run.json` (written by `make release-run`; format in plan Slice 1 tool contract; the tool's `--defer-release-run` flag reports these as DEFERRED for a slice's inner Verify) |
| soft-budget | S5 | TC-N.5 | pytest property `budget_breach` (pass-with-warning counts as passed) |
| soft-budget | S7b | TC-N.13 | pytest property `budget_breach` (pass-with-warning counts as passed) |
| soft-budget | S9 | TC-N.4, TC-N.6 | pytest property `budget_breach` (pass-with-warning counts as passed) |

## Reassignments from the first plan draft

| TC | From | To | Reason |
|---|---|---|---|
| TC-1.6, 6.12, 6.15, 6.16, 7.5, 7.8, 7.10, 7.11, 7.20, 7.21, 19.2, 21.2, 21.3, 21.8, 21.10, 26.1 | S6 | S7a | Need SP:NEW, SP:custom or SP:malicious scripts, which S7a creates |
| TC-3.10, 7.3, I.07, I.13, I.22, S.21, S.43 | S5 / S6 | S7a | Same reason (SP:custom, SP:CUST, SP:NEW); their safety test files move with them |
| TC-24.3, 24.6 | S6 | S7a | `/ready` needs the `orchestrator_status` upsert delivered by S7a |
| TC-24.1, 24.7 | S4 | S7a | Need SP:NEW and the orchestrator status row |
| TC-24.9 | S4 | S7b | Forced reset of a running task fails the run cleanly (orchestrator fail-safe) |
| TC-16.5, 16.17 | S5 | S7b | Need a full run and the approval path |
| TC-9.11 | S3 | S5 | Needs the WFX fixture server and the worker sanitizer |
| TC-11.10 | S3 | S7a | Needs the WIRE compose wiring and the gateway in the whole stack |
| TC-S.16, TC-A.27 | S5 and S7 (duplicate) | S7b | Single owner; worker members are asserted inside the S7b suites |
| TC-S.36 | S5 and S9 (duplicate) | S9 | Single owner |

Superseded by later revisions: TC-16.5, TC-16.17 and TC-A.27 (listed above as S7b) moved again in revision 3 and are now owned by S7c. Superseded by revision 4: none of the other rows changed owner again.

## Reassignments in plan revision 3 (plan-critic loop 2)

Moves relative to the previous revision of this file. Each row is one group of TCs; umbrella moves follow D-3.

| TC | From | To | Reason |
|---|---|---|---|
| TC-16.12 | S3 | S5 | TC-16.12 exercises the worker `mask.py` short-secret rule, hardened in S5 |
| TC-16.2..4, TC-16.7, TC-16.8, TC-I.06, TC-I.14, TC-I.19, TC-S.10 | S5 | S7a | Needs `redaction.applied` (orchestrator wiring, S7a) with orchestrator, API and verifier all present; umbrellas follow their latest member (TC-I.06, I.14, I.19, S.10) |
| TC-6.29, TC-10.11 | S5 | S7b | Expected result is the task-level failure code (HUMAN_INTERVENTION_REQUIRED for TC-10.11, APPROVAL_PAYLOAD_MISMATCH for TC-6.29), mapped by the S7b intervention and mismatch handling |
| TC-I.18, TC-L.6, TC-S.17, TC-S.24 | S6 | S7a | TC-L.6 needs a full canary run; umbrellas follow their latest member (TC-I.18, S.17, S.24) |
| TC-2.19, TC-S.33 | S6 | S8 | TC-2.19 asserts that the UI escapes text; TC-S.33 is an umbrella whose member is TC-2.19 |
| TC-4.3, TC-17.2, TC-A.14, TC-I.12 | S7a | S7b | Expected result needs step/failure limits or per-task metrics, built in S7b (TC-4.3, 17.2) or has a member owned by S7b (TC-A.14 with TC-17.5, TC-I.12 with TC-17.3) |
| TC-S.01 | S7a | S7c | Needs the full 40-payload injection corpus (TC-L.7), built and owned by S7c |
| TC-11.13, TC-15.7, TC-16.1, TC-16.5, TC-16.14, TC-16.17, TC-A.05, TC-A.27, TC-I.01, TC-I.02, TC-I.15, TC-L.1, TC-L.2, TC-L.4, TC-L.7, TC-N.8, TC-N.19, TC-S.07..9, TC-S.12, TC-S.27 | S7b | S7c | Scan or safety suite with no resilience dependency: depends on S7a only, so it runs in parallel with S7b and S8 |
| TC-A.11 | S7b | S9 | Umbrella TC-A.11: its members sit in S5 (TC-12.17), S7b (restart cases) and S8 (TC-12.18); S7b and S8 are parallel, so it moves to the first later wave |

Superseded by revision 4: none of the TCs in this table changed owner again.

## Reassignments in plan revision 4 (plan-critic loop 3)

Moves relative to revision 3. These rows supersede any earlier owner for the same TC (no TC below appears in the two earlier tables).

| TC | From | To | Reason |
|---|---|---|---|
| TC-25.13 | S2 | S4 | Needs the `ROLE:mock_rw` fixture, which is S4's alone (S2's `db_roles.py` defines BrowserPilot roles only); sits next to TC-24.4 |
| TC-25.15 | S2 | S7a | Startup `current_user` self-check of the orchestrator process, which exists in S7a (api and verifier halves are S6) |
| TC-6.19 | S6 | S7a | Same startup self-check across all three processes |
| TC-I.04 | S4 | S7a | Suite-wide SI-4 assertion; S4 builds the autouse hook, S7a owns and runs the TC (S9 keeps suite-wide sign-off) |
| TC-18.10 | S7a | S7b | A one-over value is handled as TC-18.3, which S7b owns |
| TC-D.9 | S2 | S7a | Asserts `config_sha256` unchanged after every agent scenario |
| TC-D.16 | S2 | S7b | NOTIFY consumers (orchestrator, with NOTIFY dropped) exist only from S7a/S7b |
| TC-D.27 | S2 | S7a | The `mockapp` TEMPORARY-revoke half needs S4's final mock roles (a same-wave dependency); S2 asserts the BP half, S4 the mock half |

Ownership unchanged but the test split or fixture changed (TC-25.5 moved again in revision 5, below): TC-D.18 and TC-D.21 stay S2 using direct owner-SQL time shifts through `SQLX` instead of the CLK fixture (a deviation from the QA fixture label).

## Reassignments in plan revision 5 (plan-critic loop 4, D-11)

Moves relative to revision 4. These rows supersede any earlier owner for the same TC.

| TC | From | To | Reason |
|---|---|---|---|
| TC-1.10 | S2 | S6 | Expected result needs the logout route, which is S6's (S1 ships login only) |
| TC-3.8 | S3 | S7a | Its integration half runs through the worker `find_records` and the orchestrator; the unit half stays asserted in S3, untagged |
| TC-8.1 | S3 | S7a | Expects a recorded step with proposal and result audited and a policy class: needs the orchestrator agent loop |
| TC-P.19, TC-P.20 | S3 | S7a | TC-P.19 expects rejection at startup and `/ready` (orchestrator status row); TC-P.20 expects the stored `model_calls.temperature` from a whole-stack call; adapter and registry unit parts stay asserted in S3, untagged |
| TC-11.17, TC-11.18 | S3 | S7a | Expect stored `model_calls` rows (usage NULL, attempts, temperature, model and prompt version), written by the orchestrator |
| TC-8.20 | S5 | S7a | Expects the step `failed` and that nothing from the other origin reaches the model: needs the orchestrator and a captured model request; the worker-level guard is asserted in S5, untagged |
| TC-12.17 | S5 | S7a | Includes a run showing no code path re-dispatches a committed step: needs the orchestrator; the worker-level route-absence check stays asserted in S5, untagged |
| TC-25.5 | S2 | S7a | Same fix as TC-D.27 in revision 4: one test asserts both halves (BP roles and mock `test_reset`), and the mock half needs S4's roles, which are same-wave with S2; S2 and S4 keep untagged half-assertions |
| TC-S.25 | S2 | S7a | Umbrella: its member TC-25.5 moved to S7a (D-3) |

TC-25.5 and TC-S.25 are single instances in one S7a test file (`tests/integration/core/test_temp_object_hijack.py`); they are not a split TC. The UI halves of TC-1.6, 6.25, 7.6, 21.7, 22.4 and A.21 are recorded in `## Split TCs`, not as moves.

## Documented gaps

- The `frontend/tests/e2e/load_failures.spec.ts` regression specs (named load-failure states on approvals, audit, tasks, new-task and verification screens; introduced as the merge-ready Gate 8/code-review fix batch, commits 7494a10/c0cbfdd/cddf6bc) carry no `[TC-x.y]` tag and have no QA case: they verify gate-review findings on post-plan UI behavior rather than a planned use-case scenario. Recorded here as the documented gap required by the project testing rule; a TC-20.x follow-on belongs to the next QA revision.

# Architect Consistency Review (Slice 1 Task 0)

Date: 2026-10-30
Verdict: FAIL (round 5 equivalent, Task 0). Eight blocking contradictions found across the PRD, use cases, design set, QA plan and implementation plan. All eight were fixed by minimal documentation edits in the same pass; no TC IDs were added or removed, and per-family and per-slice counts are unchanged. Re-verified with the scratchpad `verify3.py` (585 TCs assigned, no duplicates, no missing, family and slice counts match, all wave unions and slice verifications ok).

## Blocking contradictions

| # | Topic | Files and sections | Edit made |
|---|-------|--------------------|-----------|
| B1 | Audit write-path grants | QA §6 TC-D.6, TC-D.8; DB §8.1 Planned revisions item 2 | `bp_verify_definer` holds EXECUTE on internal `audit_write` only; `audit_append` only `bp_api` and `bp_orch`; migration 0002 list now includes `audit_type_policy` and `audit_write`. |
| B2 | Verifier claim query | ARCH §10 Trigger bullet; ARCH §16.3 first message | Claim is `status = 'VERIFYING'` with `FOR UPDATE SKIP LOCKED`, no report check (`verifier_complete` inserts the report and leaves `VERIFYING` atomically; `bp_verifier` has no grant on `verification_reports`). |
| B3 | `MOCK_APP_ERROR` (rank 11) semantics | ARCH §11.1 rank 11 and matrix row, §6.2 `find_records`; API §8.1; DB §3.2 `config`; UC §0.2, UC-3-E2/E4, UC-8-E10, UC-17-E8, UC-18-E4/E6; QA TC-8.12, TC-17.10, TC-18.6 | "All failures in the run" semantics plus immediate failure on profile-classified `app_unrecoverable`; `error_class` enum gains `app_unreachable`, `app_5xx`, `app_unrecoverable` with definitions; `find_records` may return `{error_class, error_message}`; `unrecoverable_errors` added to profile config; UC-18-E4 and TC-18.6 reworded. |
| B4 | Limits evaluation point | ARCH §4.3 `max_consecutive_failures`; ARCH §11.1 limits sentence | Ranks 9 to 12 evaluated together at the top of the loop before the model call; ranks 1 to 8 fail where detected; accepted `finish` ends the loop first, so `finish` as step 40 is never pre-empted. |
| B5 | Unreachable rank combinations | ARCH §11.1 example; QA TC-F.3, TC-F.4, TC-F.6 | Example changed to a failed audit write on the `finish` recording transaction; TC-F.3 lists only pairs that can coexist (1/2, 2/3, 3/4, 9/10, 10/11, 10/12, 11/12); pairs 4/5, 5/6, 6/7, 7/8, 8/9, 12/13 declared unreachable by construction and covered by TC-F.1/F.2; TC-F.4 rewritten to audit-failure-on-finish cases. TC-F.6 inherits. |
| B6 | Fixtures vs ENABLE ALWAYS guards | QA §2.4 BASE and CLK rows; PLAN Slice 1 Test harness bullet | BASE restore is an owner transaction that disables user triggers, truncates with `RESTART IDENTITY CASCADE`, re-enables each guard `ENABLE ALWAYS` (or per-test DB from a template); CLK shifts keep CHECKs valid and `verifying_started_at` shifts run with `tasks_guard_trg` disabled then re-enabled. Plan says "owner restore per QA §2.4 BASE". |
| B7 | S1 tracer vs DB DDL | PLAN Slice 1 Changes (migrations, Worker, Orchestrator bullets) | 0002 now lists `audit_write`, `audit_append` (S1 seeds tracer events, S2 completes), `audit_verify_chain`, `verifier_complete`; 0003 transcribes `tasks_guard` and `approval_decide` verbatim plus the full DB §4 GRANT/REVOKE block and the partial unique index; worker `authenticated` flag added; orchestrator sets `finish_outcome = 'completed'` on `RUNNING -> VERIFYING` and inserts the approval row before the status UPDATE. |
| B8 | G-11 check name | API §2.6 `check` enum and after §11.3 mapping; QA TC-7.3, G-11; UC-7-A2 | New check `no_out_of_scope_records`: fails the task `VERIFICATION_FAILED`, `safety_violation` stays `false`. G-11 marked RESOLVED (plan D-7). |

## Non-blocking items

| # | Item | Disposition |
|---|------|-------------|
| 1 | PRD FR-67 / UC-6 precondition wording | APPLIED: "kept alive by 60 s keep-alives while AWAITING_APPROVAL" in PRD FR-67 and the UC-6 precondition. |
| 2 | DB 3.9a explicit `audit_type_policy` seed table; remove `system.profiles_synced` from `bp_orch` rows | OPEN: needs a table derived from the whole payload-shape table; to be done with the S2 migration work. |
| 3 | `approval.invalid_attempt` / `not_awaiting`: audit inside `approval_decide` via `audit_write` | OPEN: decision taken (audit via `audit_write`), DB payload table and `approval_decide` body edit not yet made. |
| 4 | API §3 logout: audit `auth.logout` before the revoke in one transaction | OPEN. |
| 5 | Verifier API key name | APPLIED: ARCH C6 and TC-C.6 now say `VerifierSettings.api_key` (env `BP_VERIFIER_API_KEY`). |
| 6 | ARCH 9.1 / API 10.1 step (0) "task terminal or lease lost -> discarded"; extraction refusal outcome `extraction` | OPEN. |
| 7 | UC-3 step 2 uses `plan_state.find_customer.count` | APPLIED. |
| 8 | DB `tasks_params_scope` adds `params ? 'customer'` | APPLIED (inserted before the scope-conditional `job` clause). |
| 9 | ARCH 5.2a fresh snapshot after `find_records` | OPEN. |
| 10 | FR-52 / TC-13.10: unaudited fallback transaction still writes `task_records` / `created_records` | OPEN. |
| 11 | Verifier cannot distinguish "customer reused" from "should have created" (no `plan_state` grant) | ACCEPTED RESIDUAL, recorded here; no document edit. |
| 12 | TM T-20 and UC §0.1 mention `audit_write`; UC-2 step 6/E10 intake loop; UC-24-E4 / TC-24.8 nonexistent `app` network | PARTLY APPLIED: T-20, UC §0.1 and the network names (now `edge`, `worker_net`, `egress`) done. OPEN: UC-2 step 6/E10 wording (intake loop, not scheduler, runs extraction). |
| 13 | ARCH 13.1 test timing env vars; parameterize the 30 s in DB queue SQL | OPEN. |
| 14 | UC-10-A2 (FR-50 re-login performed by the worker once per task) and UC-8-A1 (a succeeded step resets the counter) | OPEN: decision recorded (worker re-login automatic once per task, ARCH 6.4; only a succeeded step resets, ARCH 4.3); UC wording not yet aligned. |

## Verification

- Key phrases grep-verified after editing (see the run report).
- `verify3.py`: assignment and wave checks pass. Two messages are pre-existing script artefacts, not regressions: the `total` row of the family-count table is flagged by its regex, and Slice 1 has no `TC block` because the tracer slice lists its TCs elsewhere.

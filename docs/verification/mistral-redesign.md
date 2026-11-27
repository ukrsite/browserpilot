---
feature: "mistral-redesign"
verdict: VERIFIED
passed: true
gaps:
  - level: 2
    finding: "WARNING: the word 'placeholder' appears in a production CSS comment describing the skeleton loading shape; descriptive only, not an unfinished marker."
    location: "frontend/src/app/globals.css:206"
    verifies_with: "Optionally reword the comment (for example 'loading shape'); no functional change needed."
human_verification_required: []
generated_at: "2026-11-27 15:08"
---

## Verification Report

Refresh at HEAD 75aa61a (branch feat/mistral-redesign, brief-supplied). It builds on the 2026-11-26 21:01 report taken at HEAD 1de559f.

### Level 1 — File Existence: PASS
- Re-checked by Glob. Present: frontend/src/app/ViewTransition.tsx, frontend/tests/tools/{contrast_matrix,capture_html}.mjs, unit carriers token_parity, contrast_matrix, mistral_manifest, scope_guard, vt_guard, e2e spec mistral_evidence.spec.ts, and the report files reports/{junit-s9-vitest.xml,pw-s9.json,full-suite.log,s9h-chain.log,pw-s9-stdout.log,release-run.json}.
- The other carriers confirmed in the previous report (color_purity, mock_freeze_guards, gate_commands, the remaining mistral_* e2e specs, docs/plans/mistral-redesign_tc_assignment.md, docs/design/mistral-redesign/{contrast.json,manifest.json}) were not re-globbed this run. The Gate 8 commits since then are CSS, class and test-guard changes only and delete nothing.
- frontend/tests/unit/reanchor_sweep.test.ts stays intentionally absent (consolidated into scope_guard.test.ts; plan annotated), so it is not flagged.

### Level 2 — No Stubs/Placeholders: PASS (1 WARNING)
- Grep over frontend/src found no BLOCKER markers (TBD, FIXME, XXX, stub, not implemented, NotImplemented) and no TODO or HACK.
- WARNING: frontend/src/app/globals.css:206 "Loading placeholder — token-only shapes..." is a descriptive comment on the skeleton shape. It was line 195 in the previous report and moved because the Gate 8 fixes added CSS above it. It is mirrored into gaps.
- frontend/src/components/ValueCell.tsx:17 and frontend/src/middleware.ts:4 also contain "placeholder". Both are domain/CSP wording in files this feature leaves unedited, so they are not counted.

### Level 3 — Wiring: PASS
- ViewTransition is imported (frontend/src/app/layout.tsx:5) and mounted around the shell (layout.tsx:21-29). Unchanged from the previous report.
- globals.css still carries the view-transition rules keyed to --duration-base and --ease-out (:64). The route-fade easing is now tokenized, which is the Gate 8 change.
- The six-tone vocabulary is intact (.rail-proposed :161, :170, :272).
- The Gate 8 fixes are wired through classes already in use: `.table-scroll table.grid { min-inline-size: 640px }` (:186), `td.prose { overflow-wrap: break-word }` (:190), `.fields-table { min-inline-size: 0 }` (:194), and nowrap on code.mono and check-row cells (:199-200). I did not re-trace which components apply each class. Gate 8 delta#3 PASS is the evidence for their rendering, per the brief and the scratchpad.
- Each test carrier is picked up by path by the vitest or Playwright runner.

### Level 4 — Data Flow: PASS
Exercised per (a). Slice 1 has discriminating evidence and the rest are covered by recorded waivers.
- S9 consumed chain was refreshed at 75aa61a, targeted, and the report files were re-read:
  - reports/junit-s9-vitest.xml: tests=6, failures=0, errors=0, skipped=0 (tests/unit/mistral_manifest.test.ts, timestamp 2026-11-27T15:06:50Z).
  - reports/pw-s9.json: expected 7, unexpected 0, skipped 0, started 2026-11-27T15:06:55Z. It was run with --grep-invert TC-11.5, so TC-11.5 is not collected. The 7 are TC-11.1, TC-11.3 a-d, TC-11.7 and TC-11.8, per the brief.
  - Coverage S9, from the brief: 4/5 passed, TC-11.1 deferred, TC-11.5 "missing (not collected)". It is covered by waiver W1.
- TC-11.5 backend pytest evidence, stated honestly. The only pytest failure evidence on disk is from the 2026-11-26 full run at 1de559f. reports/full-suite.log:110-111 shows test_twenty_tasks_run_strictly_fifo_and_serially failing with "two runs overlapped -- not serial". Its timestamps are 17:04:11.710156 against 17:04:11.710326, a 170 microsecond overlap, which is consistent with a timing flake. reports/s9h-chain.log:572-574 shows TC-11.1 DEFERRED, TC-11.5 FAIL, and "4/5 owned TCs passed, 1 deferred, 1 failure". reports/pw-s9-stdout.log was overwritten by the refresh and no longer holds that pytest output, so the earlier report's citation of it (:41-42) is superseded by full-suite.log.
- Caveat: the scratchpad also records a different TC-11.5 pytest outcome from a later chain (33 failed, 1706 errors, `FileNotFoundError: 'docker'` because Docker.app was missing). That is environmental and not the flake. I did not re-resolve it. W1 relies on the 1de559f full run, and W4 is the user's decision not to re-run the backend pytest.
- reports/release-run.json carries a TC-11.1 row with status passed (lines 54-59), a manual upsert. Its evidence string cites HEAD 1de559f. The refreshed pw-s9.json at 75aa61a also contains a passing [TC-11.1] case, so the evidence still holds.
- Full vitest at 75aa61a, from the brief: 128/129. The sole failure is scope_guard TC-11.4's untracked-file check, caused by the user's stray untracked ".claude/settings.local copy.json". The git status snapshot confirms that file is untracked. It is not feature code.
- Gate 7 PASS (token_parity 7/7) and Gate 8 PASS (after delta#3) are recorded in the scratchpad ## Blockers, per the brief. The scratchpad is huge and its relevant lines are long, so I did not read those records line by line.
- Backend, tests and config diff versus 726ed3f is empty (brief-supplied; no shell, not re-run).
- Discriminating evidence: Slice 1 has a recorded red-phase (vitest 7 failed at base 726ed3f; Playwright 13 failed / 42 passed on the red stack, with declared characterizations TC-2.7 and TC-2.10). Slices S2 to S9 have none (W3).
- Chain entry for (c): the View Transition chain is entered by real user clicks through the root layout listener. Unchanged.

### Waivers (recorded as waivers, not passes)
- W1 (user-approved 2026-11-26, re-stands): TC-11.5 stays red/uncollected in check_tc_coverage on a single timing flake (tests/integration/resilience/test_task_metrics.py serial-FIFO assertion). Evidence: it passed 3/3 solo on a fresh stack (brief and scratchpad), the failure above (full-suite.log:110-111, 1de559f), and an empty backend/tests/config diff versus 726ed3f (brief-supplied, not re-run). 1683 of 1684 tests in that spawned suite passed. Note: pw-s9-stdout.log no longer holds the original pytest output.
- W2 (user-approved 2026-11-26, stands): TC-11.1 is closed by a manual upsert into reports/release-run.json, backed by the passing [TC-11.1] Playwright case. `make release-run` was executed on 2026-11-26 and exited 1. The T3 gate found no mvp-family junit inputs in this worktree, and nothing in the repo writes a TC-11.1 row.
- W3 (user-approved 2026-11-26, stands): missing fail-before/pass-after records for slices S2 to S9 are accepted as unrecoverable, declared and not silent.
- W4 (user-approved 2026-11-27, new): S9 consumed evidence was refreshed targeted at 75aa61a (vitest carrier plus Playwright with TC-11.5 excluded) without re-running the TC-11.5 backend pytest, which takes about 3 hours. The TC-11.5 backend result therefore rests on the 1de559f run via W1. A separate full chain earlier on 2026-11-27 at 75aa61a recorded the TC-11.5 pytest as 33 failed and 1706 errors from `FileNotFoundError: 'docker'` (Docker.app missing on the host), which is environmental, not a code result. The user waived TC-11.5 as environmental on 2026-11-27 given the empty backend/tests/config diff versus 726ed3f. No clean full pytest pass exists at 75aa61a. The Gate 8 commits since then touch only CSS, classes and test guards.

### Overall: VERIFIED
- Levels 1 to 3 pass and nothing is undeterminable. Level 4 confirms exercised paths: the vitest carrier is 6/6 green and Playwright is 7/7 at 75aa61a with TC-11.5 excluded. Slice 1 has discriminating evidence.
- The verdict is conditional on user waivers W1 to W4. Without them it would be PRESENT_BEHAVIOR_UNVERIFIED, because TC-11.5 stays an uncollected coverage row and S2 to S9 have no red-phase record. The only open finding is the non-blocking WARNING at globals.css:206.
- The one failure in the 128/129 vitest run (scope_guard TC-11.4) comes from a stray user file outside the feature and does not affect the verdict.

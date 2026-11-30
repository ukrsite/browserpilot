---
feature: "ci-first-green"
verdict: "PRESENT_BEHAVIOR_UNVERIFIED"
passed: false
gaps:
  - level: 4
    finding: "The repaired CI jobs (supply-chain pip-audit export/gate/self-test and t1-ui-smoke vitest with python/uv first) have never been observed running on a GitHub Actions runner; all evidence is local execution of extracted step text and depth-1 file:// clones."
    location: ".github/workflows/ci.yml:159-180 (supply-chain), .github/workflows/ci.yml:114-128 (t1-ui-smoke)"
    verifies_with: "After the user pushes fix/ci-first-green (pushing is out of scope for this feature), open the resulting Actions run and confirm: the three pip-audit steps are green with 'No known vulnerabilities found' and 'self-test correctly reports the seeded advisory', and t1-ui-smoke 'UI component tests (vitest)' exits 0 with 0 failures."
  - level: 4
    finding: "TC-A.01 smoke in t1-ui-smoke runs in CI for the first time ever once vitest passes; only a local pass (1 passed in 23.44 s, findings section 8) exists, and a CI-only failure mode is already known in another suite."
    location: ".github/workflows/ci.yml:132-136"
    verifies_with: "Observe the 'TC-A.01 smoke' step in the first CI run of the pushed branch (junit-t1-ui-smoke artifact), or record a user decision that the step may fail as a masked pre-existing failure."
  - level: 4
    finding: "No 'Slice 7 red-phase:' line exists in .claude/scratchpad.md for ci-first-green (S5b and S6 declare NONE with a reason; S1 to S5 carry red-phase records). S7 is a documentation and evidence slice, so the gap is procedural."
    location: ".claude/scratchpad.md:54-68"
    verifies_with: "Add 'Slice 7 red-phase: NONE (declared) - findings/evidence document slice, no production code path' to the scratchpad, or record the depth-1 clone of main (14 failures) versus branch (0 failures) comparison from findings section 3 and 7 as the discriminating evidence."
  - level: 4
    finding: "The numeric evidence in the findings doc (100 tests 0 failures at depth 1, 15-row manifest hash cross-check, pip-audit gate/self-test/4 mutations, 105 pins, 668 teardown errors) was recorded by earlier slices; this static verification could only confirm it is present and internally consistent, not re-run it."
    location: "docs/plans/ci-first-green_findings.md:23-54, 99-147"
    verifies_with: "Re-run on the committed head: depth-1 file:// clone with npm --prefix <clone>/frontend test (expect 100 tests, 0 failures), and the three extracted pip-audit steps with RUNNER_TEMP set (expect exit 0, 0, 0)."
human_verification_required:
  - "Push the branch and confirm in the first real GitHub Actions run that the supply-chain pip-audit export, gate and seeded self-test steps pass and that the job's only remaining red step is npm audit (13 vulnerabilities, a documented user decision)."
  - "Confirm in that same run that t1-ui-smoke vitest passes on the depth-1 checkout (100 tests, 0 failures) and observe the first-ever CI result of the TC-A.01 smoke."
  - "Confirm git-level hygiene that this static pass cannot check (no Bash): git diff --cached --name-only still equals the 11 user-staged files, frontend/tests/unit/.claude/ is untracked, and each feature commit touches only its slice's Files."
  - "Decide the open items the findings doc leaves to the user (O1/O2/O3 for T0, T1 backend options A to D, npm audit upgrades, the 16 base-commit e2e specs); T0 unit, T0 static, T1 backend and supply-chain (npm audit) stay red by design."
generated_at: 2026-11-30 19:31
---

## Verification Report

Feature: ci-first-green (branch fix/ci-first-green, base main at f630f1d). Sources used: `.claude/scratchpad.md`, `docs/plans/ci-first-green_implementation_plan.md`, `docs/plans/ci-first-green_findings.md`, the PRD section 5 requirements as quoted in the plan, and the files on disk. Static analysis only.

### Level 1 - File Existence: PASS
- `.github/workflows/ci.yml` exists (S1, S2).
- `frontend/tests/unit/mock_freeze_guards.test.ts`, `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` [new], `frontend/tests/tools/gen_mock_freeze_manifest.mjs` [new] exist (S3).
- `frontend/tests/unit/color_purity.test.ts`, `frontend/tests/unit/contrast_matrix.test.ts` exist (S4).
- `frontend/tests/unit/vt_guard.test.ts`, `frontend/tests/unit/eslint_style_guard.test.ts` exist (S5).
- `frontend/tests/unit/diff_guards.test.ts` is absent, as planned (S5b deletion; Glob returns no match).
- S6 files: both `## Retired TCs` headings exist (`docs/plans/mistral-redesign_tc_assignment.md:53`, `docs/plans/ui-modernization_tc_assignment.md:50`); `(RETIRED)` rows exist in both QA docs (e.g. `docs/qa/ui-modernization_test_cases.md:190`); `tests/tooling/test_tc_assignment_completeness.py:118-119` carries the one comment plus `QA_TC_TOTAL = 89`.
- `docs/plans/ci-first-green_findings.md` [new] exists (S7), 17 sections.

### Level 2 - No Stubs/Placeholders: PASS
- Scanned `.github/workflows/ci.yml` and `frontend/tests/tools/gen_mock_freeze_manifest.mjs` for TBD/TODO/FIXME/XXX/HACK/placeholder/stub/not implemented: 0 hits in both. No BLOCKER and no WARNING markers.
- Test files and markdown are excluded from this scan by definition. The ci.yml comments contain none of the forbidden tokens (`--ignore-vuln`, `--severity`, `with pip-audit`, `|| true`, `continue-on-error`): the only "severity" text is in the step name, without the flag form.

### Level 3 - Wiring: PASS
- ci.yml is a workflow on `pull_request` and `push` to `main` (lines 6-9). The three pip-audit steps sit in job `supply-chain` (159-180) directly after `uv sync --frozen`; export output `$RUNNER_TEMP/audit-req.txt` is consumed by the gate step (168); the self-test step uses its own seed file. No pipe, no `|| true`, no `continue-on-error`.
- `t1-ui-smoke` order is checkout (114), setup-python (116), `pip install uv==0.13.6` (119), `uv sync --frozen` (120), setup-node (121), `npm ci` (126), vitest (128): python/uv precede vitest, each exactly once in that job. Timeout, permissions and workflow `env` unchanged. The workflow `env` still holds `COMPOSE_PROJECT_NAME` (line 20), consistent with O1 being investigate-only.
- `frontend/vitest.config.ts` exists; the re-anchored tests live under `frontend/tests/unit` and are run by `npm --prefix frontend test` (ci.yml:128).
- `mock_freeze_guards.test.ts` reads the committed manifest by `fs.readFileSync` (line 39, `MANIFEST_FILE` line 24) and has no `spawnSync`/`execFileSync`/`execSync`. The generator is referenced by the manifest header and the test's comments (provenance, not executable).
- `eslint_style_guard.test.ts` carries inline `PINNED_SHA256` for both guard files (lines 21-23) and no git call. `vt_guard.test.ts` asserts `git status` exit 0 (line 53, FR-106). `color_purity.test.ts:251` and `contrast_matrix.test.ts:222` use `git ls-files -co` with no historic SHA in any git argument list.
- Retirement bookkeeping is consistent: `diff_guards.test.ts` absent, `QA_TC_TOTAL = 89`, `(RETIRED)` qualifier idiom used in the QA docs.
- `tests/e2e/test_acceptance.py:118` defines `test_a01_new_run_full_chain_succeeds`, the target of ci.yml:135.
- `uv.lock` pins pip-audit (lines 242, 264, 1050), so `uv run --frozen pip-audit` resolves without an overlay.
- Minor: scratchpad Plan line 52 still shows Slice 7 as `[ ]` although the Status line records S7 as DONE (a091aa4). Bookkeeping only; the findings doc exists on disk.

### Level 4 - Data Flow: WARN
Chains traced, with the thing that enters each:
- pip-audit chain: GitHub trigger (push/PR) -> `supply-chain` job -> `uv export --frozen --no-emit-workspace --all-groups` from the real lockfile -> pip-audit reads that file (`--disable-pip --require-hashes`) -> exit status gates the job. The inline self-test feeds a seeded `requests==2.19.1` and requires exit 1 and `PYSEC-2018-28`, so the gate exercises itself on every CI run. No hardcoded stand-in.
- vitest chain: `t1-ui-smoke` -> uv sync -> npm ci -> `npm --prefix frontend test`; tests read the committed manifest and the working tree, with no dependence on the absent 726ed3f and 58e14d6 commits.

Exercised-path evidence (existing records, cited, not re-run here):
- (a) Discriminating red-phase records in `.claude/scratchpad.md` for this feature: S1 line 55 (old command exits 2 `unrecognized arguments: --severity`, reproduces CI); S2 line 66 (order assertion fails on the old order; no-uv shim fails `make lint`); S3 line 64 (depth-1 scratch clone, 7 of 16 failed, plants reconciled actual == plan); S4 line 62 (2 failed, plants and git shims); S5 line 60 (5 failed in depth-1 clone, tamper plants); S5b line 58 and S6 line 56 declare `NONE` with a stated reason (deletion and bookkeeping slices; S6 ran discriminating negatives and coverage re-runs, exit 0).
- Findings doc claims, by section: section 7 (`docs/plans/ci-first-green_findings.md:139-147`) depth-1 clone of the branch head, vitest exit 0, 100 tests, 0 failures, `git cat-file -e` of both base SHAs fails, TC-11.9 5.19 s, fail-closed shims (exit-128 and exit-0-empty git, no-uv) fail the git-dependent tests; section 2 (lines 38-50) pip-audit export 105 pins, gate "No known vulnerabilities found", self-test exit 0 with PYSEC-2018-28, four mutated self-tests exit 1, strict and skip-editable exit 1; section 8 (line 151) TC-A.01 local smoke 1 passed in 23.44 s, exit 0; section 3 (lines 58-92) main depth-1 run 110 tests/14 failures versus branch 100/0 with the name delta reconciled (17 removed = 15 retired + 2 retitled; 7 added); section 16 (lines 269-281) diff guards clean for markers, `-m`, pyproject, timeouts, `COMPOSE_PROJECT_NAME`, forbidden dirs.
- Static cross-check made here: no marker, `-m`, `pyproject.toml` or timeout change is visible in ci.yml (timeout-minutes 60 on t1-backend/t1-ui-smoke only, as on main per the findings doc); `QA_TC_TOTAL = 89` comment-plus-constant matches the plan.

Gaps (all Level 4, none blocks Levels 1-3):
1. No observation on a real GitHub runner of the repaired jobs (ci.yml:159-180, 114-128). R5 of the plan acknowledges ci.yml cannot run locally; evidence is extracted step text plus depth-1 clones.
2. TC-A.01 runs in CI for the first time (ci.yml:132-136); only a local pass exists.
3. No `Slice 7 red-phase:` line in the scratchpad (procedural; doc slice).
4. The findings doc's numbers are recorded evidence that this static pass could not re-execute.

Retired TCs and coverage: the findings doc and scratchpad record coverage re-runs exit 0 for mistral S1 (16/16), S6 (7/7), S7 (10/10), S8 (1/1) and ui-m S2 (3/3) (scratchpad line 56); these were not re-run here.

### Overall: PRESENT_BEHAVIOR_UNVERIFIED
Levels 1 to 3 pass: every planned file exists, there are no BLOCKER or WARNING markers, and the new artifacts are wired (steps ordered in the workflows, the manifest read by its test, the tests collected by vitest, the retirement docs consistent with the completeness test). The goal conditions (pip-audit gate runs for real and fails on known vulnerabilities, the six UI vitest files fail closed without base commits, python/uv before vitest, retired TCs not leaving coverage red, T0/T1 findings documented with no marker/`-m`/pyproject/timeout change) are each present, correctly wired and backed by recorded local evidence with red-phase records for S1 to S5. However the repaired CI jobs have never been observed on a CI runner, TC-A.01 has never run in CI, and S7 lacks a red-phase record, so this is the honest default `PRESENT_BEHAVIOR_UNVERIFIED` rather than `VERIFIED`. `passed: false`, so `MERGE READY` is not permitted by this gate until the gaps are closed or the user records a waiver. The CI run is expected to stay red by design (T0 unit, T0 static, T1 backend, npm audit; findings section 15), which does not by itself change this verdict.

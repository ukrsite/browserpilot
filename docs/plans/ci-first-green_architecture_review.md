# Architecture review — ci-first-green

Verdict: **PASS-WITH-CONDITIONS** (architect review, 2026-11-30). Facts below were verified by the architect against the code, the CI log of run 46424500980 and local runs. Conditions 1–4 are folded into PRD §5 and the use cases before QA derives cases.

## Verified facts

- pip-audit: 2.10.1, already locked (`pip-audit>=2.7` in the root `pyproject.toml` dev group, `uv.lock`). The `--with pip-audit` overlay is a no-op. 2.10.1 has no severity support anywhere (JSON output is `{id, fix_versions, aliases, description}`; no service exposes severity). Dropping `--severity` alone still fails: `--strict` in environment mode exits 1 on editable workspace members ("Dependency not found on PyPI"), and `--skip-editable` also exits 1 under `--strict`.
- Working invocation: `uv export --frozen --no-emit-workspace --all-groups -o req.txt` (105 hashed pins), then `pip-audit --strict --disable-pip --require-hashes -r req.txt` → "No known vulnerabilities found", exit 0, ~6 s. Seed: `requests==2.19.1` with placeholder hash `sha256:000…0` exits 1 with `PYSEC-2018-28` (plus 9 others); nothing installed, lockfile untouched. Usage error exits 2; missing requirements file exits 1.
- Depth-1 clone: base commits 726ed3f and 58e14d6 are absent; `git diff <sha>` exits 128 with empty stdout. No unit test uses `git log`, tags or other refs.
- CI run has **five** jobs; **T0 static also failed**.
- npm audit (never ran in CI): exits 1 today — 13 vulnerabilities (2 critical, 2 high, 9 moderate): postcss ≤8.5.22 via next (high), zod <4.6.6 direct (high), tinypool ≤2.1.1 (critical).
- Index hygiene: 11 unrelated files are staged by the user (`.claude/settings.json`, `.claude/scratchpad.md.bak`, `.claude/statusline.js`, `.playwright-mcp/*`); they must never be folded into any commit — pathspec commits only.

## Conditions

1. **T0 root cause correction (PRD §5.1, use cases §0.2/UC-4) and T0 static as the fifth failing job.** The 668 T0-unit errors are teardown errors in `tests/fixtures/plugins/edge_collector.py:63`, not "worker tests needing the stack". The workflow-level `env: COMPOSE_PROJECT_NAME` (ci.yml:18-20) applies to every job and activates the autouse `_edge_capture` fixture in jobs with no stack; every teardown runs `docker compose exec api` 3× with two 1 s sleeps (1447 s / 668 ≈ 2.17 s). Errors by directory: tests/unit 431, safety 86, tooling 52, mock_app 30, integration 27, providers 26, worker 16. The same cause fails T0 static's C11 scan (`1 passed, 1 error`). The one genuine misclassification: `tests/safety/test_settings_separation.py::test_api_and_orchestrator_containers_have_no_foreign_bp_vars` (module-level `pytest.mark.unit` on a test using the `stack` fixture).
2. **Name masked downstream failures** in PRD R4 and the findings doc: (a) supply chain stays red after FR-98 on `npm audit --audit-level=high` (dependency/lockfile changes are forbidden by NFR-31 → user decision); (b) once vitest passes, the TC-A.01 smoke runs in CI for the first time ever — FR-99 needs a local `make up-test` + A.01 run as evidence.
3. **`diff_guards.test.ts` is the same defect class and already phantom-passes in CI** (its `git()` helper ignores exit status; depth-1 `git diff 58e14d6` returns empty stdout, so 6 tests pass while checking nothing). Recommendation: RETIRE (feature-scoped ui-modernization branch audit). Fully retiring ui-m TC-1.6 and TC-10.4 trips `tests/tooling/test_tc_assignment_completeness.py` (`QA_TC_TOTAL = 91`), outside NFR-31's permitted edit list → PRD amendment allowing that one-constant change (91→89, with comment). Fallback: record as an accepted phantom pass in the findings doc. Widen AC-50 to "no git invocation against any historical SHA (726ed3f, 58e14d6)".
4. **pip-audit mechanism:** strictness changes from "high or worse" to **any known vulnerability fails**, forced by FR-98's fail-closed rule (2.10.1 carries no severity). State it in the step name, commit and findings doc. Exact shape (load-bearing): export step + audit step (`uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$RUNNER_TEMP/audit-req.txt"`), no `--with pip-audit`, no `|| true`, no `continue-on-error`; plus an inline seeded self-test step (`requests==2.19.1` + zero hash) requiring exit 1 **and** advisory id `PYSEC-2018-28` in the output (a crash or usage error cannot pass). The seed lives inline in ci.yml (no vulnerable package in the lock; follows the TC-S.37 self-test pattern). Future exceptions only via `--ignore-vuln <ID>` with a justification comment.
5. **Re-anchors fail closed and keep a planted-violation check.** No `spawnSync("git", …)` against history in re-anchored tests; every remaining git call (status, ls-files, `diff HEAD`) asserts its exit status; every re-anchored test keeps or adds a check that it fails on a planted violation (UC-2-E2).
6. **Commit hygiene:** pathspec commits only; the user's 11 staged files stay out; `frontend/tests/unit/.claude/` is not committed. (The architect suggested unstaging them; that is NOT done — they are the user's staged entries.)
7. **Widen R2:** 16 e2e specs reference a base commit (`mistral_*` ×7, `modernization_*` ×8, `a11y_diff_axe`); nightly's checkout is depth 1, so nightly T2 Playwright fails on them (they throw, not phantom-pass). Out of scope; record for follow-up; warn against a blanket `fetch-depth: 0` fix there.

## Per-test classification (15 failing + 6 phantom passes)

Summary: RETIRE 6, RE-ANCHOR 8, ENV FIX 1. No fetch-depth change; checkout stays depth 1.

| # | File → test | TC | Class | Durable anchor / what survives |
|---|---|---|---|---|
| 1 | color_purity → (b) coral is the only orange-red family | mistral TC-2.5 | RE-ANCHOR | Scan all lines of tracked+untracked-not-ignored files under `frontend/src` (`git ls-files -co --exclude-standard`); superset of added lines. Planted `#e8590c` check. Token authority (NFR-26) survives. |
| 2 | contrast_matrix → no parallel CSS pipeline by the diff | mistral TC-10.5 | RE-ANCHOR | Scan tracked+untracked files under `frontend/` for tailwind/postcss/.postcssrc/scss/sass/tokens*.css excluding exactly `frontend/src/styles/tokens.css`; synthetic-list check. |
| 3–7 | mock_freeze_guards → TC-7.2 legs (15 templates/one `<style>`; stripped byte-identical; none added/removed; negative control; restyle exists) | mistral TC-7.2 | RE-ANCHOR | Committed manifest `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` (15 paths, `baseStyleBlocks: 1`, sha256 of style-stripped content, `baseStyleBlockSha256`, `stripRegex`). Generator `frontend/tests/tools/gen_mock_freeze_manifest.mjs` reads only `git cat-file -p 726ed3f:<rel>`, refuses to run if base absent; the test asserts its own regex source equals the manifest's. Cross-check base vs worktree hashes at authoring; record in findings. Mock-app frozen DOM (FR-93) survives. |
| 8–9 | mock_freeze_guards → TC-7.3 file-set and hunk audits | mistral TC-7.3 | RETIRE | Feature-scoped audits. |
| 10–13 | vt_guard → middleware.ts / next.config.ts / package.json / SessionProvider.tsx zero diff vs base | mistral TC-10.4 | RETIRE | The rule was "S7 must not touch these"; a permanent freeze would block legitimate dependency/CSP changes. FR-89 view-transition guard survives via vt_guard's 22 other TC-10.4 tests. Knowingly dropped: byte-freeze of those 4 files (mitigated by sensitive-path triage, supply-chain gates, session e2e). |
| 14 | eslint_style_guard → existing guard and fixture byte-identical to base | ui-m TC-12.6 | RE-ANCHOR | Root cause: absent base commit **58e14d6** (not Python/uv). Anchor: inline sha256 constants of `eslint_guard.test.ts` and `fixtures/DangerousFixture.tsx`, equal to the 58e14d6 blobs at authoring. Keeps a tamper tripwire on the C12 / react/no-danger guard. |
| 15 | gate_commands → make lint exits 0 | mistral TC-11.9 | ENV FIX | Log: `uv: command not found` (Makefile:30). Python + uv must be set up before vitest. |
| 16–18 | mock_freeze_guards → tests/mock_app empty diff; router/verify/testing empty diff; hunk-parser self-check | mistral TC-7.3 | RETIRE | First two phantom-pass in CI today. Accepted gap: `mock_app/ui/*.py` routers and `tests/mock_app/` no longer diff-guarded (partly covered by TC-7.7, the TC-7.2 manifest, the mock_app behavior suite, sensitive-path triage). |
| 19–21 | diff_guards.test.ts (6 tests) | ui-m TC-1.6, TC-10.4 | RETIRE (recommended) | Phantom pass; see condition 3. |

Sequencing note: vt_guard's "existing guards unmodified" test (`vt_guard.test.ts:122-132`, `git diff HEAD`) goes red while `eslint_style_guard.test.ts` has uncommitted edits — commit first, then run the full suite.

## Job design (t1-ui-smoke)

Move the existing `setup-python` step (same SHA `6d4fd22b…`), `pip install uv==0.13.6` and `uv sync --frozen` before `setup-node`, `npm ci` and vitest; remove the later copies. No new action (no `astral-sh/setup-uv`, which NFR-32 forbids; amend FR-102's wording). No `fetch-depth` change; permissions unchanged. `make lint` needs the full synced environment. Cost ≈ zero net (moved, not added; uv sync ~1.3 s, make lint ~2 s; vitest ~49 s). The global `COMPOSE_PROJECT_NAME` does not affect vitest.

## Retired-TC bookkeeping

Do not change `scripts/check_tc_coverage.py` (it parses only `## Assignment`, `## Split TCs`, `## Report sources`; an added `## Retired TCs` table is ignored by construction).
- Mistral TC assignment (`docs/plans/mistral-redesign_tc_assignment.md`): S6 Assignment row `TC-7.1..4, TC-7.6..9` → `TC-7.1, TC-7.2, TC-7.4, TC-7.6..9`; Report-sources vitest S6 row → `TC-7.2, TC-7.7`; add `## Retired TCs` table (`| TC | former slice | reason | retiring commit | feature |`); correct line 3's wrong claim that the completeness test covers mistral. QA doc: keep the TC-7.3 row prefixed `RETIRED (ci-first-green, <sha>): …`; annotate TC-10.4 (frozen-file leg retired), TC-2.5, TC-10.5, TC-7.2 (re-anchored).
- ui-m: TC-12.6 QA row annotated only (still owned, 2 surviving carriers). TC-1.6 / TC-10.4 retired only if condition 3 is adopted (needs the `QA_TC_TOTAL` bump).
- Re-run with a fresh vitest junit (`rm -f` old report first): mistral S1, S6, S7, S8 (`--assignment …mistral…`), ui-m S2 (`--assignment …ui-modernization…`). S1, S6, S7 own Playwright TCs and need `--playwright-json reports/pw-s{1,6,7}.json` (gitignored `reports/`; copy with documented provenance or re-run the stack).

## Findings deliverable (docs/plans/ci-first-green_findings.md)

T0 unit: root cause per condition 1; per-directory counts; timing arithmetic; the one genuine marker misclassification. Options: O1 job-scope `COMPOSE_PROJECT_NAME` (workflow-level → job-level `env` on `t1-backend` and `t1-ui-smoke`; ~6 lines, low risk; fixes T0 static and all 668 errors; changes no marker/selection/timeout); O2 move the stack test out of the unit-marked module (marker change; user decision); O3 make `_edge_capture` attach only when `"stack" in request.fixturenames` (outside NFR-31, medium risk to TC-M.7). Recommendation: O1 + O2, O3 later. **O1 is a scope decision for the user** — FR-104 is investigate-only.

T1 backend: not established. Hypotheses: H1 per-test `_edge_capture` docker exec on ~749 stack-attached tests (~12–25 min overhead); H2 private testcontainers in db/con; H3 unbounded wait/hang in one leg; H4 up-test + playwright install. Evidence to gather (read-only): `gh run view 46424500980 --json jobs` step timings; `gh run download 46424500980 -n junit-t1-backend`; locally `make up-test` + each leg with `--durations=50` and `docker compose exec -T api` latency.

Also record: pip-audit evidence (version, flags, strict/editable failure, clean run, seed), FR-102 root causes (TC-12.6 = missing 58e14d6; TC-11.9 = `uv` missing), the classification table, conditions 2, 3, 7, shallow-clone evidence. Verify: `git diff main` shows no change to markers, `-m` expressions, `pyproject.toml` or `timeout-minutes`.

## Slices, waves, security pre-review

Sensitive paths touched: `.github/workflows/ci.yml`, `docs/PRD.md`.

| Wave | Slice | Files | Security pre-review |
|---|---|---|---|
| W1 (tracer) | S1: pip-audit gate + seeded self-test, local evidence | ci.yml | Yes |
| W2 | S2: t1-ui-smoke step reorder | ci.yml (after S1) | Yes |
| W2 | S3: TC-7.2 manifest re-anchor + generator; TC-7.3 retire | mock_freeze_guards.test.ts, fixtures/mock_freeze_726ed3f.json, tools/gen_mock_freeze_manifest.mjs | No |
| W2 | S4: TC-2.5(b), TC-10.5 working-tree re-anchors | color_purity.test.ts, contrast_matrix.test.ts | No |
| W2 | S5: vt_guard frozen-file retire; TC-12.6 hash re-anchor | vt_guard.test.ts, eslint_style_guard.test.ts | Recommended |
| W2 (optional) | S5b: diff_guards retire (condition 3) | diff_guards.test.ts | No |
| W3 | S6: bookkeeping + coverage re-runs | docs/plans/*, docs/qa/* (+ tests/tooling constant if amended) | No |
| W4 | S7: findings doc; depth-1 `file://` clone reproduction (AC-50/NFR-35); local A.01 smoke | docs/plans/ci-first-green_findings.md | No |

W2 slices touch disjoint files except S1/S2 sharing ci.yml (S2 follows S1); run parallel slices in separate worktrees.

## Boundary impact

None on the product (nothing under backend/, mock_app/, frontend/src/, infra/, config/). No new dependency direction, circular dependency or schema change.

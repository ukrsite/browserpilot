# Use Cases: ci-first-green — First green CI run: fix what is fixable, diagnose the rest

> Based on [PRD](../PRD.md) — Section 5 "ci-first-green" (FR-98..FR-104, NFR-31..NFR-35, AC-48..AC-56, risks R1-R5) plus the PRD §5 amendment (new FR/NFR/AC ids added concurrently; referenced descriptively here). Architecture input: [architecture review](../plans/ci-first-green_architecture_review.md) (PASS-WITH-CONDITIONS, conditions 1-7).
>
> Created 2026-11-30: UC-1 through UC-5 for the ci-first-green feature (CI/test-infrastructure only). No prior use-case file covers CI gates; the siblings `mistral-redesign_use_cases.md` and `ui-modernization_use_cases.md` are the origin of the base-commit audits this feature retires or re-anchors. These IDs are a NEW series; `UC-n` here always means ci-first-green.
>
> Updated 2026-11-30 (architecture review folded in): corrected the T0 root cause (workflow-level `COMPOSE_PROJECT_NAME` activating the autouse `_edge_capture` fixture; T0 static is the fifth failing job); UC-1 rewritten to the export + `--strict --disable-pip --require-hashes` mechanism with an inline seeded self-test (any known vulnerability fails); UC-2 resolved to RETIRE 6 / RE-ANCHOR 8 / ENV FIX 1 with fail-closed re-anchors and no `fetch-depth` change; UC-3 bookkeeping reduced to Assignment/Report-sources removal plus a `## Retired TCs` table and a `QA_TC_TOTAL` 91 to 89 constant edit; UC-4 gains options O1/O2/O3 and T1 hypotheses H1-H4; UC-5 gains commit hygiene; "Open questions" replaced by "Resolved decisions".

This document is the single source of truth for QA mapping and verification of the CI repair. ID scheme: `UC-n` primary flow, `UC-n-A#` alternative, `UC-n-E#` error, `UC-n-EC#` edge case.

**Explicit non-flows (global):** zero product behavior change (NFR-31). Nothing under `backend/`, `mock_app/`, `frontend/src/`, `infra/`, `config/` changes (AC-55). No pytest marker, `-m` expression, `pyproject.toml` or `timeout-minutes` change (AC-54). No `fetch-depth` change. No push or merge. No dependency or lockfile change (so `npm audit` stays red, UC-1-E7). `nightly.yml` and the 16 e2e specs that reference a base commit are out of scope (PRD R2, widened). The O1 job-env scoping of `COMPOSE_PROJECT_NAME` is a user decision and is NOT implemented here.

---

## 0. Conventions, Facts and Preconditions

### 0.1 Actors

| Actor | Meaning |
|-------|---------|
| Maintainer | Dev who edits `ci.yml` / frontend tests / bookkeeping docs, reproduces in a depth-1 clone, reads the findings doc and decides on T0/T1 follow-ups. |
| CI runner | GitHub Actions `ubuntu-latest`; `actions/checkout` default shallow clone (depth 1, only the tip commit; `726ed3f` and `58e14d6` absent). |
| pip-audit | Version 2.10.1, already locked (`pip-audit>=2.7` in the root `pyproject.toml` dev group, `uv.lock`); the `--with pip-audit` overlay is a no-op. No severity support anywhere (JSON findings are `{id, fix_versions, aliases, description}`). |
| vitest | `npm --prefix frontend test`, runs `frontend/tests/unit/*.test.ts` (110 tests; 110/110 locally at f630f1d; 15 fail in CI plus 6 phantom passes in `diff_guards.test.ts`). |
| TC-coverage checker | `scripts/check_tc_coverage.py <slice-id> --junit <report>`: parses only `## Assignment`, `## Split TCs`, `## Report sources`; exits 0 covered / 1 uncovered-or-failing / 2 malformed / 3 duplicate ownership. Other sections (e.g. `## Retired TCs`) are ignored by construction; it is NOT changed. |
| Security gate | Security-audit review applied because `.github/workflows/` and `docs/PRD.md` are sensitive paths. |

### 0.2 Observed facts that scenarios rely on (run 46424500980, commit f630f1d)

- The CI run has FIVE failing jobs: supply-chain (pip-audit), T0 unit, T0 static, T1 backend, T1 UI smoke.
- **pip-audit step**: `uv run --with pip-audit pip-audit --strict --severity high` dies with `unrecognized arguments: --severity`. Dropping `--severity` alone still fails: in environment mode `--strict` exits 1 on editable workspace members ("Dependency not found on PyPI"), and `--skip-editable` also exits 1 under `--strict`. Working invocation: `uv export --frozen --no-emit-workspace --all-groups -o req.txt` (105 hashed pins) then `pip-audit --strict --disable-pip --require-hashes -r req.txt` gives "No known vulnerabilities found", exit 0, about 6 s. Seed `requests==2.19.1` with placeholder hash `sha256:000...0` exits 1 with `PYSEC-2018-28` (plus 9 others); usage error exits 2; missing requirements file exits 1.
- **T0 unit root cause (corrected)**: `1 failed, 672 passed, 668 errors in 24 min`. The 668 errors are TEARDOWN errors from the autouse `_edge_capture` fixture at `tests/fixtures/plugins/edge_collector.py:63`, NOT "worker tests needing the stack". The workflow-level `env: COMPOSE_PROJECT_NAME` (ci.yml:18-20) applies to every job and activates that fixture in jobs that have no stack; each teardown runs `docker compose exec api` 3 times with two 1 s sleeps (1447 s / 668 is about 2.17 s each). Errors by directory: tests/unit 431, safety 86, tooling 52, mock_app 30, integration 27, providers 26, worker 16 (sum 668). The one genuine misclassification: `tests/safety/test_settings_separation.py::test_api_and_orchestrator_containers_have_no_foreign_bp_vars` (module-level `pytest.mark.unit` on a test that uses the `stack` fixture).
- **T0 static**: the C11 scan fails `1 passed, 1 error` from the same cause, making it the fifth failing job.
- **T1 backend**: killed at 60 min, no failed-step log; root cause not established.
- **T1 UI vitest**: the 15 failing tests by file: `color_purity` 1 (mistral TC-2.5(b)), `contrast_matrix` 1 (TC-10.5), `mock_freeze_guards` 7 (TC-7.2 x5, TC-7.3 x2), `vt_guard` 4 (TC-10.4 frozen files), `eslint_style_guard` 1 (ui-m TC-12.6), `gate_commands` 1 (TC-11.9 `make lint`). Plus 3 `mock_freeze_guards` TC-7.3 tests (two phantom-pass, one hunk-parser self-check) and 6 `diff_guards.test.ts` tests (ui-m TC-1.6, TC-10.4) that PHANTOM-PASS: the `git()` helper ignores exit status and depth-1 `git diff 58e14d6` returns empty stdout (exit 128).
- Base commits: `color_purity`, `contrast_matrix`, `mock_freeze_guards`, `vt_guard` use `726ed3f`; `eslint_style_guard` and `diff_guards` use `58e14d6`. A grep for `726ed3f` alone misses the second defect; any historical SHA is the defect class. No unit test uses `git log`, tags or other refs.
- TC-11.9: log shows `uv: command not found` (Makefile:30); vitest runs before `setup-python`/`uv sync` in `t1-ui-smoke`.
- npm audit has never run in CI; locally it exits 1 today: 13 vulnerabilities (2 critical, 2 high, 9 moderate): postcss <=8.5.22 via next (high), zod <4.6.6 direct (high), tinypool <=2.1.1 (critical).
- Index hygiene: 11 unrelated files are staged by the user (`.claude/settings.json`, `.claude/scratchpad.md.bak`, `.claude/statusline.js`, `.playwright-mcp/*`); `frontend/tests/unit/.claude/` is untracked.
- Precedent: `scope_guard.test.ts` retired in commit `914a31e`.

### 0.3 Shared precondition

Branch `fix/ci-first-green` (or its feature branch) based on main at f630f1d; `docs/plans/ci-first-green_findings.md` is the feature's evidence sink (FR-104, AC-49, AC-52); permitted edit set per NFR-31 as widened by the PRD §5 amendment (one-constant edit in `tests/tooling/test_tc_assignment_completeness.py`, UC-3).

---

## UC-1: pip-audit gate runs for real and fails closed

**Actor**: CI runner (supply-chain job), pip-audit; Maintainer (verification)
**Preconditions**: 0.3; `uv.lock` committed; `uv sync --frozen` succeeded; pip-audit 2.10.1 locked in the dev group.
**Trigger**: `supply-chain` job reaches the pip-audit step on PR/push to main.
**Related**: FR-98, AC-48, AC-49, NFR-33, R3; PRD §5 amendment (pip-audit mechanism).

### Primary Flow (Happy Path)
1. Maintainer records in the findings doc: pip-audit version 2.10.1, that it has no severity data in any service, and that the old `--severity high` flag does not exist.
2. The workflow gains an export step: `uv export --frozen --no-emit-workspace --all-groups` writing to `$RUNNER_TEMP/audit-req.txt` (105 hashed pins; workspace members excluded).
3. The audit step runs `uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$RUNNER_TEMP/audit-req.txt"`; no `--with pip-audit`, no `|| true`, no `continue-on-error`.
4. On the clean lockfile the step prints "No known vulnerabilities found" and exits 0 (about 6 s).
5. An inline seeded self-test step writes `requests==2.19.1` with placeholder hash `sha256:000...0` (inline in `ci.yml`; nothing installed, lockfile untouched), runs the same pip-audit flags against it, and requires BOTH exit status 1 AND the advisory id `PYSEC-2018-28` in the output.
6. The step name, commit message and findings doc state the strictness change: "any known vulnerability fails" (stricter than the former "high or worse"; forced by fail-closed because 2.10.1 carries no severity).

**Postconditions**: the gate executes and fails on any known vulnerability; the self-test proves the gate can fail for the right reason on every run; strictness delta documented in step name, commit/PR and findings doc (AC-49).

### Alternative Flows
- **UC-1-A1: Future accepted exception** — a vulnerability with no available fix must be tolerated. Only mechanism: `--ignore-vuln <ID>` on the audit step with an adjacent justification comment; never a global filter, severity guess or `|| true`.
- **UC-1-A2: Local evidence run** — Maintainer reproduces the export + audit locally (same flags) before the CI change is trusted; records exit 0 on the clean lock and exit 1 + `PYSEC-2018-28` on the seed in the findings doc (AC-48).

### Error Flows
- **UC-1-E1: Seeded self-test sees no failure** — if the seeded audit exits 0 (gate cannot detect), or exits 1 without `PYSEC-2018-28` in the output, the self-test step fails the job.
  1. Self-test captures exit status and output without letting the shell abort early on the expected non-zero.
  2. Asserts `status == 1` and `grep PYSEC-2018-28`.
  3. Either assertion false -> step exits non-zero with a message naming which one failed.
- **UC-1-E2: Crash or usage error cannot pass the self-test** — pip-audit exits 2 (usage error / renamed flag) or exits 1 for a missing requirements file (no advisory id in output).
  1. Because the self-test needs exit 1 AND the advisory id, exit 2 fails it, and exit 1 without `PYSEC-2018-28` fails it.
  2. The job fails loudly; a usage error is never read as "found vulnerabilities, gate works".
- **UC-1-E3: Original defect class** — a final step containing `--severity`, `|| true`, `continue-on-error`, or `--with pip-audit` is a defect. Test: grep the final workflow for these tokens (all absent in the pip-audit steps).
- **UC-1-E4: Strict-mode failure on editable workspace members (flow WITHOUT export)** — auditing the synced environment directly with `--strict`.
  1. pip-audit exits 1 with "Dependency not found on PyPI" for the editable workspace members (`--skip-editable` also exits 1 under `--strict`).
  2. This is why the export (`--no-emit-workspace`) + `-r` flow is mandatory; dropping only `--severity` is NOT a valid fix.
  3. Recorded in the findings doc as the reason for the shape of the step.
- **UC-1-E5: Vulnerability service unreachable** — network/service outage during audit. Step fails (never passes on "could not check"); rerun is the recovery.
- **UC-1-E6: Real vulnerability appears in the lock** — a future advisory hits a locked package: job fails regardless of severity (no severity data to filter on); recovery is bump the dependency (separate change) or A1 exception with justification.
- **UC-1-E7: Masked-failure scenario — npm audit downstream stays red** — after FR-98 the supply-chain job proceeds past pip-audit to `npm audit --audit-level=high`, which has never run in CI and exits 1 (13 vulnerabilities: 2 critical, 2 high, 9 moderate).
  1. Job stays red; this is named in PRD R4 and the findings doc as a known masked failure.
  2. Fixing it needs dependency/lockfile changes, forbidden by NFR-31; it is a USER DECISION and out of scope.
  3. The `npm audit` step is NOT edited, weakened or marked continue-on-error.

### Edge Cases
- **UC-1-EC1: Low/medium finding** — fails like any other (no severity filtering exists); step name says so.
- **UC-1-EC2: Unpinned overlay removed** — `--with pip-audit` is dropped (no-op, since 2.10.1 is locked); tool version now comes from `uv.lock`, so output format cannot drift between runs.
- **UC-1-EC3: Zero findings but non-zero tool exit** — job fails; the tool's exit status is authoritative, not output emptiness.
- **UC-1-EC4: Placeholder hash on the seed** — `--require-hashes` with the zero hash must not trigger a download/install; the vulnerability lookup still reports PYSEC-2018-28 (verified exit 1).
- **UC-1-EC5: Export file location and lockfile integrity** — requirements file lives under `$RUNNER_TEMP`, is never committed, and `git diff` on `uv.lock` stays empty (`--frozen`).
- **UC-1-EC6: Future exception hygiene** — any `--ignore-vuln` without a justification comment is a review failure (UC-5-E3).

### Data Requirements
- **Input**: `uv.lock`, pip-audit 2.10.1, inline seed (evidence and self-test only).
- **Output**: modified/added steps in `ci.yml`; verification evidence in `docs/plans/ci-first-green_findings.md`.
- **Side Effects**: none beyond CI; no lockfile change.

---

## UC-2: T1 UI vitest job passes in a depth-1 clone without losing lasting invariants

**Actor**: CI runner (`t1-ui-smoke`), vitest; Maintainer
**Preconditions**: 0.3; runner clone is depth 1 (`726ed3f` and `58e14d6` unreachable).
**Trigger**: `npm --prefix frontend test` in `t1-ui-smoke`.
**Related**: FR-99, FR-100, FR-101, FR-102, AC-50, AC-51, AC-52, NFR-32, NFR-33, NFR-34, NFR-35, R1, R2; PRD §5 amendment (widened AC-50, phantom-pass retirement, FR-102 wording).

### Primary Flow (Happy Path)
1. The per-test classification (architect-resolved) is applied, 15 failing tests plus 6 phantom passes: **RETIRE 6, RE-ANCHOR 8, ENV FIX 1**. Checkout stays depth 1; no `fetch-depth` change.

| # | File -> test | TC | Class | Durable anchor |
|---|---|---|---|---|
| 1 | color_purity -> (b) coral is the only orange-red family | mistral TC-2.5 | RE-ANCHOR | scan all lines of `git ls-files -co --exclude-standard` under `frontend/src` (superset of added lines) |
| 2 | contrast_matrix -> no parallel CSS pipeline by the diff | mistral TC-10.5 | RE-ANCHOR | scan tracked+untracked files under `frontend/` for tailwind/postcss/.postcssrc/scss/sass/`tokens*.css` excluding exactly `frontend/src/styles/tokens.css` |
| 3-7 | mock_freeze_guards -> TC-7.2 legs (15 templates one `<style>`; stripped byte-identical; none added/removed; negative control; restyle exists) | mistral TC-7.2 | RE-ANCHOR | committed manifest `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` |
| 8-9 | mock_freeze_guards -> TC-7.3 file-set and hunk audits | mistral TC-7.3 | RETIRE | feature-scoped audits |
| 10-13 | vt_guard -> middleware.ts / next.config.ts / package.json / SessionProvider.tsx zero diff vs base | mistral TC-10.4 | RETIRE | frozen-file leg only; 22 other TC-10.4 tests (FR-89) survive |
| 14 | eslint_style_guard -> existing guard + fixture byte-identical to base | ui-m TC-12.6 | RE-ANCHOR | inline sha256 constants of `eslint_guard.test.ts` and `fixtures/DangerousFixture.tsx` equal to the `58e14d6` blobs |
| 15 | gate_commands -> make lint exits 0 | mistral TC-11.9 | ENV FIX | Python + uv before vitest |
| 16-18 | mock_freeze_guards -> tests/mock_app empty diff; router/verify/testing empty diff; hunk-parser self-check | mistral TC-7.3 | RETIRE | first two phantom-pass today |
| 19-21 | diff_guards.test.ts (6 tests) | ui-m TC-1.6, TC-10.4 | RETIRE | phantom pass (exit status ignored); the file is deleted |

2. Retired tests are deleted (precedent `914a31e`), not `.skip`/`.todo`. `diff_guards.test.ts` is deleted whole. Shared helpers left unused (`git()`, `BASE`) are removed so lint/tsc stay green.
3. Re-anchored tests read only files present in a depth-1 clone (working tree, committed manifest, inline hash constants). They contain no `spawnSync("git", ...)` against history (no `git show <sha>`, `git diff <sha>`, `git log`); every remaining git call (`status`, `ls-files`, `diff HEAD`) asserts its exit status, so a failing git call fails the test (fail closed, never phantom-pass).
4. In `ci.yml` `t1-ui-smoke`, the existing `setup-python` step (same SHA-pinned line), `pip install uv==0.13.6` and `uv sync --frozen` are MOVED before `setup-node`, `npm ci` and vitest; the later copies are removed. No new action (no `astral-sh/setup-uv`, forbidden by NFR-32; FR-102's wording is amended). Permissions unchanged. (AC-51)
5. In a fresh `git clone --depth 1 file://<repo>` after the same Python/uv setup, `npm --prefix frontend test` exits 0 and no unit test invokes git against a historical SHA (726ed3f, 58e14d6) (AC-50 widened). No file under `frontend/tests/unit/` references either SHA except as documentation text or the generator provenance.
6. `t1-ui-smoke` stays within `timeout-minutes: 60` (NFR-34); net cost is about zero (steps moved, not added: `uv sync` about 1.3 s, `make lint` about 2 s, vitest about 49 s).

**Postconditions**: job green in CI; every kept test asserts at least what it asserted before (AC-52); 6 retired + 8 re-anchored + 1 env fix = 15 failing tests accounted once each, and the 6 phantom passes in `diff_guards.test.ts` are accounted separately as retired; the TC-7.3 phantom-pass/self-check tests (16-18) are part of the 6-retired-TC-7.3/10.4 carriers per the review table.

### Alternative Flows
- **UC-2-A1: TC-7.2 manifest + generator** — `frontend/tests/tools/gen_mock_freeze_manifest.mjs` reads ONLY `git cat-file -p 726ed3f:<rel>` for the 15 templates and refuses to run if the base is absent. It writes the manifest: 15 paths, `baseStyleBlocks: 1`, sha256 of style-stripped content, `baseStyleBlockSha256`, `stripRegex`. The test asserts its own regex source equals the manifest's `stripRegex`, then compares working-tree stripped hashes. At authoring, base-vs-worktree hashes are cross-checked and the result recorded in the findings doc (the frozen mock-app DOM, FR-93, survives).
- **UC-2-A2: Working-tree scans (TC-2.5(b), TC-10.5)** — "added lines are pure" becomes "all lines of all tracked+untracked-not-ignored files are pure"; the assertion is equal or stronger, never weaker. Token authority (NFR-26) survives.
- **UC-2-A3: Inline-hash tamper tripwire (TC-12.6)** — the test hashes the two current files with sha256 and compares to constants committed inline; keeps a tripwire on the C12 / `react/no-danger` guard and its fixture. Root cause recorded: absent base commit `58e14d6` (NOT Python/uv).

### Error Flows
- **UC-2-E1: Base commit absent (original defect)** — any test still shelling to `git show/diff <sha>` gets exit 128 in the depth-1 clone. The reproduction must show zero such failures.
- **UC-2-E2: Planted-violation checks (fail closed)** — each re-anchored test keeps or gains a check that it FAILS on a planted violation, then returns green on revert:
  1. TC-2.5(b): plant `#e8590c` in a scratch file under `frontend/src` -> fails.
  2. TC-10.5: synthetic file list containing a `postcss.config.mjs` / `tailwind.config.*` -> fails; `tokens.css` alone passes.
  3. TC-7.2: a DOM tweak outside `<style>`, a deleted template or a 16th template -> fails (the existing negative control survives, running against the manifest).
  4. TC-12.6: byte change to `eslint_guard.test.ts` or `DangerousFixture.tsx` -> hash mismatch fails.
  5. A git call returning non-zero in any re-anchored test fails the test (exit-status asserted).
  A re-anchored test that stays green under its plant is a gate-erosion defect (R1).
- **UC-2-E3: `make lint` cannot run (no Python/uv)** — if vitest still runs before Python/uv setup, TC-11.9 fails (`uv: command not found`). Order asserted by reading `ci.yml`: setup-python, `pip install uv==0.13.6`, `uv sync --frozen` precede `setup-node`/`npm ci`/vitest, and no later duplicate remains.
- **UC-2-E4: TC-12.6 root cause** — `eslint_style_guard.test.ts` fails because `git show 58e14d6:<ref>` cannot find the commit; the lint behavior it asserts (a JSX `style` attribute is refused) stays asserted by the surviving carriers.
- **UC-2-E5: Masking by regenerating the anchor** — a manifest or hash regenerated after real drift is a defect; the generator reads only from the base blobs and refuses without the base; inline hashes equal the `58e14d6` blobs at authoring; provenance is recorded in the findings doc.
- **UC-2-E6: Mid-job regression of a non-failing test** — a previously passing test (TC-7.7, TC-2.6, TC-10.2, view-transition behavior, eslint_guard) goes red after edits -> fix before proceeding.
- **UC-2-E7: Phantom pass retained** — a test whose git helper ignores exit status (`diff_guards.test.ts`) passes in CI while checking nothing; a retained or re-anchored test that can pass on exit 128 is a defect; `diff_guards.test.ts` is deleted.
- **UC-2-E8: Sequencing — vt_guard "existing guards unmodified" goes red** — `vt_guard.test.ts:122-132` (`git diff HEAD`) fails while `eslint_style_guard.test.ts` has uncommitted edits. Recovery: commit the eslint_style_guard change first, then run the full suite; the red during the uncommitted window is expected, not a regression.

### Edge Cases
- **UC-2-EC1: Local full-history run** — in the developer's full checkout `npm --prefix frontend test` is green and independent of depth; passes = 110 minus deleted tests (retired TC-7.3 x4, TC-10.4 frozen x4, diff_guards x6 and so on, per final count), 0 fail.
- **UC-2-EC2: Depth-1 reproduction recipe (NFR-35)** — `git clone --depth 1 file://<repo> <dir>` (a plain path ignores `--depth`), then the same install steps; confirm `git cat-file -e 726ed3f` and `58e14d6` fail so the reproduction is real. Local-only verification is not accepted.
- **UC-2-EC3: Accepted residual gap after TC-7.3 retirement** — `mock_app/ui/*.py` routers and `tests/mock_app/` are no longer diff-guarded. Partly covered by TC-7.7 (single-style-block scan), the TC-7.2 manifest, the mock_app behavior suite and sensitive-path triage. Recorded in the findings doc as an explicit accepted decision (NFR-33), not silence.
- **UC-2-EC4: `scope_guard` precedent (914a31e)** — deleted file, no stub, one commit message stating why.
- **UC-2-EC5: Tags shared between files** — `TC-10.4` also lives in legacy/ui-m suites; retiring the mistral vitest carrier must not change which junit feeds which slice (UC-3-EC1).
- **UC-2-EC6: Partial file retirement** — `mock_freeze_guards` keeps TC-7.7 and re-anchored TC-7.2; `vt_guard` keeps its 22 other TC-10.4 tests; only the feature-scoped tests are deleted.
- **UC-2-EC7: Duration** — `make lint` inside vitest has a 10-minute test timeout and must not exceed it; the job stays inside 60 minutes.
- **UC-2-EC8: R2 widened — 16 e2e specs reference a base commit** — `mistral_*` x7, `modernization_*` x8, `a11y_diff_axe` x1. Nightly's checkout is depth 1, so nightly T2 Playwright fails on them (they throw, not phantom-pass). Out of scope; recorded for follow-up with a warning against a blanket `fetch-depth: 0` fix there.
- **UC-2-EC9: TC-A.01 smoke runs in CI for the first time ever** — once vitest passes, `t1-ui-smoke` proceeds to later steps including the TC-A.01 smoke, never run in CI before. FR-99 requires local evidence from `make up-test` + A.01 (with `COMPOSE_PROJECT_NAME` per project rules); a CI failure there is a masked downstream failure (PRD R4), not a regression of this feature.
- **UC-2-EC10: Knowingly dropped byte-freeze of 4 files** — `middleware.ts`, `next.config.ts`, `package.json`, `SessionProvider.tsx` lose their zero-diff freeze (the rule was "S7 must not touch these"; a permanent freeze would block legitimate dependency/CSP changes). Mitigations: sensitive-path triage, supply-chain gates, session e2e. Recorded as an accepted decision.
- **UC-2-EC11: Working-tree scan scope** — scans use `git ls-files -co --exclude-standard`, so untracked-not-ignored files are included and gitignored build output (`.next`, `node_modules`) is not; the scan must not depend on a clean tree and must not read the user's staged unrelated files as violations (they are outside `frontend/src`).
- **UC-2-EC12: Manifest cross-check at authoring** — base-vs-worktree hashes of the 15 templates are compared when the generator runs; any mismatch is investigated before the manifest is committed (UC-2-E5).

### Data Requirements
- **Input**: the 15 failing tests + `diff_guards.test.ts`, base SHAs `726ed3f`/`58e14d6` (authoring only), `ci.yml` job steps.
- **Output**: edited/deleted test files; new `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json`; new `frontend/tests/tools/gen_mock_freeze_manifest.mjs`; reordered `t1-ui-smoke` steps; classification table in the findings doc.
- **Side Effects**: none on product code.

---

## UC-3: Retired TC ids are bookkept consistently; the coverage checker stays truthful

**Actor**: Maintainer; TC-coverage checker; completeness test
**Preconditions**: UC-2 retired tag-carrying tests; ownership in `docs/plans/mistral-redesign_tc_assignment.md` and `docs/plans/ui-modernization_tc_assignment.md`.
**Trigger**: a test carrying `[TC-x.y]` is deleted.
**Related**: FR-103, AC-53, NFR-33; PRD §5 amendment (one-constant edit exception).

### Primary Flow (Happy Path)
1. For every retired test, determine which TC ids it carried and whether a surviving carrier remains (a TC with surviving carriers is NOT retired).
2. `scripts/check_tc_coverage.py` is NOT changed (it parses only `## Assignment`, `## Split TCs`, `## Report sources`; a new `## Retired TCs` table is ignored by construction).
3. Mistral assignment (`docs/plans/mistral-redesign_tc_assignment.md`): S6 Assignment row `TC-7.1..4, TC-7.6..9` becomes `TC-7.1, TC-7.2, TC-7.4, TC-7.6..9`; Report-sources vitest S6 row becomes `TC-7.2, TC-7.7`; a `## Retired TCs` table is added (`| TC | former slice | reason | retiring commit | feature |`); line 3's incorrect claim that the completeness test covers mistral is corrected.
4. QA doc: the TC-7.3 row is kept and prefixed `RETIRED (ci-first-green, <sha>): ...`; TC-10.4 (frozen-file leg retired), TC-2.5, TC-10.5 and TC-7.2 (re-anchored) are annotated. ui-m TC-12.6 is annotated only (still owned, 2 surviving carriers).
5. ui-m TC-1.6 and TC-10.4 (carried by the retired `diff_guards.test.ts`) are removed from the ui-m assignment and tabled as retired; this trips `tests/tooling/test_tc_assignment_completeness.py` (`QA_TC_TOTAL = 91`), so that one constant is edited 91 to 89 with an explanatory comment (permitted by the PRD §5 amendment; no other change to that file).
6. Coverage is re-run with a fresh vitest junit (`rm -f` the old report first) for: mistral S1, S6, S7, S8 (`--assignment docs/plans/mistral-redesign_tc_assignment.md`) and ui-m S2 (`--assignment docs/plans/ui-modernization_tc_assignment.md`); each exits 0. S1, S6 and S7 own Playwright TCs and need `--playwright-json reports/pw-s1.json`, `pw-s6.json`, `pw-s7.json` (gitignored `reports/`; copy with documented provenance or re-run the stack).
7. The completeness test passes with `QA_TC_TOTAL = 89`.

**Postconditions**: no coverage check is red or misleading; retirement is traceable from QA doc to assignment file `## Retired TCs` table to commit.

### Alternative Flows
- **UC-3-A1: Partial retirement keeps the TC owned** — TC-7.2 (re-anchored), TC-2.5, TC-10.5, TC-12.6 and mistral TC-10.4 (22 surviving vt_guard tests) stay owned and collected; surviving carriers keep the exact `[TC-x.y]` tag in test names so `TAG_RE` finds them.
- **UC-3-A2: Fallback if the diff_guards retirement is not adopted** — ui-m TC-1.6/TC-10.4 stay owned, `QA_TC_TOTAL` is unchanged at 91, and the 6 phantom passes are recorded in the findings doc as an accepted phantom pass; AC-50 is not satisfiable for `58e14d6` in that case, so this fallback requires an explicit decision (see Resolved decisions D-3).

### Error Flows
- **UC-3-E1: Owned-but-uncollected** — test deleted, Assignment unchanged -> checker exits 1 for that slice. Must not remain.
- **UC-3-E2: Malformed edit** — a retired marker inside the Assignment cell (`TC-7.3 (retired)`) -> exit 2; tokens stay valid.
- **UC-3-E3: Duplicate ownership** — a TC left in one row while moved elsewhere -> exit 3; must not occur.
- **UC-3-E4: Silent coverage loss** — retiring a TC that still guards a lasting invariant (R1); the findings doc shows each retired TC has no remaining invariant, else it is kept.
- **UC-3-E5: Completeness constant not bumped** — ui-m TC-1.6/TC-10.4 retired but `QA_TC_TOTAL` still 91 -> `tests/tooling/test_tc_assignment_completeness.py` fails. Conversely, bumping the constant without retiring is also a defect. Only that one-constant change (with comment) is permitted; any other edit to the tooling test or to `check_tc_coverage.py` violates the amendment.

### Edge Cases
- **UC-3-EC1: Tag collisions** — bare tags `TC-10.4`, `TC-2.1`, `TC-10.7`, `TC-5.x` exist in legacy suites; mistral slice coverage consumes only the carrier files named in the plan's Verify command; the legacy `TC-10.4` carrier must not satisfy the mistral S7 TC.
- **UC-3-EC2: Split TCs** — none of the retired ids has a `#ui` split row (confirm).
- **UC-3-EC3: Playwright-json provenance** — the `--playwright-json` inputs must carry documented provenance (re-run vs copied) so S1/S6/S7 coverage is not satisfied by a stale or fabricated report; `--release-report` inputs are untouched.
- **UC-3-EC4: Junit regeneration** — always a fresh report (`rm -f` first), never one that still contains deleted tests.
- **UC-3-EC5: Parser-ignored table** — `## Retired TCs` must not be placed under a heading the checker parses, and its header must not collide with `## Assignment` table detection.

### Data Requirements
- **Input**: retired test list, assignment files, QA docs, fresh vitest junit, Playwright JSON.
- **Output**: updated bookkeeping docs; `QA_TC_TOTAL` 89; checker exit 0 per affected slice.
- **Side Effects**: one constant in `tests/tooling/test_tc_assignment_completeness.py`; no change to `scripts/check_tc_coverage.py`.

---

## UC-4: Findings document for T0 unit/static and T1 backend (investigate-only)

**Actor**: Maintainer; architect (root causes)
**Preconditions**: CI run 46424500980 logs available; `tests/` tree and markers readable.
**Trigger**: feature closure requires `docs/plans/ci-first-green_findings.md` (FR-104).
**Related**: FR-104, AC-54, R4; PRD §5 amendment (T0 root cause correction, fifth failing job).

### Primary Flow (Happy Path)
1. Maintainer creates `docs/plans/ci-first-green_findings.md`.
2. **T0 unit section**: root cause is the workflow-level `env: COMPOSE_PROJECT_NAME` (ci.yml:18-20) activating the autouse `_edge_capture` fixture (`tests/fixtures/plugins/edge_collector.py:63`) in a stackless job: 668 teardown errors; each teardown runs `docker compose exec api` 3 times with two 1 s sleeps, 2.17 s each (1447 s / 668); per-directory counts (unit 431, safety 86, tooling 52, mock_app 30, integration 27, providers 26, worker 16); `1 failed, 672 passed, 1085 deselected, 668 errors`, 24 min. The one genuine misclassification `test_settings_separation.py::test_api_and_orchestrator_containers_have_no_foreign_bp_vars` is named separately.
3. **T0 static section**: the C11 scan `1 passed, 1 error` fails from the same cause; T0 static is recorded as the FIFTH failing job.
4. **T1 backend section**: not established; hypotheses H1-H4 ranked with evidence to gather (A3).
5. The findings doc also records: pip-audit evidence (version, flags, strict/editable failure, clean run, seed; UC-1), FR-102 root causes (TC-12.6 = missing `58e14d6`; TC-11.9 = `uv` missing), the classification table, masked downstream failures (npm audit red, TC-A.01 smoke first run; PRD R4), the diff_guards phantom-pass evidence, R2 widening (16 specs), and shallow-clone evidence.
6. `git diff main` is checked to show no change to markers, `-m` expressions, `pyproject.toml` or `timeout-minutes`.

**Postconditions**: user receives a decision, not an unrequested change; R4 stated: after UC-1/UC-2 the run stays red by design until the user decides on T0/T1 follow-ups.

### Alternative Flows
- **UC-4-A1: Root cause only partly provable** — a section separates verified-from-logs from hypothesis and recommends a diagnostic-first step.
- **UC-4-A2: T0 options with a user decision** — the doc presents:
  - **O1**: scope `COMPOSE_PROJECT_NAME` to job level (workflow-level `env` moved to `env` on `t1-backend` and `t1-ui-smoke`); about 6 lines, low risk; fixes T0 static and all 668 errors; changes no marker, selection or timeout.
  - **O2**: move the stack-using test out of the unit-marked module (marker change; user decision).
  - **O3**: make `_edge_capture` attach only when `"stack" in request.fixturenames` (outside NFR-31, medium risk to TC-M.7).
  - Recommendation O1 + O2, O3 later. **O1 is a scope decision for the user** and is NOT implemented; FR-104 stays investigate-only. Each option carries cost and risk.
- **UC-4-A3: T1 backend hypotheses with read-only evidence** — H1 per-test `_edge_capture` docker exec on about 749 stack-attached tests (about 12-25 min overhead); H2 private testcontainers in db/con legs; H3 an unbounded wait/hang in one leg; H4 `make up-test` + `playwright install` time. Evidence to gather: `gh run view 46424500980 --json jobs` step timings; `gh run download 46424500980 -n junit-t1-backend`; locally `make up-test` plus each leg with `--durations=50` and `docker compose exec -T api` latency. Each hypothesis states what supports and what would refute it; none is asserted as fact.

### Error Flows
- **UC-4-E1: Scope creep** — Maintainer scopes the env var (O1), fixes markers or bumps a timeout to make jobs pass. Rejected (FR-104/AC-54); the diff check fails.
- **UC-4-E2: Single or unrated option** — fewer than two options per job, or no cost/risk -> AC-54 not met.
- **UC-4-E3: Missing log evidence** — if logs are unavailable, the doc says so rather than fabricating counts.
- **UC-4-E4: Stale root cause repeated** — describing the 668 errors as "worker tests needing the stack" (the pre-review claim) is wrong; only the teardown-fixture cause is accepted. Counts that do not sum to 668 across directories are a defect.

### Edge Cases
- **UC-4-EC1: Overlap** — the `_edge_capture` cost also appears in T1 backend (H1, ~749 stack-attached tests); document the shared mechanism without conflating the two jobs (in T0 it errors at teardown; in T1 it is a slowdown).
- **UC-4-EC2: Stale numbers** — counts quoted are from run 46424500980 at f630f1d.
- **UC-4-EC3: Option coupling** — O1 fixes T0 static and T0 unit errors but not the genuine misclassification (needs O2); the doc states this so O1 alone is not oversold.

### Data Requirements
- **Input**: run logs, test tree, `ci.yml`, `edge_collector.py`, markers from the `tc_marker` plugin.
- **Output**: the findings document only.
- **Side Effects**: none.

---

## UC-5: Workflow change is security-reviewed and does not silently weaken any gate

**Actor**: Security gate; Maintainer; CI runner
**Preconditions**: the diff touches `.github/workflows/ci.yml` (sensitive path), `docs/PRD.md` and test files.
**Trigger**: quality gates / security audit on the feature.
**Related**: NFR-32, NFR-33, AC-55, AC-48, AC-52; PRD §5 amendment.

### Primary Flow (Happy Path)
1. Every `uses:` in `ci.yml` is pinned by full 40-character SHA; only actions already present are used; the moved Python/uv steps reuse the identical SHA-pinned `setup-python` line (`6d4fd22b...`) and `pip install uv==0.13.6`. No new action.
2. Top-level `permissions: contents: read` unchanged; no new `permissions` keys; no `pull_request_target`, no new secrets or `${{ secrets.* }}`, no echoed env values.
3. Diff against `main` touches none of `backend/`, `mock_app/`, `frontend/src/`, `infra/`, `config/` (AC-55).
4. Gate-strength audit: each retired test, the pip-audit strictness choice and the dropped byte-freeze appear with justification; no step gets `continue-on-error`, `|| true`, `if: false`, or removal of a test via skip; the pip-audit self-test is present.
5. Commit hygiene: commits use pathspec only; the user's 11 staged files are never committed; `frontend/tests/unit/.claude/` is not committed.
6. Security gate returns pass; CHANGELOG entry written at `/merge-ready` finalization (AC-56).

**Postconditions**: supply-chain surface unchanged or tighter; the reviewer can account for every removed assertion.

### Alternative Flows
- **UC-5-A1: Step move only** — the `t1-ui-smoke` change is a reorder of existing steps (copies removed), so permissions, action SHAs and checkout settings (`fetch-depth`, `persist-credentials`) are unchanged.

### Error Flows
- **UC-5-E1: Unpinned or new action** — `@v4`/`@main` or a new action (e.g. `astral-sh/setup-uv`) -> security gate fails; NFR-32 prevails and the PRD FR-102 "setup-uv" wording is amended to `setup-python` + `pip install uv==0.13.6`.
- **UC-5-E2: Permissions widened** — `contents: write` / `pull-requests: write` -> fail.
- **UC-5-E3: Silent weakening** — a test deleted without classification, `--strict` dropped, `|| true`, an `--ignore-vuln` without justification, a self-test accepting exit 2, or an assertion loosened during re-anchor -> fail at review.
- **UC-5-E4: Secret or personal-path exposure** — manifest or findings doc containing tokens, run-log secrets or absolute personal paths -> remove before commit.
- **UC-5-E5: Index hygiene breach** — a commit sweeps in the user's staged `.claude/settings.json`, `.claude/scratchpad.md.bak`, `.claude/statusline.js` or `.playwright-mcp/*` (e.g. via `git commit -a` or a bare `git commit`) -> reject; recovery is a pathspec commit (`git commit -- <paths>`), and the user's staged entries are NOT unstaged or altered by the pipeline.

### Edge Cases
- **UC-5-EC1: Concurrency group** — `concurrency: ci-${{ github.ref }}` with `cancel-in-progress: true` is unchanged.
- **UC-5-EC2: Local verification limits (R5)** — `ci.yml` cannot be executed locally; evidence = YAML read-through of step order, local pip-audit runs, depth-1 reproduction and the first CI run after the user pushes (out of scope).
- **UC-5-EC3: Sensitive-path docs** — `docs/PRD.md` and `.github/workflows/` change only in intended hunks.
- **UC-5-EC4: Untracked `.claude/` dir** — `frontend/tests/unit/.claude/` stays untracked and unstaged; it must not be added by any glob.

### Data Requirements
- **Input**: `ci.yml` diff, test diff, `git diff main --stat`, `git status`.
- **Output**: audit verdict.
- **Side Effects**: none.

---

## Resolved decisions

Answers from the architecture review ([ci-first-green_architecture_review.md](../plans/ci-first-green_architecture_review.md)) to the former open questions:

- **D-1 Per-test classification** (review table, conditions 3 and 5): RETIRE 6, RE-ANCHOR 8, ENV FIX 1; TC-10.4 frozen-file checks retired; TC-12.6 re-anchored to inline sha256 of the `58e14d6` blobs (root cause absent `58e14d6`); `diff_guards.test.ts` retired as a phantom pass (recommended; fallback is UC-3-A2).
- **D-2 Golden manifest** (UC-2-A1): `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json`, generated by `frontend/tests/tools/gen_mock_freeze_manifest.mjs` from `git cat-file -p 726ed3f:<rel>` only.
- **D-3 Retired-TC bookkeeping** (UC-3): plain removal from Assignment/Report-sources plus a parser-ignored `## Retired TCs` table; NO checker change; the `QA_TC_TOTAL` 91 to 89 edit is the sole tooling edit and depends on adopting the diff_guards retirement.
- **D-4 uv setup** (UC-2 step 4, UC-5-E1): reuse `setup-python` + `pip install uv==0.13.6`, moved before vitest; no `astral-sh/setup-uv` (NFR-32); FR-102 wording amended.
- **D-5 pip-audit mechanism** (UC-1, condition 4): export + `--strict --disable-pip --require-hashes`, any known vulnerability fails, inline seeded self-test requiring exit 1 and `PYSEC-2018-28`. Replaces former options A1/A2/A3.
- **D-6 Masked failures** (condition 2): npm audit stays red (user decision, out of scope); TC-A.01 smoke first-ever CI run needs local `make up-test` evidence.
- **D-7 R2 widened** (condition 7): 16 e2e specs, nightly depth 1, out of scope, no blanket `fetch-depth: 0`.
- **D-8 T0/T1** (UC-4): investigate-only; O1 job-env scoping is a USER DECISION (recommended O1 + O2, O3 later); T1 backend hypotheses H1-H4.
- **D-9 Commit hygiene** (condition 6): pathspec commits only; the user's staged files are not unstaged and not committed.

---

## Summary Counts

| Category | Count | IDs |
|----------|-------|-----|
| Primary flows | 5 | UC-1, UC-2, UC-3, UC-4, UC-5 |
| Alternative flows | 11 | UC-1-A1..A2 (2), UC-2-A1..A3 (3), UC-3-A1..A2 (2), UC-4-A1..A3 (3), UC-5-A1 (1) |
| Error flows | 29 | UC-1-E1..E7 (7), UC-2-E1..E8 (8), UC-3-E1..E5 (5), UC-4-E1..E4 (4), UC-5-E1..E5 (5) |
| Edge cases | 30 | UC-1-EC1..EC6 (6), UC-2-EC1..EC12 (12), UC-3-EC1..EC5 (5), UC-4-EC1..EC3 (3), UC-5-EC1..EC4 (4) |

# ci-first-green: findings for the first complete CI run

Branch `fix/ci-first-green`, feature head 9442d71 (base `main` at f630f1d). PRD section 5 (FR-98 to FR-106, NFR-31 to NFR-37, AC-48 to AC-61, R1 to R7).

**Conventions.** Every count from CI is pinned to run **46424500980** (workflow `CI (T0 + T1 + supply chain)`, push to `main` at **f630f1d**, started 2026-11-30 13:03 UTC). Statements are tagged **[verified]** (read from source, a log, a junit file or a command run for this document), **[inferred]** (follows from verified facts but was not observed directly) or **[hypothesis]**. Local evidence was produced in the main checkout and in depth-1 `file://` scratch clones. `$REPO` is the repository root and `$T` is a scratch directory outside the repo. No evidence file is tracked. CI logs and the downloaded junit artifact were read-only data and were only parsed, never executed.

## 1. Scope and the five failing jobs

[verified] The run is the first complete CI run of the repository (earlier runs were cancelled by the concurrency group). All five jobs failed, for four independent reasons plus one shared cause.

| Job | Conclusion | Duration | Cause | What this feature did |
|---|---|---|---|---|
| Supply chain | failure at the pip-audit step (1 s) | 13 s | `pip-audit` has no `--severity` flag (exit 2) | Fixed (section 2) |
| T1 UI smoke | failure at vitest (50 s) | 68 s | 15 failing tests in 6 files (section 3) | Fixed (sections 3 to 5) |
| T0 unit | failure | 1461 s | `_edge_capture` teardown errors, 668, plus 1 misclassified test (section 9) | Investigated only |
| T0 static | failure at the C11 scan | 15 s | Same `_edge_capture` cause (section 10). This is the **fifth** failing job | Investigated only |
| T1 backend | cancelled at the 60 minute limit | 3638 s | Not a single hang; the legs do not fit in 60 minutes (section 12) | Investigated only |

This feature changes `.github/workflows/ci.yml` (S1, S2), `frontend/tests/**` (S3 to S5b), retirement bookkeeping docs and one constant in `tests/tooling/test_tc_assignment_completeness.py` (S6), and adds this document. Nothing under `backend/`, `mock_app/`, `frontend/src/`, `infra/` or `config/` changed.

## 2. pip-audit (FR-98, FR-105)

**Facts [verified].**
- `uv.lock` pins pip-audit **2.10.1** (`uv run --frozen pip-audit --version` prints 2.10.1). The old `--with pip-audit` overlay was therefore a no-op.
- The old command `uv run --with pip-audit pip-audit --strict --severity high` exits **2** with `pip-audit: error: unrecognized arguments: --severity` (reproduced locally). The gate had never executed. `--severity` does not exist in 2.10.1: `pip-audit --help` contains no mention of severity (0 matches).
- **No severity data exists.** The JSON output of a finding carries only the keys `aliases`, `description`, `fix_versions`, `id`.
- Dropping only `--severity` still fails. Environment-mode `--strict` exits 1 because the workspace member is not on PyPI: `browserpilot: Dependency not found on PyPI and could not be audited`. Adding `--skip-editable` also exits 1 under `--strict`, with `browserpilot: distribution marked as editable`. (The architecture review described both as "Dependency not found"; the message under `--skip-editable` is the editable one. Both exit 1.)

**Why the export is mandatory.** The audit must run over the locked, hashed third-party set only, without the workspace member. `uv export --frozen --no-emit-workspace --all-groups` produces that set: 105 pinned requirements, 571 `--hash=sha256:` entries, 0 editable lines (counted locally). `--disable-pip --require-hashes` makes pip-audit read the file instead of resolving or installing anything.

**Mechanism (committed in afd07e3, three steps in job `supply-chain`).**
1. Export: `uv export --frozen --no-emit-workspace --all-groups -o "$RUNNER_TEMP/audit-req.txt"`. The committed step also refuses to continue if fewer than 50 pins were exported (a fail-closed guard added beyond the plan text, so a truncated file cannot be audited).
2. Gate: `uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$RUNNER_TEMP/audit-req.txt"`. No pipe, no `|| true`, no `continue-on-error`, no `--with pip-audit`.
3. Inline seeded self-test: audits a file seeded with `requests==2.19.1` and a placeholder hash of 64 zeros, and requires **both** exit status 1 **and** `PYSEC-2018-28` in the output, so a crash, a usage error (exit 2) or a missing file cannot pass.

**Strictness change: any known vulnerability now fails the job.** Before, the intent was "fail on high severity or worse". pip-audit 2.10.1 carries no severity for any advisory, and the fail-closed rule (a finding of unknown severity fails) therefore makes every advisory fatal. This is a deliberate tightening, stated in the step name, in the commit message and here (AC-49, R3). A future advisory that is judged acceptable must be added through pip-audit's ignore option with a comment that names the advisory and justifies it; the workflow deliberately contains no such entry today.

**Local evidence, produced from the step text extracted from the committed `ci.yml` (parsed as YAML, run with `RUNNER_TEMP=$T bash -e`).**

| Check | Result |
|---|---|
| Export step | exit 0, "exported 105 pinned requirements" |
| Gate step | exit 0, output `No known vulnerabilities found` |
| Self-test step | exit 0; pip-audit reported 10 known vulnerabilities in `requests 2.19.1`, including `PYSEC-2018-28` (fix 2.20.0), `PYSEC-2023-74`, `PYSEC-2026-1872`, `PYSEC-2026-1873`, `PYSEC-2026-2275` |
| Mutation: pip-audit replaced by `true` | self-test exit 1, "expected exit 1, got 0" |
| Mutation: pip-audit replaced by `false` | exit 1, "output lacks PYSEC-2018-28" |
| Mutation: unknown flag appended | exit 1, "expected exit 1, got 2" |
| Mutation: requirements path pointed at a missing file | exit 1, "output lacks PYSEC-2018-28" |
| `--strict` in environment mode | exit 1 (workspace member not auditable) |
| `--strict --skip-editable` | exit 1 (editable distribution) |

**Recovery path for a real advisory.** The step output names the package, version, advisory id and fix version. Fix by bumping the dependency in `pyproject.toml` and re-locking, or, if the advisory is not applicable, add the advisory id through pip-audit's ignore option with a justification comment. Never weaken `--strict`.

**Masked downstream failure R4(a): npm audit stays red (user decision).** [verified] `npm --prefix frontend audit --audit-level=high` exits 1 locally with **13 vulnerabilities: 2 critical, 2 high, 9 moderate**. The packages named are `postcss <=8.5.22` (via next), `zod <4.6.6` (direct), `tinypool <=2.1.1` and `@vitest/mocker <=4.1.11`. The step never ran in CI before (the job died at pip-audit). Fixing needs dependency or lockfile changes, forbidden by NFR-31, so the supply-chain job **stays red by design** until the user decides. For completeness the steps after it, which were also masked, pass locally: `scripts/check_supply_chain.py` exits 0 ("clean"), its `--self-test` against the bad fixture exits 1 with 7 violations as required, and `uv lock --check` exits 0.

## 3. Per-test classification table (AC-52)

Reconciled from executed junit name sets, not from the architecture review's summary. Sources: depth-1 clone of `main` (f630f1d) run locally (110 tests, 14 failures; TC-11.9 passes locally because uv is installed here, whereas CI had 15 failures, log: `Tests 15 failed | 95 passed (110)`), versus depth-1 clone of the branch head (100 tests, 0 failures). The comm delta of test names is 17 removed and 7 added, reconciled below.

**The 15 formerly failing tests in CI [verified from the CI log].**

| # | File and test | TC | Disposition | Anchor or justification |
|---|---|---|---|---|
| 1 | `color_purity` (b) coral is the only orange-red family | mistral TC-2.5 | RE-ANCHOR (21f6063) | Scans every tracked and untracked-not-ignored file under `frontend/src` via `git ls-files -co`; exit status asserted; planted-violation fixture test added. Token authority (NFR-26) survives |
| 2 | `contrast_matrix` no parallel CSS pipeline | mistral TC-10.5 | RE-ANCHOR (21f6063), title changed from "...introduced by the diff" to "...exists in the working tree" | Scans the tracked and untracked frontend tree; classifier fixture test added |
| 3 | `mock_freeze_guards` TC-7.2 baseline enumerates 15 templates, one style block | mistral TC-7.2 | RE-ANCHOR (3d10cac) | Committed manifest `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` |
| 4 | TC-7.2 every template, style stripped, byte-identical | mistral TC-7.2 | RE-ANCHOR | same manifest |
| 5 | TC-7.2 negative control (planted DOM tweak) | mistral TC-7.2 | RE-ANCHOR | same manifest |
| 6 | TC-7.2 no template added or removed | mistral TC-7.2 | RE-ANCHOR | manifest path set versus directory listing |
| 7 | TC-7.2 the restyle exists | mistral TC-7.2 | RE-ANCHOR | `baseStyleBlockSha256` in the manifest |
| 8 | TC-7.3 file-set is exactly base.html | mistral TC-7.3 | RETIRE (3d10cac) | Feature-scoped base-diff audit; residual gap in section 6 |
| 9 | TC-7.3 every base.html hunk inside the style block | mistral TC-7.3 | RETIRE (3d10cac) | same |
| 10 | `vt_guard` next.config.ts zero diff vs base | mistral TC-10.4 | RETIRE (7fbf27c) | Permanent byte-freeze would block legitimate CSP or dependency changes; section 6 |
| 11 | `vt_guard` package.json zero diff | mistral TC-10.4 | RETIRE (7fbf27c) | same |
| 12 | `vt_guard` SessionProvider.tsx zero diff | mistral TC-10.4 | RETIRE (7fbf27c) | same |
| 13 | `vt_guard` middleware.ts zero diff | mistral TC-10.4 | RETIRE (7fbf27c) | same |
| 14 | `eslint_style_guard` guard test and fixture byte-identical to base | ui-m TC-12.6 | RE-ANCHOR (7fbf27c), retitled "...match the sha256 pinned from the 58e14d6 blobs" | Inline sha256 pins of `eslint_guard.test.ts` and `fixtures/DangerousFixture.tsx`; tamper fixture test added; root cause is the absent 58e14d6, not Python or uv |
| 15 | `gate_commands` make lint exits 0 | mistral TC-11.9 | ENV FIX (7f7276b) | `uv: command not found` at Makefile:30; S2 reorders the job |

Totals: RE-ANCHOR 8 (rows 1 to 7 and 14), RETIRE 6 (rows 8 to 13), ENV FIX 1 (row 15). These equal the architecture review's summary, and here they are derived from the executed set.

**Phantom passes and one self-check (passed in CI while checking nothing, or tested only the deleted code).**

| # | File and test | TC | Disposition |
|---|---|---|---|
| 16 | `mock_freeze_guards` TC-7.3 hunk-parser self-check | mistral TC-7.3 | RETIRE (3d10cac), tests only the deleted parser |
| 17 | TC-7.3 router, verify and testing modules have an empty diff | mistral TC-7.3 | RETIRE (3d10cac), phantom pass |
| 18 | TC-7.3 `tests/mock_app/` has an empty diff | mistral TC-7.3 | RETIRE (3d10cac), phantom pass |
| 19 to 22 | `diff_guards` TC-1.6 (a) to (d) | ui-m TC-1.6 | RETIRE (1c6811d), phantom pass |
| 23, 24 | `diff_guards` TC-10.4 (2 tests) | ui-m TC-10.4 | RETIRE (1c6811d), phantom pass |

**Reconciliation with the executed name delta [verified].** Names present on `main` but absent on the branch: 17 = 15 retired (5 TC-7.3 + 4 vt_guard + 6 diff_guards) + 2 retitled re-anchors (contrast_matrix TC-10.5 and eslint_style_guard TC-12.6). Names present only on the branch: 7 = those 2 retitled tests + 5 new tests (color_purity live-scan fixture, contrast_matrix classifier fixture, eslint tamper fixture, TC-7.2 `freezeViolations` test, TC-7.2 strip-regex test). The five TC-7.2 titles, the color_purity (b) title and the TC-11.9 titles are unchanged. Per-file test counts, main versus branch: vt_guard 26 to 22, mock_freeze_guards 16 to 13, color_purity 6 to 7, contrast_matrix 11 to 12, eslint_style_guard 3 to 4, gate_commands 3 to 3, total 110 to 100 (110 - 15 retired + 5 new = 100). The 22 remaining vt_guard tests are the FR-89 view-transition guard. Kept tests assert at least what they asserted before.

## 4. FR-102 root causes

- **TC-11.9 (`make lint exits 0`)** [verified, CI log]: `/bin/bash: line 1: uv: command not found` then `make: *** [Makefile:30: lint] Error 127`. `make lint` runs `uv run ruff`, `uv run mypy` and `uv run lint-imports` (Makefile lines 29 to 31), and the job ran vitest before `setup-python`, `pip install uv` and `uv sync`. Fix (7f7276b): the three existing steps, same pinned `setup-python` SHA, moved before `setup-node`, `npm ci` and vitest; no new action, no `astral-sh/setup-uv`.
- **TC-12.6 (`eslint_style_guard` byte-identity)** [verified, CI log]: `git show 58e14d6:frontend/tests/unit/eslint_guard.test.ts failed: fatal: invalid object name '58e14d6'`. The cause is the **absent base commit 58e14d6 in a depth-1 clone**, not Python or uv. Reproduced locally in a depth-1 `file://` clone: `git cat-file -e 58e14d6` exits 128.

## 5. Re-anchor provenance (cross-checks recomputed from the full checkout)

The full checkout has both 726ed3f and 58e14d6, so the evidence was recomputed here rather than taken from earlier slice notes.

**Mock-freeze manifest (3d10cac).** The generator `frontend/tests/tools/gen_mock_freeze_manifest.mjs` reads only `git cat-file -p 726ed3f:<path>` and refuses to write anything if the base is absent (run in the depth-1 clone: exit 1 with "git cat-file -p 726ed3f:...templates failed (base commit absent?)", no output file written). Regenerating the manifest in the full checkout is byte-identical to the committed file (`cmp` exit 0). Cross-check, sha256 of the style-stripped text, first 12 hex digits:

| Template | base 726ed3f | worktree | manifest | equal |
|---|---|---|---|---|
| base.html | ed5f86651f41 | ed5f86651f41 | ed5f86651f41 | yes |
| captcha.html | a28042d14919 | a28042d14919 | a28042d14919 | yes |
| customer_detail.html | 011ebb50f9f3 | 011ebb50f9f3 | 011ebb50f9f3 | yes |
| customer_new.html | b50937a79b53 | b50937a79b53 | b50937a79b53 | yes |
| customers.html | 8b8749464dbe | 8b8749464dbe | 8b8749464dbe | yes |
| dashboard.html | 156f49daa43d | 156f49daa43d | 156f49daa43d | yes |
| denied.html | 455c1155c521 | 455c1155c521 | 455c1155c521 | yes |
| invoice_detail.html | 59925471b23b | 59925471b23b | 59925471b23b | yes |
| invoice_new.html | 6067c828377b | 6067c828377b | 6067c828377b | yes |
| invoices.html | bad7664d82be | bad7664d82be | bad7664d82be | yes |
| job_detail.html | 6b38d2fb7d46 | 6b38d2fb7d46 | 6b38d2fb7d46 | yes |
| job_new.html | fbc91b46573d | fbc91b46573d | fbc91b46573d | yes |
| jobs.html | 85af09ca8b40 | 85af09ca8b40 | 85af09ca8b40 | yes |
| login.html | 16d9f3cdd91b | 16d9f3cdd91b | 16d9f3cdd91b | yes |
| mfa.html | 6d24af13b6ad | 6d24af13b6ad | 6d24af13b6ad | yes |

15 of 15 equal. The base style block count is 1 and its sha256 begins 7e3a08a593e1, equal to `baseStyleBlockSha256`. The strip regex is `<style\b[^>]*>[\s\S]*?<\/style>` with flags `gi`; the test asserts its own regex source equals the manifest's. S3's reconciled failing sets per plant, recorded in the scratchpad at S3: (a) a DOM tweak in a template fails {byte-identity}; (b) a deleted template fails {byte-identity, listing, TC-7.7 15-template scan}; (c) an extra template fails {listing, TC-7.7 scan}; (d) a second style block fails {single-style-block, byte-identity, TC-7.7 one-style-block}; manifest mutations: regex change fails {strip-regex test}, sha flip fails {byte-identity}.

**TC-12.6 constants (7fbf27c).** sha256 of the 58e14d6 blobs, recomputed with `git cat-file -p 58e14d6:<path> | shasum -a 256` and compared with the working tree:
- `frontend/tests/unit/eslint_guard.test.ts`: `0c055a17577844c39a1d7a9e42cf005c3008a2a65a35339e4e4b20da74bd47ff` (blob and worktree equal, equal to the inline constant)
- `frontend/tests/unit/fixtures/DangerousFixture.tsx`: `cdce2082edf25981cefb013da4880f15331061ef176592ad5c4f804b4195e5f8` (blob and worktree equal, equal to the inline constant)

## 6. Accepted residual gaps (R6, NFR-33)

- **TC-7.3 retirement.** `mock_app/ui/*.py` routers (and verify and testing modules) and `tests/mock_app/` are **no longer diff-guarded** against the 726ed3f base. Mitigations: TC-7.7 (one style block, no stylesheet links, no unscoped hiding), the TC-7.2 manifest (all 15 templates' DOM frozen outside the style block), the mock_app behavior suite, and sensitive-path triage (`mock_app/src/mock_app/verify/**`, `mock_app/src/mock_app/testing/**` and `mock_app/alembic/**` are declared sensitive in `.claude/rules/security.md`).
- **Dropped byte-freeze** of `frontend/src/middleware.ts`, `frontend/next.config.ts`, `frontend/package.json` and `frontend/src/components/SessionProvider.tsx` (vt_guard rows 10 to 13). The rule was "mistral S7 must not touch these"; a permanent freeze would block legitimate CSP and dependency changes. Mitigations: sensitive-path triage (middleware.ts and next.config.ts are declared sensitive), the supply-chain gates, and the session e2e specs. The FR-89 guard itself survives in the 22 remaining vt_guard tests.
- **Lasting invariant per retired TC (cfg-3.18).** TC-7.3 file-set and hunk audits: the lasting invariant (frozen DOM) survives in TC-7.2; the "only the style block changed in this feature" claim does not survive, by design. TC-7.3 router and tests/mock_app diffs: no guard remains (gap above). vt_guard frozen files: no byte-freeze remains (gap above). diff_guards TC-1.6 (a) hex/rgb/hsl colors outside tokens.css: survives in color_purity and contrast_matrix whole-tree scans; (b) inline style: survives in the ESLint `style` ban and vt_guard; (c) module-wiring files and (d) dependency manifests unchanged: no guard remains (feature-scoped); TC-10.4 test/QA churn and lockfile checks: feature-scoped, no guard remains. TC-11.4 and TC-11.6 (mistral): carrier retired earlier (below).
- **diff_guards phantom-pass evidence [verified, recomputed here].** In the **full checkout**, `git diff 58e14d6` exits **0** with 1,956,756 bytes of stdout. In a **depth-1 `file://` clone**, `git diff 58e14d6` exits **128** with **0 bytes** of stdout (`fatal: ambiguous argument '58e14d6': unknown revision`). The pre-retirement `diff_guards.test.ts` (from 1c6811d^) copied into the depth-1 clone ran **6 of 6 passing** (vitest exit 0) while the underlying git command failed, because its `git()` helper ignores the exit status. This is the phantom pass.
- **F-1: mistral TC-11.4 and TC-11.6 bookkeeping gap.** Commit 914a31e retired `scope_guard.test.ts` but left the two TCs owned by mistral S8 with no carrier, so mistral S8 coverage could not pass. S6 (9442d71) records them in the mistral `## Retired TCs` table as "recorded by ci-first-green". Bookkeeping only; no gate was weakened because the test was already gone.
- **Accepted stale comments.** `tests/tooling/test_tc_assignment_completeness.py` still contains the historical comment text "90/90" (near line 11) and "Total: 91 TCs" (near line 114, the QA-doc quote). They are left as-is: AC-60 and NFR-31 permit exactly one comment-plus-constant hunk in that file (`QA_TC_TOTAL` 91 to 89 with its comment). Known-stale historical text, not a defect.
- **cfg-3.23 deviation.** S6's junit check narrows to the retired-test markers (`frozen files`, `diff_guards`, `TC-7.3`) instead of a broader grep. Deliberate and recorded.

## 7. Shallow-clone reproduction evidence (NFR-35, AC-50)

Commands (one per step, no chained `cd`): `git clone -q --depth 1 --branch fix/ci-first-green "file://$REPO" "$T/sh"`, then `uv --directory "$T/sh" sync --frozen`, `npm --prefix "$T/sh/frontend" ci --no-audit --no-fund`, `npm --prefix "$T/sh/frontend" test -- --reporter=junit --outputFile="$T/junit-shallow.xml"`.
- `git rev-list --count HEAD` = 1; HEAD = 9442d71; `git cat-file -e 726ed3f` and `git cat-file -e 58e14d6` both exit 128 (absent). Both base SHAs are absent, so the reproduction is real.
- Vitest exit **0**: **100 tests, 0 failures, 0 errors, 0 skipped**; `grep -c 'failures="0"'` gives 13 (per-file suites); `grep -ciE 'bad object|unknown revision|fatal: '` over the junit gives 0.
- TC-11.9 `make lint exits 0`: 5.19 s (limit 600 s). typecheck 4.71 s, build 26.56 s. Whole run 44.7 s.
- Fail-closed shims, run in the clone: with a `uv` that exits 127, `gate_commands -t "make lint"` fails (exit 1). With a `git` that exits **128**, color_purity TC-2.5(b), contrast_matrix TC-10.5 and two vt_guard git-dependent tests fail (4 failures). With a `git` that exits **0 with empty output**, color_purity TC-2.5(b) and contrast_matrix TC-10.5 fail (the scans require a non-empty file list and an anchor file); the vt_guard tests that read `git status --porcelain` and `git diff HEAD --exit-code` legitimately accept exit 0 with empty output as "clean", so they pass. No scan passes on empty output.
- AC-50 final grep: `726ed3f` and `58e14d6` appear under `frontend/tests/unit` only in comments, the manifest filename constant, the unchanged `[TC-7.2]` describe/test titles (junit-name carriers), the retitled TC-12.6 title, and one comment in `mistral_manifest.test.ts`. `grep -nE 'spawnSync|execFileSync|execSync'` over `mock_freeze_guards.test.ts` and `eslint_style_guard.test.ts` gives no hits, and a script over every `spawnSync("git"` argument list in `frontend/tests/unit/*.ts` found 2 literal lists (both `ls-files`) and no historic SHA in any argument list; the vt_guard helper's two call sites use `status` and `diff HEAD`.
- Executed-name delta against a depth-1 clone of `main`: see section 3 (17 removed = 15 retired + 2 retitled; 7 added).

## 8. TC-A.01 local smoke evidence (R4b)

Once vitest passes, the TC-A.01 smoke in `t1-ui-smoke` runs in CI for the first time ever. Local evidence: `COMPOSE_PROJECT_NAME=bp-s7-1796062444 make up-test` (99 s, cache warm), `uv run playwright install chromium`, then `COMPOSE_PROJECT_NAME=bp-s7-1796062444 uv run pytest -m e2e tests/e2e/test_acceptance.py::test_a01_new_run_full_chain_succeeds --junitxml="$T/junit-a01.xml"` gave **1 passed in 23.44 s, exit 0**. Project name `bp-s7-1796062444`. A CI failure of this step would be a masked failure; the local pass is evidence, not a guarantee (a CI runner differs, see section 12 for the observed CI-only failure in another suite).

## 9. T0 unit

**Corrected root cause [verified].** The workflow-level `env: COMPOSE_PROJECT_NAME: bp-ci-${{ github.run_id }}-${{ github.run_attempt }}` (ci.yml lines 18 to 20, unchanged by this feature) applies to every job. It activates the autouse fixture `_edge_capture` (`tests/fixtures/plugins/edge_collector.py`, call at line 63) in jobs that have no compose stack: the fixture returns early only when `COMPOSE_PROJECT_NAME` is unset. Each teardown then runs `docker compose exec api` through `_sqlx_run`, up to 3 attempts with two 1 s sleeps, and fails with `RuntimeError: sqlx exec failed (1): service "api" is not running`. The CI log shows that exact line 668 times and `edge_collector.py:63` 668 times.

**Result [verified, CI log]:** `1 failed, 672 passed, 1085 deselected, 2 warnings, 668 errors in 1447.14s (0:24:07)`.

**Errors by directory [verified, counted from the log's summary lines].**

| Directory | Teardown errors |
|---|---|
| tests/unit | 431 |
| tests/safety | 86 |
| tests/tooling | 52 |
| tests/mock_app | 30 |
| tests/integration | 27 |
| tests/providers | 26 |
| tests/worker | 16 |
| **Total** | **668** (431+86+52+30+27+26+16) |

(The log shows 87 safety lines: 86 teardown errors plus the 1 genuine failure below.)

**Timing arithmetic.** 1447 s / 668 is about **2.17 s** per erroring test, consistent with 3 `docker compose exec` attempts and two 1 s sleeps per teardown. [inferred] That the 24 minutes is almost entirely this teardown cost; the passing tests themselves are fast.

**The one genuine misclassification (stated separately from the 668).** `tests/safety/test_settings_separation.py::test_api_and_orchestrator_containers_have_no_foreign_bp_vars` is the 1 failed test (log: `RuntimeError: docker compose exec -T api env failed (1): service "api" is not running`). The module carries a module-level `pytest.mark.unit`, while this test uses the `stack` fixture and runs `docker compose exec` (it is also marked `sec` and TC-16.10). It cannot pass in a stackless job. Verified locally: with `COMPOSE_PROJECT_NAME` unset, running it alone still errors (`COMPOSE_PROJECT_NAME is not set; refusing to touch any compose project`), and `env -u COMPOSE_PROJECT_NAME uv run pytest -m unit tests --collect-only -q` selects **673** tests (672 passed + 1 failed), so these are the same set.

**Superseded claim.** An earlier reading attributed the errors to "worker tests needing the stack". That is **superseded and wrong as a root cause**: the 16 `tests/worker` errors are 16 of the 668, the same teardown mechanism as every other directory.

## 10. T0 static (fifth failing job)

[verified, CI log] The C11 string-built-SQL scan (`tests/safety/test_import_boundaries.py::test_no_string_built_sql_in_db_and_migrations`) ends `1 passed, 2 warnings, 1 error in 2.45s` (the `1 passed, 1 error` shape): the test passes and its **teardown** errors with the same `_edge_capture` cause. The preceding `make lint` step passed. The steps after the C11 scan (setup-node, npm ci, ESLint, TypeScript) were skipped and are therefore masked; run locally they pass (`npm --prefix frontend run lint` exit 0, `npm --prefix frontend run typecheck` exit 0).

## 11. T0 options (investigate-only; nothing below is implemented)

| Option | What it changes | Fixes | Cost | Risk |
|---|---|---|---|---|
| **O1** job-level env scoping | Move `COMPOSE_PROJECT_NAME` from workflow-level to job-level `env:` on `t1-backend` and `t1-ui-smoke` (the jobs that own a stack) | T0 static and all 668 teardown errors and about 24 minutes of T0 time. **Does not fix the misclassified test** (it still errors without a stack; section 9) | About 6 lines in `ci.yml`, no marker, selection or timeout change | Low. Any step in a job without the variable that implicitly relied on it would change; none is known. `.github/workflows/` is a sensitive path (security audit) |
| **O2** move the stack test out of the unit-marked module | Give `test_api_and_orchestrator_containers_have_no_foreign_bp_vars` its own module or non-`unit` marking so it is selected only by `sec` | The 1 genuine failure | A few lines in one test file | Low to medium. It is a marker change, so it is a **user decision** (FR-104, NFR-31); TC-16.10 ownership must stay collected |
| **O3** attach `_edge_capture` only when `stack` is requested | In `edge_collector.py`, skip the fixture unless `"stack" in request.fixturenames` | The 668 errors at the source, independent of workflow env | Small code change in a test plugin | Medium. Outside NFR-31, and it could change which tests contribute edges to the TC-M.7 transition-edge coverage report |

**Recommendation:** O1 plus O2, then consider O3 later. O1 alone leaves T0 unit red on 1 failed test. **O1 is a USER scope decision and is NOT implemented here**: `git diff main` shows no `COMPOSE_PROJECT_NAME` hunk in `ci.yml`.

## 12. T1 backend

**Root cause: not established as a single defect. What is established is that the three legs do not fit in the 60-minute job limit.** [verified] means read from the run's job API, the CI log, the downloaded junit artifact (`junit-t1-backend`, containing `junit-t1-dbcon.xml` and `junit-t1-int.xml`, no SEC junit because that leg never started), or run locally.

**CI step timings, run 46424500980 [verified, `gh run view --json jobs`].**

| Step | Duration | Outcome |
|---|---|---|
| checkout, setup-python, pip install uv, uv sync | about 3 s | success |
| `playwright install chromium` | 7 s | success |
| Bring up the test stack (`make up-test`) | 157 s | success |
| DB + CON legs | 569 s (junit: 393 tests, 563 s) | success, 393 passed |
| INT core leg | 2874 s | **cancelled** (job timeout, 13:03:28 + 60 min = 14:03:28) |
| SEC fast leg | 0 s | **skipped** |
| Tear down the stack | 22 s | success |
| Job total | 3638 s | cancelled |

**Local per-leg timings on one stack (`bp-s7-1796062444`), each exactly as `ci.yml` runs it plus `--durations=50`, all green.**

| Leg | Tests | Local wall time | CI |
|---|---|---|---|
| `make up-test` | n/a | 99 s (warm cache) | 157 s |
| `-m "db or con" tests` | 393 | **546 s** (9:06) | 563 s |
| `-m int tests/integration/core` | 143 | **1910 s** (31:49), median 14.0 s per test | at least 2889 s, median 23.2 s per test, not finished |
| `-m sec tests/safety` | 213 | **1772 s** (29:32) | never started |
| Sum of the three legs | 749 | 4228 s (70.5 min); with `up-test` 72.1 min | |

749 = 393 + 143 + 213, matching the collect-only counts (`393/1758`, `143/156`, `213/381`).

**The INT core leg in CI was not hung [verified from the junit and log].** The partial junit (written at cancellation) holds 143 distinct tests, equal to the collected count, in 2889 s of test time, with steady progress: the CI log shows a new file finishing every few minutes (13:18 `test_agent_loop_finish` through 14:02 `test_temp_object_hijack`), and the last file, `test_verifier_checks`, was in progress at the cancellation. 113 of 144 recorded cases took 10 s or more, and the longest single case was 60.3 s. [inferred] The leg was about 97 percent complete when the limit hit; the failure plus errors in the last three records (`Connection refused`, `service "api" is not running`, `service "frontend" is not running`) coincide with the cancellation window and are most likely cancellation artifacts. Locally the same 143 tests passed.

**One genuine CI-only failure [verified, CI junit].** `test_off_origin_redirect` (2 tests) errored at setup at 13:39 with `RuntimeError: wfx worker did not start` after a 60 s wait (`tests/fixtures/plugins/worker_harness.py:139`). Locally both tests pass in 3.4 s. **Cause not established** (environment-dependent worker harness start on the runner). It is separate from the timeout and would keep T1 backend red after any timeout fix.

**Hypotheses.**

| Id | Hypothesis | Supports | Would refute | Status |
|---|---|---|---|---|
| H1 | Per-test `_edge_capture` teardown (a `docker compose exec` per stack-attached test, about 749 tests) adds 12 to 25 minutes | The fixture is autouse and runs for every stack test; teardown entries do appear in the local db/con top-50 durations (29 entries, 0.65 s to 1.94 s) | A per-test cost far below 1 s, or int and sec time dominated by test bodies | **Not supported as the dominant cause.** `docker compose exec -T api true` latency measured at 0.16, 0.11, 0.11, 0.10, 0.09 s (five runs). In the int and sec local top-50 lists every entry is a `call` phase (none are teardown). The 12 to 25 minute prediction would need 1 to 2 s per test, above what was measured. The share of total time is **not isolated**; isolating it needs a run with the fixture disabled |
| H2 | Private testcontainers in the db and con legs slow them | db/con is the first and a stateful leg | db/con finishing well inside the limit | **Refuted as the timeout cause.** db/con completed in 569 s in CI (546 s locally); it costs 9.5 minutes of the budget but did not cause the cancellation |
| H3 | An unbounded wait or hang in one leg | The leg was cancelled at the limit | Steady progress and every test bounded | **Not supported for INT core** (section above). The largest bounded wait seen is the 60 s `wfx worker did not start`. SEC leg never ran in CI, so a hang there is untested, but it ran in 1772 s locally with no test over about 10 s on the top-50 list |
| H4 | `make up-test` plus `playwright install` consume the budget | Sizeable image builds | Measured step times | **Refuted as the cause.** 157 s plus 7 s in CI (99 s locally) |

**Established.** Locally the three legs total 70.5 minutes of test time, above the 60-minute job limit even before CI's slower runner; CI timings are higher (int core at least 1.5 times local, db/con about the same). The 60-minute limit cannot hold db/con (9.5 min) + INT core (48+ min in CI) + SEC fast (30 min locally; CI time unknown, **not established**, a projection of 30 to 45 minutes is [hypothesis]).

**Not established.** The share of H1 in the total; why INT core runs 1.5 times slower on the runner than on the local machine; the SEC leg's CI duration; the cause of the `wfx worker did not start` failure; whether the last three INT records are purely cancellation artifacts.

**Options (all unimplemented; the decision is the user's, FR-104).**

| Option | Cost | Risk |
|---|---|---|
| A. Diagnostic-first: add per-step timing and keep `--durations=50` and the junit upload with `if: always()` (already uploaded) so the next red run explains itself; optionally run one leg with the fixture disabled to measure H1 | Small workflow edit (sensitive path) and one CI run per measurement | Low. It does not turn the job green |
| B. Split the legs into parallel jobs (db/con, INT core, SEC fast), each with its own stack and project name | Medium: three workflow jobs, about 2.5 to 3 minutes of stack bring-up each, roughly 2 to 3 times the CI minutes | Medium. Wall time becomes about the longest leg: INT core about 48 minutes in CI plus bring-up is about 52 of 60 minutes, which is tight, so INT core may need a further split or its own limit. Needs the security audit (sensitive path) |
| C. O3-style fixture scoping (section 11) | Small code change, outside NFR-31 | Medium; the saving is **unknown** until H1 is isolated |
| D. Raise `timeout-minutes` | One line | **Not recommended**: totals of about 72 minutes locally and more on the runner would still be tight, it only hides the budget problem (and H3 style hangs), and it slows feedback |

**Recommendation:** A first, then B (parallel legs), and judge O3 with the numbers A produces. Do not raise the timeout alone.

## 13. Overlap between T0 and T1 backend

The same mechanism, `_edge_capture`, behaves differently in the two jobs and the two are not conflated. In **T0** there is no stack, so every teardown fails after its retries: 668 errors and about 24 minutes (section 9). In **T1 backend** the stack exists, so teardown succeeds and the fixture is only a per-test slowdown (H1, not isolated, apparently minor next to test bodies). O1 fixes T0 and does nothing for T1 backend; the T1 problem is the leg budget (section 12).

## 14. R2 widened: base-commit references in e2e specs

[verified from the PRD and architecture review; not changed here] 16 Playwright e2e specs reference a base commit: `mistral_*` x7, `modernization_*` x8 and `a11y_diff_axe`. The nightly workflow's checkout is depth 1 (nightly was last seen failing; run 46410755329 at 58e14d6 shows its T2 UI job failing after about 30 minutes and its T2 backend job after about 3 h 37 min, not analysed here), so these specs throw loudly rather than phantom-passing. Out of scope. A blanket `fetch-depth: 0` on nightly is **not recommended**; the same retire-or-re-anchor policy as FR-100 and FR-101 applies.

## 15. R4: the run stays red by design

After this feature the CI run stays **red by design** until the user decides. Fixed: supply chain's pip-audit step and the T1 UI vitest job (up to the first run of TC-A.01 in CI). Still red or masked:
- T0 unit and T0 static (O1 / O2 / O3, section 11);
- T1 backend (timeout budget plus the `wfx worker` failure, section 12);
- supply chain on `npm audit` (13 vulnerabilities, user decision, section 2);
- TC-A.01 in `t1-ui-smoke` runs in CI for the first time (section 8).

Open decisions for the user: O1, O2 and O3; the T1 backend option (A, B, C, D); the npm audit dependency upgrades; whether to follow up on the 16 base-commit e2e specs; and when to push, since pushing and merging are out of scope.

## 16. Diff-guard results (AC-54, AC-55, AC-57)

All run against `main` from the feature head, with positive controls where a grep is the check.
- `git diff main --stat -- pyproject.toml tests/fixtures/plugins`: empty.
- `git diff main -U0 -- .github/workflows | grep -nE 'timeout-minutes| -m |pytest\.mark'`: exit 1 (no hits); positive control `+  timeout-minutes: 90` matches (exit 0).
- `git diff main -U0 -- 'tests/**/*.py'` added lines: exactly 2 (the explanatory comment and `QA_TC_TOTAL = 89`).
- `git diff main -U0 -- .github/workflows/ci.yml | grep -c COMPOSE_PROJECT_NAME`: 0. The workflow `env` block is identical to `main` (O1 not implemented).
- `git diff --name-only main...HEAD | grep -E '^(backend/|mock_app/|frontend/src/|infra/|config/)'`: exit 1 (no hits).
- Weakening tokens (`continue-on-error`, `|| true`, `if: false`, `.skip(`, `.todo(`) in added lines of `-- .github frontend/tests tests ':!docs'`: exit 1; positive control on a planted diff matched (exit 0).
- `git diff main --stat -- .github/workflows`: `ci.yml` only (28 insertions, 7 deletions). `docs/PRD.md` hunks: one revision-history row near the top and the new section 5 (lines 611 onward).
- `uses:` set and permissions: unchanged versus `main` (checked in S1 and S2); no new action.
- `git diff main --stat -- CHANGELOG.md`: empty.
- Commit hygiene: each of the seven feature commits touches only its slice's files (afd07e3 and 7f7276b `ci.yml`; 3d10cac the test, manifest and generator; 21f6063 color_purity and contrast_matrix; 7fbf27c vt_guard and eslint_style_guard; 1c6811d the deleted diff_guards test; 9442d71 four bookkeeping docs and the tooling constant; the documentation commit 6588d79 the PRD, use cases, QA, architecture review and plan). `git diff --cached --name-only` equals exactly the 11 user-staged files recorded in the plan; `git ls-files frontend/tests/unit/.claude` is empty and `git log --all` over that path is empty (the directory is untracked).

## 17. CHANGELOG-neutral note

No slice wrote `CHANGELOG.md`. `/merge-ready` Finalization owns the single entry for this feature (AC-56). This findings document changes no behavior.

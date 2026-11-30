# Test Cases: ci-first-green — First green CI run: fix what is fixable, diagnose the rest

> Based on [PRD](../PRD.md) §5 "ci-first-green" (FR-98…FR-106, NFR-31…NFR-37, AC-48…AC-61, R1…R7), [Use Cases](../use-cases/ci-first-green_use_cases.md) (UC-1…UC-5, decisions D-1…D-9), and the [Architecture Review](../plans/ci-first-green_architecture_review.md) (PASS-WITH-CONDITIONS; Conditions 1–7 bind every case below).
> Status: QA plan, written before any ci-first-green test, workflow edit or doc edit exists. The `test-writer` agent implements the vitest/negative-control cases; the `dev` agent carries workflow edits; `doc-updater` carries bookkeeping/findings docs; `verifier` runs the command-evidence cases. A TC is not "done" until its command has been run and the expected result observed (or it is waived under §6).
> Totals: 114 TCs (UC-1: 20, UC-2: 34, UC-3: 24, UC-4: 19, UC-5: 17); tiers T0 20 / T1 42 / T2 52 — detail in §7.
> Authored 2026-11-30. Branch base: `main` at `f630f1d`; failing CI run 46424500980. IDs are stable: never renumber, only append; a retired case keeps its ID and is marked RETIRED.

---

## 0. Conventions

### 0.1 ID scheme and namespace

`TC-<n>.<m>` is test case `m` for use case `UC-n` of `docs/use-cases/ci-first-green_use_cases.md`. **IDs are document-scoped.** This file's `TC-7.2` is not mistral-redesign's `TC-7.2`. Cross-document ids are qualified: `TC-7.2 (mistral)`, `TC-12.6 (ui-m)`, `TC-11.9 (mistral)`. This QA doc has NO assignment file of its own and is NOT parsed by `tests/tooling/test_tc_assignment_completeness.py` (that test parses only `docs/qa/ui-modernization_test_cases.md`); its TCs are verified by the command in the "Test" column and the result is recorded in `docs/plans/ci-first-green_findings.md` or the slice report.

### 0.2 Levels (column "Lvl")

| Lvl | Meaning |
|-----|---------|
| CMD | A shell command (or short command sequence) with an asserted exit status and/or output. No product UI is involved. |
| VITEST | A vitest test under `frontend/tests/unit/` (written or edited by `test-writer`) or a vitest run result. |
| NEG | A negative control / planted-violation check: a deliberate violation is introduced in a scratch location (scratch worktree or reverted edit), the check must FAIL, then the revert must be green. Discriminating: a check that stays green under its plant is a gate-erosion defect (R1, AC-59). |
| PYTEST | `uv run pytest` on `tests/tooling/` (only `test_tc_assignment_completeness.py`; no new pytest file is created by this feature). |
| DOC | A content check of a Markdown deliverable (grep/read-through of required strings and structure). |
| REVIEW | Read-through or gate verdict by a reviewing agent (security-auditor, code-reviewer, verifier). |

### 0.3 Row layout

`| TC | UC | Test (exact verification command / steps) | Expected result | Lvl | Tier | Marker | Slice / Owner | Refs |`

- **Tier** (this feature has no product tiers; tiers follow MVP §1.3 intent): **T0** = slice-local, runs at the slice's own Verify step (<3 min); **T1** = pre-merge reproduction or negative control, depth-1 clone or scratch worktree; **T2** = `/merge-ready` gate-time check (diff vs `main`, security gate, coverage re-runs, doc review).
- **Marker** = pytest/vitest classification. These cases are mostly `none` (command-verified, no pytest marker). `vitest` = a test inside `frontend/tests/unit/`. `pytest:tooling` = `tests/tooling/test_tc_assignment_completeness.py`. **No pytest marker, `-m` expression or `pyproject.toml` change is made by this feature (AC-54); no case adds a marker.**
- **Slice / Owner** names the plan slice (architecture review: S1 pip-audit gate; S2 `t1-ui-smoke` reorder; S3 TC-7.2 manifest + TC-7.3 retire; S4 TC-2.5(b)/TC-10.5 re-anchors; S5 vt_guard retire + TC-12.6 re-anchor; S5b diff_guards retire; S6 bookkeeping + coverage re-runs; S7 findings + depth-1 reproduction + local A.01) and the owner type that carries the case (`dev`, `test-writer`, `doc-updater`, `verifier`, `security-auditor`, `code-reviewer`).

### 0.4 Variables used in commands

- `$REPO` = repository root (`git rev-parse --show-toplevel`).
- `$T` = a scratch directory from `mktemp -d` (never inside the repo); `$SHALLOW="$T/shallow"`.
- Depth-1 reproduction recipe (NFR-35): `git clone --depth 1 file://$REPO "$SHALLOW"` (a plain path ignores `--depth`, so `file://` is mandatory). The clone contains only COMMITTED state, so reproduction cases run after the relevant slice commits, never against uncommitted edits.
- `make`/stack cases export `COMPOSE_PROJECT_NAME=bp-cfg-$(date +%s); trap 'make down' EXIT` first (plan decision D-4).
- pip-audit local equivalents of the CI steps: `uv export --frozen --no-emit-workspace --all-groups -o "$T/audit-req.txt"` then `uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$T/audit-req.txt"`.
- Seed file: `printf 'requests==2.19.1 --hash=sha256:%064d\n' 0 > "$T/seed-req.txt"`.

### 0.5 Assertions discipline

Assert on exit statuses (always captured explicitly, never inferred from empty output), file contents, `ci.yml` structure, junit XML and git object state — never on log prose alone. Fail-closed rule (NFR-37): no check in this document may pass on empty, missing or errored input; every grep-for-absence case is paired with a positive control (the same grep run against a planted token must hit) so an empty/typo'd grep cannot satisfy it.

### 0.6 Retired/re-anchored test register (keyed by ids and files; NO numeric test count is derived from the architecture review)

Counts in the review (“RETIRE 6”) do not reconcile with its 13-row retire/re-anchor table, so every case below identifies tests by TC id and file, and the findings doc table is the authoritative per-test record.

| TC id | File | Disposition | Cases |
|-------|------|-------------|-------|
| TC-2.5(b) (mistral) | `frontend/tests/unit/color_purity.test.ts` | RE-ANCHOR (working-tree scan) | 2.10, 2.13 |
| TC-10.5 (mistral) | `frontend/tests/unit/contrast_matrix.test.ts` | RE-ANCHOR (working-tree scan, synthetic-list check) | 2.10, 2.14 |
| TC-7.2 (mistral) | `frontend/tests/unit/mock_freeze_guards.test.ts` | RE-ANCHOR (manifest) | 2.7, 2.8, 2.9, 2.15 |
| TC-7.3 (mistral) | `frontend/tests/unit/mock_freeze_guards.test.ts` | RETIRE (file-set, hunk, mock_app-diff, router-diff, hunk-parser tests) | 2.2, 3.1, 3.3 |
| TC-10.4 (mistral) frozen-file leg | `frontend/tests/unit/vt_guard.test.ts` | RETIRE frozen-file tests only; other TC-10.4 tests survive | 2.2, 2.29, 3.13 |
| TC-12.6 (ui-m) | `frontend/tests/unit/eslint_style_guard.test.ts` | RE-ANCHOR (inline sha256 constants) | 2.11, 2.16, 2.19 |
| TC-11.9 (mistral) | `frontend/tests/unit/gate_commands.test.ts` | ENV FIX (job step order, no test edit) | 2.4, 2.18 |
| TC-1.6, TC-10.4 (ui-m) | `frontend/tests/unit/diff_guards.test.ts` | RETIRE (file deleted; phantom-pass) | 2.2, 2.22, 3.5 |

---

## 1. Test Strategy

1. **Reproduce where the defect lives.** Local 110/110 hid the defect (NFR-35). Every vitest-facing case is demonstrated in a `file://` depth-1 clone, with `git cat-file -e 726ed3f` and `git cat-file -e 58e14d6` proven to fail there so the reproduction is real.
2. **Every re-anchor and every gate has a discriminating negative.** Planted `#e8590c`, a planted `postcss.config.mjs`/`tailwind.config.*`, a planted DOM tweak outside `<style>` in a mock template, a tampered `DangerousFixture.tsx`, a git shim that exits 128, a seed that exits 0, a seed that exits 2, a duplicate-owned TC, a stale `QA_TC_TOTAL` (FR-106, UC-1-E1/E2, UC-2-E2, UC-3-E1…E5).
3. **Fail closed.** Exit status asserted everywhere; a self-test needs exit 1 AND `PYSEC-2018-28`; a depth-1 run shows no test passing on empty git output (AC-59).
4. **Static workflow checks are structural, not textual.** `ci.yml` is read as parsed YAML (job → steps order) rather than by line number; grep checks are paired with positive controls (§0.5).
5. **Bookkeeping is verified by the checker, not by eye.** `scripts/check_tc_coverage.py` (unchanged) and `test_tc_assignment_completeness.py` (one constant changed) are the arbiters; both are also run against scratch copies that are deliberately wrong to prove they would fail.
6. **Investigate-only means no behavior diff.** Findings cases are DOC checks plus `git diff main` guards proving no marker, `-m`, `pyproject.toml`, `timeout-minutes` or `COMPOSE_PROJECT_NAME` env change.
7. **No re-litigating rulings.** D-1…D-9 and Conditions 1–7 are applied as written (O1 is NOT implemented; npm audit stays red; `fetch-depth` is not changed; no `astral-sh/setup-uv`).

---

## 2. Inherited constraints and what must stay green

| Inherited | Why | Proven by |
|-----------|-----|-----------|
| Every vitest test NOT in the register of §0.6 (e.g. mistral TC-7.7, TC-2.6, TC-10.2, the other TC-10.4 view-transition tests, `eslint_guard.test.ts`, `token_parity.test.ts`) | NFR-33: no silent weakening | 2.21, 2.29 |
| `make lint` (ruff, mypy, lint-imports) | TC-11.9 (mistral) runs it inside vitest | 2.4, 2.18 |
| `scripts/check_tc_coverage.py` exit semantics 0/1/2/3 | unchanged tool; arbiter of FR-103 | 3.2, 3.15…3.17 |
| `.github/workflows/nightly.yml` and `fetch-depth` | out of scope (R2, D-7) | 2.31 |

---

## 3. Use-Case Test Cases

### 3.1 UC-1 pip-audit gate runs for real and fails closed

| TC | UC | Test (command / steps) | Expected result | Lvl | Tier | Marker | Slice / Owner | Refs |
|----|----|------------------------|-----------------|-----|------|--------|---------------|------|
| 1.1 | UC-1 | Export step locally: `uv export --frozen --no-emit-workspace --all-groups -o "$T/audit-req.txt"; echo $?`; then `grep -cE '^[A-Za-z0-9_.-]+==' "$T/audit-req.txt"` and `grep -c -e '--hash=sha256:' "$T/audit-req.txt"`; `grep -ciE '^-e ' "$T/audit-req.txt"` | export exit 0; 105 pinned requirements, each carrying a `--hash=sha256:` entry; zero editable/workspace-member lines | CMD | T0 | none | S1 / verifier | FR-98(a), AC-48 |
| 1.2 | UC-1 | Clean audit: run the audit command of §0.4 on the file from 1.1; capture `status=$?` and output | `status == 0`; output contains `No known vulnerabilities found`; duration on the order of seconds | CMD | T0 | none | S1 / verifier | FR-98(b), AC-48 |
| 1.3 | UC-1 | Seeded self-test locally: run the same audit flags on `"$T/seed-req.txt"`; capture `status` and output | `status == 1` AND output contains `PYSEC-2018-28` | CMD | T0 | none | S1 / verifier | FR-105, AC-48 |
| 1.4 | UC-1 | Parse `ci.yml` (job `supply-chain`): locate export step and audit step | Export step precedes audit step; audit step command contains `--strict`, `--disable-pip`, `--require-hashes`, `--progress-spinner off`, `--requirement "$RUNNER_TEMP/audit-req.txt"` and is invoked as `uv run --frozen pip-audit`; self-test step exists in the same job, after or independent of the audit step, and uses a seed containing `requests==2.19.1` and 64 zeros | REVIEW | T0 | none | S1 / dev | FR-98, FR-105 |
| 1.5 | UC-1 | Strictness statement: `grep -n -i 'any known vuln' .github/workflows/ci.yml`; `git log -1 --format=%B <S1 commit>`; `grep -n -i -e 'any known vulnerab' docs/plans/ci-first-green_findings.md` | Step `name:` states the "any known vulnerability fails" change; commit message states it; findings doc states it and the reason (2.10.1 carries no severity, fail-closed) | DOC | T2 | none | S1+S7 / doc-updater | AC-49, NFR-33, R3 |
| 1.6 | UC-1 | Findings records tool facts: `grep -n -e '2.10.1' -e 'severity' docs/plans/ci-first-green_findings.md` | Names pip-audit 2.10.1, states it has no severity data in any service, and that `--severity high` does not exist (original `unrecognized arguments: --severity` failure) | DOC | T2 | none | S7 / doc-updater | FR-98, FR-104 |
| 1.7 | UC-1-A1 / UC-1-EC6 | `grep -n -e '--ignore-vuln' .github/workflows/ci.yml`; for each hit read the preceding line | Currently zero hits. If any hit exists it carries an adjacent justification comment naming the advisory id; it is never a global filter, `--severity` guess or `\|\| true`. Positive control: a scratch copy with an unjustified `--ignore-vuln X` is flagged by the same inspection | NEG | T1 | none | S1 / security-auditor | UC-1-A1, UC-1-EC6, UC-5-E3 |
| 1.8 | UC-1-A2 | Findings doc local-evidence section | Contains recorded exit 0 on the clean lock and exit 1 + `PYSEC-2018-28` on the seed with the commands used (matches 1.2/1.3) | DOC | T2 | none | S1+S7 / doc-updater | AC-48 |
| 1.9 | UC-1-E1 | Mutate the self-test assertion logic in a scratch copy of the step script: (a) replace the audit call with `true` (exit 0); (b) replace with a command printing nothing and exiting 1; run the step's assertion block each time | (a) step exits non-zero with a message naming the failed exit-status assertion; (b) step exits non-zero naming the missing advisory id; the real step (unmutated) exits 0 | NEG | T1 | none | S1 / verifier | UC-1-E1, NFR-37 |
| 1.10 | UC-1-E2 | Feed the self-test block (a) a command exiting 2 (e.g. audit with a bogus flag `--no-such-flag`), (b) a nonexistent requirements path (exit 1, no advisory id) | Both cases make the self-test FAIL (exit 2 cannot satisfy; exit 1 without `PYSEC-2018-28` cannot satisfy); the job would fail loudly | NEG | T1 | none | S1 / verifier | UC-1-E2, NFR-37 |
| 1.11 | UC-1-E3 | `grep -nE -e '--severity' -e 'continue-on-error' -e 'with pip-audit' -e '\|\| true' .github/workflows/ci.yml` restricted to the `supply-chain` job; positive control: same grep on `printf 'run: pip-audit --severity high \|\| true\n'` | Real file: zero hits within the pip-audit/export/self-test steps (grep exit 1); positive control hits (exit 0) | CMD | T0 | none | S1 / verifier | UC-1-E3, AC-48 |
| 1.12 | UC-1-E4 | Evidence of why export is mandatory: in a synced env run `uv run --frozen pip-audit --strict --progress-spinner off; echo $?` and `... --strict --skip-editable ...; echo $?`; `grep -n -i -e 'editable' -e 'Dependency not found' docs/plans/ci-first-green_findings.md` | Both environment-mode runs exit 1 (`Dependency not found on PyPI` for editable workspace members); findings doc records this as the reason for the export + `-r` shape; the final `ci.yml` does NOT audit the environment directly | CMD | T1 | none | S1+S7 / verifier | UC-1-E4 |
| 1.13 | UC-1-E5 | Simulate unreachable vulnerability service: `HTTPS_PROXY=http://127.0.0.1:9 uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$T/audit-req.txt"; echo $?` | Non-zero exit (never 0 on "could not check"); step design has no masking idiom (see 1.11, 1.18) so the job fails; recovery is rerun | NEG | T1 | none | S1 / verifier | UC-1-E5, NFR-37 |
| 1.14 | UC-1-E6 | Real vulnerability in the lock fails regardless of severity: the seed run (1.3) already fails with advisories of unknown severity; additionally inspect the step for absence of any severity/score filter | Audit step has no severity filter; any advisory yields exit 1; findings doc names recovery (bump dependency in a separate change, or 1.7 exception with justification) | CMD | T1 | none | S1 / verifier | UC-1-E6, AC-48 |
| 1.15 | UC-1-E7 | `git diff main -U0 -- .github/workflows/ci.yml` and inspect hunks; `grep -n -i 'npm audit' .github/workflows/ci.yml`; `npm --prefix frontend audit --audit-level=high; echo $?` (informational); `grep -n -i -e 'npm audit' -e 'masked' docs/plans/ci-first-green_findings.md` | No hunk touches or weakens the `npm audit --audit-level=high` step (no `continue-on-error`); local npm audit exits 1 (13 vulnerabilities: 2 critical, 2 high, 9 moderate); findings doc names npm audit staying red as a known masked failure and a user decision outside NFR-31; no dependency or lockfile diff | CMD | T2 | none | S1+S7 / verifier | UC-1-E7, R4, D-6, NFR-31 |
| 1.16 | UC-1-EC1 | Read the audit step `name:` and findings strictness paragraph | States that low/medium findings fail like any other (no severity filtering exists) | DOC | T2 | none | S1 / doc-updater | UC-1-EC1, AC-49 |
| 1.17 | UC-1-EC2 | `grep -n 'pip-audit' .github/workflows/ci.yml`; `uv run --frozen pip-audit --version` | No `--with pip-audit`; version printed is `2.10.1` (from `uv.lock`); `git diff main -- uv.lock` is empty | CMD | T0 | none | S1 / verifier | UC-1-EC2, EC5 |
| 1.18 | UC-1-EC3 | Inspect the audit and self-test steps' shell for masking: audit step is a single command not piped into `tee`/`grep`/`head`; if the self-test captures output it uses explicit `status=$?` (or `set -o pipefail`) and asserts on `$status`, not on output emptiness | Tool exit status is authoritative; no `\| tee`/`\| grep` can swallow a non-zero exit in the audit step; positive control: scratch step `pip-audit ... \| tee out` without pipefail is flagged | NEG | T1 | none | S1 / security-auditor | UC-1-EC3, NFR-37 |
| 1.19 | UC-1-EC4 | Zero-hash seed does not download or install: `uv pip list --format=freeze > "$T/before.txt"`; run the seeded audit (1.3); `uv pip list --format=freeze > "$T/after.txt"`; `diff "$T/before.txt" "$T/after.txt"; echo $?` | Seed audit exits 1 with `PYSEC-2018-28`; the environment package list is unchanged (diff exit 0); `--disable-pip` prevents any pip invocation | CMD | T1 | none | S1 / verifier | UC-1-EC4 |
| 1.20 | UC-1-EC5 | `grep -n 'RUNNER_TEMP' .github/workflows/ci.yml`; `git ls-files \| grep -i audit-req`; `git status --porcelain -- uv.lock` | Export file path is under `$RUNNER_TEMP`; no `audit-req*` file is tracked; `uv.lock` unchanged (empty porcelain) | CMD | T0 | none | S1 / verifier | UC-1-EC5 |

### 3.2 UC-2 T1 UI vitest passes in a depth-1 clone without losing lasting invariants

| TC | UC | Test (command / steps) | Expected result | Lvl | Tier | Marker | Slice / Owner | Refs |
|----|----|------------------------|-----------------|-----|------|--------|---------------|------|
| 2.1 | UC-2 | Findings doc classification table: for each id/file in §0.6 plus the TC-7.3 phantom-pass tests (mock_app empty diff, router/verify/testing empty diff, hunk-parser self-check) and the `diff_guards.test.ts` tests, assert exactly one of: retired (justification), re-anchored (durable anchor named), env-fixed (cause named) | Every id in §0.6 appears exactly once with one disposition and a justification; no failing test is unclassified; the table is the authoritative per-test record (no count derived from the review summary) | DOC | T2 | none | S7 / doc-updater | AC-52, D-1, FR-99 |
| 2.2 | UC-2 / UC-2-EC4 | In `frontend/tests/unit/`: `ls diff_guards.test.ts; echo $?`; `grep -rnE -e '\.skip\(' -e '\.todo\(' -e 'xit\(' -e 'xdescribe\(' frontend/tests/unit`; grep for the retired test names (TC-7.3 file-set/hunk/mock_app/router tests, the four vt_guard frozen-file names); `git log -1 --format=%B` of each retiring commit; `git diff main --stat -- frontend/tests/unit/scope_guard.test.ts` | `diff_guards.test.ts` absent (ls exit 2); no new `.skip`/`.todo`/stub; retired test names absent; each retiring commit message states why (precedent 914a31e); unused helpers (`git()`, `BASE`) removed so `npm --prefix frontend run lint` and `npx --prefix frontend tsc --noEmit` exit 0 | CMD | T0 | vitest | S3+S5+S5b / test-writer | FR-100, UC-2-EC4, AC-52 |
| 2.3 | UC-2 / UC-2-E1 | `grep -rnE -e '726ed3f' -e '58e14d6' frontend/tests/unit`; inspect every hit; `grep -rnE 'spawnSync\(|execSync\(|execFileSync\(' frontend/tests/unit` and list the git subcommands used | Every SHA hit is a comment/doc string, or lives only in `frontend/tests/tools/gen_mock_freeze_manifest.mjs` / manifest provenance (not under `unit/` test logic); the only git subcommands invoked by unit tests are `status`, `ls-files`, `diff HEAD` (and `cat-file` only in the generator, not a test); no `git show/diff/log <sha>` | CMD | T0 | vitest | S3+S4+S5 / test-writer | AC-50, FR-106 |
| 2.4 | UC-2 / UC-2-E3 | Parse `ci.yml` job `t1-ui-smoke` steps as YAML; compute step indices of: `setup-python`, `pip install uv==0.13.6`, `uv sync --frozen`, `setup-node`, `npm ci`, the vitest step; count occurrences of each of the first three | `setup-python` < `pip install uv` < `uv sync --frozen` < `setup-node` < `npm ci` < vitest; each of the three Python/uv steps occurs exactly once (no later duplicate); `setup-python` uses the same SHA-pinned line (`6d4fd22b…`) as before | CMD | T0 | none | S2 / dev | AC-51, FR-102, UC-2-E3 |
| 2.5 | UC-2 | Depth-1 reproduction after all slice commits: `git clone --depth 1 file://$REPO "$SHALLOW"`; `cd "$SHALLOW"`; `git cat-file -e 726ed3f; echo $?` and `git cat-file -e 58e14d6; echo $?` (both must be non-zero); `pip install uv==0.13.6` (or `uv` on PATH) and `uv sync --frozen`; `npm --prefix frontend ci`; `npm --prefix frontend test; echo $?` | Both `cat-file -e` exit non-zero (reproduction is real); vitest exits 0 with 0 failed; this includes the TC-11.9 `make lint` test | VITEST | T1 | vitest | S7 / verifier | AC-50, NFR-35, FR-99 |
| 2.6 | UC-2 | `git diff main -U0 -- .github/workflows/ci.yml` grep for `timeout-minutes`; read `t1-ui-smoke` `timeout-minutes` | No `timeout-minutes` hunk; `t1-ui-smoke` still `60`; the three moved steps are not duplicated (net cost about zero: moved, not added) | CMD | T2 | none | S2 / verifier | NFR-34, AC-54 |
| 2.7 | UC-2-A1 | Manifest: read `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json`; run its checks with `node -e` JSON read; generator refusal: in `$SHALLOW` (base absent) run `node frontend/tests/tools/gen_mock_freeze_manifest.mjs; echo $?` then `git status --porcelain frontend/tests/unit/fixtures`; `grep -n 'git' frontend/tests/tools/gen_mock_freeze_manifest.mjs` | Manifest lists 15 template paths, `baseStyleBlocks: 1`, a sha256 of style-stripped content per path, `baseStyleBlockSha256`, `stripRegex`; generator exits non-zero without writing anything when the base is absent; the generator's only git invocation is `git cat-file -p 726ed3f:<rel>` | CMD | T0 | vitest | S3 / test-writer | AC-58, FR-101, D-2 |
| 2.8 | UC-2-A1 | Run `mock_freeze_guards.test.ts` TC-7.2 tests; plant: edit `stripRegex` in a scratch copy of the manifest (and separately mutate one path's sha256) and re-run | Unmutated: all TC-7.2 tests pass; the test asserts its own regex source equals the manifest `stripRegex`; mutated regex or mutated hash makes the corresponding test FAIL | NEG | T1 | vitest | S3 / test-writer | AC-58, AC-59, FR-106 |
| 2.9 | UC-2-A1 / UC-2-EC12 | In a FULL checkout: for the 15 manifest paths compute `git cat-file -p 726ed3f:<rel>` style-stripped sha256 vs the working-tree style-stripped sha256 vs the manifest value; `grep -n -i 'cross-check' docs/plans/ci-first-green_findings.md` | All 15 base, worktree and manifest hashes equal (no drift); any mismatch blocks committing the manifest until investigated; the cross-check outcome is recorded in the findings doc | CMD | T1 | none | S3+S7 / verifier | UC-2-EC12, AC-58, UC-2-E5 |
| 2.10 | UC-2-A2 | Inspect `color_purity.test.ts` (TC-2.5(b)) and `contrast_matrix.test.ts` (TC-10.5): file enumeration source and scan scope; compare against pre-change assertions | Enumeration is `git ls-files -co --exclude-standard` under `frontend/src` (TC-2.5(b)) and under `frontend/` (TC-10.5) with exit status asserted; all lines (not just added lines) are scanned; the set of assertions is equal or stronger than before; token authority (NFR-26) intact | REVIEW | T0 | vitest | S4 / code-reviewer | UC-2-A2, FR-101, R1 |
| 2.11 | UC-2-A3 | Compute `shasum -a 256 frontend/tests/unit/eslint_guard.test.ts frontend/tests/unit/fixtures/DangerousFixture.tsx` in a FULL checkout and `git show 58e14d6:<path> \| shasum -a 256` for both; read the inline constants in `eslint_style_guard.test.ts`; run the test in `$SHALLOW` | Inline constants equal both the working-tree hashes and the `58e14d6` blobs; test passes in the depth-1 clone (no git against `58e14d6`) | VITEST | T0 | vitest | S5 / test-writer | UC-2-A3, FR-101 |
| 2.12 | UC-2-E1 | In `$SHALLOW`: `npm --prefix frontend test -- --reporter=junit --outputFile "$T/junit-shallow.xml"; echo $?`; `grep -c -i -e 'bad object' -e 'unknown revision' -e 'exit 128' -e 'fatal: ' "$T/junit-shallow.xml"` | vitest exit 0; `failures="0"` in junit; zero hits for git-missing-object text anywhere in the report | VITEST | T1 | vitest | S7 / verifier | UC-2-E1, AC-50 |
| 2.13 | UC-2-E2 | TC-2.5(b) plant: create `frontend/src/__planted__.css` containing `#e8590c` (untracked, not ignored) and run `npm --prefix frontend test -- color_purity; echo $?`; delete the file and re-run | With plant: test FAILS (non-zero); after revert: passes. A stays-green result is a gate-erosion defect | NEG | T0 | vitest | S4 / test-writer | UC-2-E2.1, AC-59 |
| 2.14 | UC-2-E2 | TC-10.5 plant: create `frontend/postcss.config.mjs` (then separately `frontend/tailwind.config.ts`, `frontend/src/styles/tokens.dark.css`) and run `npm --prefix frontend test -- contrast_matrix`; also exercise the synthetic-list check with `tokens.css` alone | Each plant makes the test FAIL; `frontend/src/styles/tokens.css` alone passes (exact exclusion); after revert passes | NEG | T0 | vitest | S4 / test-writer | UC-2-E2.2, AC-59 |
| 2.15 | UC-2-E2 | TC-7.2 plants in a scratch worktree (not the user tree): (a) add `<div>x</div>` outside `<style>` in one of the 15 mock templates; (b) delete one template; (c) add a 16th `.html` template under the same dir; (d) a second `<style>` block in a template; run `mock_freeze_guards` each time; confirm the negative-control test still runs against the manifest | Each of (a)-(d) makes a TC-7.2 test FAIL; unplanted tree passes; the pre-existing negative control survives and runs against the manifest | NEG | T1 | vitest | S3 / test-writer | UC-2-E2.3, FR-93, AC-59 |
| 2.16 | UC-2-E2 | TC-12.6 plant in a scratch worktree: append one byte to `fixtures/DangerousFixture.tsx`, then separately to `eslint_guard.test.ts`; run `eslint_style_guard` | Each tamper makes the test FAIL on hash mismatch; unmodified passes | NEG | T0 | vitest | S5 / test-writer | UC-2-E2.4, AC-59 |
| 2.17 | UC-2-E2 | Git-failure shim: create `$T/shim/git` that prints nothing and exits 128, run each re-anchored file (`color_purity`, `contrast_matrix`, `mock_freeze_guards`, `eslint_style_guard`, `vt_guard`) with `PATH="$T/shim:$PATH"` | Every test that invokes git FAILS (non-zero) and none passes on empty output; tests that need no git (manifest/hash reads) are unaffected | NEG | T1 | vitest | S3+S4+S5 / test-writer | UC-2-E2.5, FR-106, AC-59, NFR-37 |
| 2.18 | UC-2-E3 | In `$SHALLOW` run the TC-11.9 test with uv removed from PATH (`env PATH=/usr/bin:/bin npm --prefix frontend test -- gate_commands`) then with uv on PATH after `uv sync --frozen` | Without uv: fails (`uv: command not found`, proving the ordering requirement is real); with uv synced: `make lint` exits 0 and the test passes; the CI ordering is asserted by 2.4 | NEG | T1 | vitest | S2+S7 / verifier | UC-2-E3, FR-102, AC-51 |
| 2.19 | UC-2-E4 | `grep -n -e '58e14d6' -e 'TC-12.6' docs/plans/ci-first-green_findings.md`; run the surviving carriers: `npm --prefix frontend test -- eslint_guard eslint_style_guard` | Findings states root cause = absent base commit `58e14d6` (NOT Python/uv); `eslint_guard.test.ts` still asserts a JSX `style` attribute is refused and passes | DOC | T1 | vitest | S5+S7 / doc-updater | UC-2-E4, FR-102 |
| 2.20 | UC-2-E5 | Read generator and test: generator source reads only `git cat-file -p 726ed3f:<rel>` (no filesystem read of the working-tree templates for hashing); run it in `$SHALLOW` (must refuse, see 2.7); `grep -n -i 'provenance' docs/plans/ci-first-green_findings.md` | Manifest/hash can only be regenerated from base blobs; regenerating after drift is impossible without the base; provenance (base SHAs, authoring date, cross-check) recorded | REVIEW | T1 | none | S3+S7 / security-auditor | UC-2-E5, R1 |
| 2.21 | UC-2-E6 | Full local suite on a clean tree: `npm --prefix frontend test -- --reporter=junit --outputFile "$T/junit-full.xml"; echo $?`; grep junit testcase names for the previously-passing ones (mistral TC-7.7, TC-2.6, TC-10.2, view-transition tests, `eslint_guard`, `token_parity`) | Exit 0; each named previously-passing test present and passed (none lost, none newly failing) | VITEST | T0 | vitest | S3/S4/S5 / test-writer | UC-2-E6, NFR-33 |
| 2.22 | UC-2-E7 | `git ls-files frontend/tests/unit \| xargs grep -nE 'spawnSync\(.git.'` plus review of each call site; run 2.17 | Every remaining `spawnSync("git", …)` call site asserts `status === 0` (or equivalent) before using stdout; no helper ignores exit status; `diff_guards.test.ts` gone; in `$SHALLOW` no test passes on empty git output | CMD | T1 | vitest | S3+S4+S5+S5b / code-reviewer | UC-2-E7, FR-106, AC-59 |
| 2.23 | UC-2-E8 | With an uncommitted one-byte edit to `eslint_style_guard.test.ts` run `npm --prefix frontend test -- vt_guard` (expect "existing guards unmodified" red); then commit the file with pathspec and re-run on a clean tree; `git status --porcelain -- frontend/tests/unit` before the final full run | Red only during the uncommitted window (expected, not a regression); green after commit; the final full run is made only when `git status --porcelain -- frontend/tests` is empty | CMD | T1 | vitest | S5 / test-writer | UC-2-E8, FR-100 |
| 2.24 | UC-2-EC1 | Full-history local run: `npm --prefix frontend test; echo $?`; compare executed test ids to the pre-change list (`git show main:…` run of names) | Exit 0, 0 failed; executed set = previous set minus exactly the retired tests of §0.6 (reconciled by id/name, not by a number taken from the review) | VITEST | T1 | vitest | S7 / verifier | UC-2-EC1 |
| 2.25 | UC-2-EC2 | `git clone --depth 1 file://$REPO "$T/a"`; `git -C "$T/a" rev-list --count HEAD`; contrast with plain-path `git clone --depth 1 $REPO "$T/b"`; `git -C … cat-file -e 726ed3f` | `file://` clone has 1 commit and lacks both base SHAs; the plain-path clone is NOT used as evidence (documented trap) | CMD | T1 | none | S7 / verifier | UC-2-EC2, NFR-35 |
| 2.26 | UC-2-EC3 | `grep -n -i -e 'TC-7.3' -e 'router' -e 'accepted' docs/plans/ci-first-green_findings.md` | Findings records the accepted residual gap (mock_app/ui routers and `tests/mock_app/` no longer diff-guarded; mitigations TC-7.7, the TC-7.2 manifest, mock_app suite, sensitive-path triage) as an explicit NFR-33 decision | DOC | T2 | none | S7 / doc-updater | UC-2-EC3, R6, NFR-33 |
| 2.27 | UC-2-EC4 | For each retiring commit `git show --stat --format=%B <sha>` | Deleted files, no stub left; message states the reason and the precedent; no `.skip` | CMD | T2 | none | S3+S5+S5b / verifier | UC-2-EC4, FR-100 |
| 2.28 | UC-2-EC5 | After S5/S5b run the legacy/ui-m `TC-10.4` carriers and the mistral `vt_guard` carrier separately; see 3.10, 3.20 | Retiring the mistral carrier's frozen-file tests does not change which junit feeds which slice (checked by 3.10 and 3.20) | CMD | T1 | vitest | S6 / verifier | UC-2-EC5 |
| 2.29 | UC-2-EC6 | List `it(`/`test(` names in `mock_freeze_guards.test.ts` and `vt_guard.test.ts` before (`git show main:`) and after | `mock_freeze_guards` still has TC-7.2 (re-anchored) and TC-7.7; `vt_guard` retains all its other TC-10.4 tests; the set removed from `vt_guard` is exactly the four frozen-file tests (middleware.ts, next.config.ts, package.json, SessionProvider.tsx) | CMD | T1 | vitest | S3+S5 / test-writer | UC-2-EC6, FR-100 |
| 2.30 | UC-2-EC7 | Read junit `time=` of the `make lint` test in `$T/junit-shallow.xml`; read vitest test timeout in the file | Duration below the 10-minute per-test timeout (expected seconds); `t1-ui-smoke` unchanged at 60 min (2.6) | VITEST | T1 | vitest | S7 / verifier | UC-2-EC7, NFR-34 |
| 2.31 | UC-2-EC8 | `git diff main --stat -- .github/workflows/nightly.yml`; `git diff main -U0 -- .github/workflows/ci.yml \| grep -n fetch-depth`; `grep -n -i -e '16' -e 'nightly' -e 'fetch-depth' docs/plans/ci-first-green_findings.md` | Empty diff for `nightly.yml`; no `fetch-depth` hunk in `ci.yml`; findings records R2 widened (16 e2e specs: mistral x7, modernization x8, a11y_diff_axe) and warns against blanket `fetch-depth: 0` | CMD | T2 | none | S7 / verifier | UC-2-EC8, R2, D-7 |
| 2.32 | UC-2-EC9 | `export COMPOSE_PROJECT_NAME=bp-cfg-$(date +%s); trap 'make down' EXIT; make up-test`; run the TC-A.01 smoke via its documented Playwright command; record result | A.01 passes locally and the result (command, outcome, project name) is in the findings doc; a later CI failure on it is classified a masked downstream failure (R4), not a regression | CMD | T1 | none | S7 / verifier | UC-2-EC9, FR-99, R4 |
| 2.33 | UC-2-EC10 | `grep -n -i -e 'middleware.ts' -e 'next.config.ts' -e 'SessionProvider' docs/plans/ci-first-green_findings.md` | Findings records the knowingly dropped byte-freeze of the four files with mitigations (sensitive-path triage, supply-chain gates, session e2e) as an accepted decision | DOC | T2 | none | S7 / doc-updater | UC-2-EC10, R6, NFR-33 |
| 2.34 | UC-2-EC11 | With the user's 11 staged files and untracked `frontend/tests/unit/.claude/` present, run `color_purity` and `contrast_matrix`; plant `#e8590c` as an untracked file under `frontend/src` (must fail) and in a gitignored path such as `frontend/.next/x.css` (must not) | Passes on the dirty tree (staged unrelated files and `.claude/` outside `frontend/src` are not read as violations); untracked-not-ignored plant fails; gitignored plant is ignored | NEG | T1 | vitest | S4 / test-writer | UC-2-EC11, FR-101 |

### 3.3 UC-3 Retired TC ids are bookkept consistently; the coverage checker stays truthful

| TC | UC | Test (command / steps) | Expected result | Lvl | Tier | Marker | Slice / Owner | Refs |
|----|----|------------------------|-----------------|-----|------|--------|---------------|------|
| 3.1 | UC-3 | For each TC id in §0.6 run `grep -rnE '\[TC-<id>\]' frontend/tests tests`; compare to the retired list | A TC with a surviving carrier (TC-7.2, TC-2.5, TC-10.5, TC-12.6, mistral TC-10.4 via vt_guard) is NOT marked retired; TC-7.3 (mistral) and TC-1.6/TC-10.4 (ui-m) have no carrier | CMD | T1 | none | S6 / doc-updater | UC-3, FR-103 |
| 3.2 | UC-3 | `git diff main --stat -- scripts/check_tc_coverage.py` | Empty (tool unchanged) | CMD | T2 | none | S6 / verifier | AC-60, D-3, NFR-31 |
| 3.3 | UC-3 | Read `docs/plans/mistral-redesign_tc_assignment.md`: S6 Assignment row; Report-sources vitest S6 row; `## Retired TCs` table; line 3 claim | S6 Assignment row is `TC-7.1, TC-7.2, TC-7.4, TC-7.6..9`; vitest S6 Report-sources row is `TC-7.2, TC-7.7`; `## Retired TCs` table has header `\| TC \| former slice \| reason \| retiring commit \| feature \|` with TC-7.3 and the mistral TC-10.4 frozen-file leg noted (retiring commit filled, feature = ci-first-green); line 3's incorrect claim that the completeness test covers mistral is corrected | DOC | T2 | none | S6 / doc-updater | AC-53, AC-60, FR-103 |
| 3.4 | UC-3 | `grep -n -i 'RETIRED (ci-first-green' docs/qa/mistral-redesign_test_cases.md`; read the TC-7.3, TC-10.4, TC-2.5, TC-10.5, TC-7.2 rows; read ui-m TC-12.6 row | TC-7.3 row kept with the prefix `RETIRED (ci-first-green, <sha>): …`; TC-10.4 annotated (frozen-file leg retired), TC-2.5, TC-10.5 and TC-7.2 annotated as re-anchored; ui-m TC-12.6 annotated only and still owned (2 surviving carriers) | DOC | T2 | none | S6 / doc-updater | AC-53, FR-103 |
| 3.5 | UC-3 | Read `docs/plans/ui-modernization_tc_assignment.md` and `docs/qa/ui-modernization_test_cases.md` for TC-1.6 and TC-10.4 | Both removed from the Assignment table and recorded in a `## Retired TCs` table (reason: phantom pass of `diff_guards.test.ts`, retiring commit, ci-first-green); the ui-m QA inventory is reduced by exactly these two rows in the form the completeness parser recognizes (see gap G-C3) | DOC | T2 | none | S6 / doc-updater | AC-53, AC-60 |
| 3.6 | UC-3 | `git diff main -U0 -- tests/tooling/test_tc_assignment_completeness.py` | Exactly one constant changed (`QA_TC_TOTAL = 91` to `89`) plus an explanatory comment; no other hunk | CMD | T2 | none | S6 / verifier | AC-60, NFR-31, UC-3-E5 |
| 3.7 | UC-3 | `uv run pytest tests/tooling/test_tc_assignment_completeness.py -x; echo $?` | Exit 0; inventory parses 89 TCs, no duplicate owner, no unowned/phantom TC, exactly-once expansion over 89 | PYTEST | T0 | pytest:tooling | S6 / build-runner | UC-3, AC-60 |
| 3.8 | UC-3 | `rm -f reports/junit-ms1.xml`; run S1's vitest + path-selected tests with `--junitxml`/vitest junit into the fresh file; `uv run python scripts/check_tc_coverage.py S1 --assignment docs/plans/mistral-redesign_tc_assignment.md --junit reports/junit-ms1.xml --playwright-json reports/pw-s1.json; echo $?` | Exit 0 (mistral S1) | CMD | T2 | none | S6 / verifier | AC-60, FR-103 |
| 3.9 | UC-3 | Same pattern for S6: fresh `reports/junit-ms6.xml` (rm -f first), `--playwright-json reports/pw-s6.json` | Exit 0 (mistral S6, with TC-7.1, TC-7.2, TC-7.4, TC-7.6..9 collected and passing, TC-7.3 not required) | CMD | T2 | none | S6 / verifier | AC-60, FR-103 |
| 3.10 | UC-3 | Same pattern for S7: fresh junit, `--playwright-json reports/pw-s7.json` | Exit 0 (mistral S7; TC-10.4 satisfied by the surviving `vt_guard` tests) | CMD | T2 | none | S6 / verifier | AC-60, FR-103, UC-2-EC5 |
| 3.11 | UC-3 | Same pattern for S8 (no Playwright json unless it owns Playwright TCs) | Exit 0 (mistral S8) | CMD | T2 | none | S6 / verifier | AC-60, FR-103 |
| 3.12 | UC-3 | `uv run python scripts/check_tc_coverage.py S2 --assignment docs/plans/ui-modernization_tc_assignment.md --junit <fresh report>; echo $?` | Exit 0 (ui-m S2; TC-12.6 still collected via its tagged tests) | CMD | T2 | none | S6 / verifier | AC-60, FR-103 |
| 3.13 | UC-3-A1 | Grep test names for the exact tags: `grep -rn -e '[TC-7.2]' -e '[TC-2.5' -e '[TC-10.5]' -e '[TC-12.6]' -e '[TC-10.4]' frontend/tests/unit` | Surviving carriers keep the exact `[TC-x.y]` tag in test names so the checker's `TAG_RE` finds them; the TCs remain owned | CMD | T1 | vitest | S3+S4+S5 / test-writer | UC-3-A1 |
| 3.14 | UC-3-A2 | Conditional: if the `diff_guards` retirement is NOT adopted, assert `QA_TC_TOTAL` is unchanged at 91, ui-m TC-1.6/TC-10.4 remain owned, and the findings doc records the 6 phantom passes as an accepted phantom pass with the explicit D-3 decision; if adopted this case is N/A and 3.5-3.7 apply | Exactly one of the two states holds, never a mixture (constant 89 with diff_guards present, or 91 with it deleted, both fail 3.7) | CMD | T2 | pytest:tooling | S5b+S6 / verifier | UC-3-A2, D-3 |
| 3.15 | UC-3-E1 | In a scratch worktree delete one surviving carrier test (or its tag) but leave the Assignment unchanged; run the checker for that slice | Exit 1 (owned-but-uncollected); the real tree is exit 0 | NEG | T1 | none | S6 / verifier | UC-3-E1 |
| 3.16 | UC-3-E2 | Scratch copy of the mistral assignment with `TC-7.3 (retired)` inside the Assignment cell; run the checker | Exit 2 (malformed); real file contains no parenthetical in any Assignment cell (`grep -n 'retired' ` hits only inside `## Retired TCs`) | NEG | T1 | none | S6 / verifier | UC-3-E2 |
| 3.17 | UC-3-E3 | Scratch copy listing one TC in two Assignment rows; run the checker | Exit 3 (duplicate ownership); real files do not (3.7 and 3.8-3.12 pass) | NEG | T1 | none | S6 / verifier | UC-3-E3 |
| 3.18 | UC-3-E4 | Findings classification: for each retired TC id (TC-7.3 mistral, TC-10.4 frozen-file leg mistral, TC-1.6 and TC-10.4 ui-m) state the lasting invariant it guarded and why none remains or where it survives | Each retired TC has an explicit "no remaining invariant / survives in X" statement; any TC found to guard a lasting invariant is kept (R1) | DOC | T2 | none | S7 / doc-updater | UC-3-E4, R1 |
| 3.19 | UC-3-E5 | In a scratch worktree (a) revert `QA_TC_TOTAL` to 91 with the retirement applied, (b) bump to 89 with the retirement not applied; run `uv run pytest tests/tooling/test_tc_assignment_completeness.py` | Both FAIL (stale/over-eager constant); the real tree passes (3.7) | NEG | T1 | pytest:tooling | S6 / verifier | UC-3-E5 |
| 3.20 | UC-3-EC1 | Run the checker for mistral S7 against a junit produced only from the legacy `TC-10.4` carriers (not the mistral `vt_guard` file) | Exit 1: the legacy `TC-10.4` carrier does not satisfy the mistral S7 TC; coverage consumes only the carrier files named in the plan's Verify command | NEG | T1 | none | S6 / verifier | UC-3-EC1 |
| 3.21 | UC-3-EC2 | `grep -n -E 'TC-7\.3\|TC-10\.4\|TC-1\.6\|TC-2\.5\|TC-10\.5\|TC-7\.2' ` in the `## Split TCs` section of both assignment docs | No `#ui` split row exists for a retired id; confirmed absent | CMD | T0 | none | S6 / doc-updater | UC-3-EC2 |
| 3.22 | UC-3-EC3 | Read how `reports/pw-s1.json`, `pw-s6.json`, `pw-s7.json` were produced; `git check-ignore reports/pw-s1.json; echo $?` | Provenance documented per file (re-run on a stack vs copied from which run, timestamp) in the findings doc or slice report; `reports/` is gitignored (exit 0) so no stale/fabricated report is committed; `--release-report` inputs untouched | DOC | T2 | none | S6 / verifier | UC-3-EC3 |
| 3.23 | UC-3-EC4 | For each coverage run: `rm -f reports/junit-*.xml` first; after the run `grep -c -e 'diff_guards' -e 'frozen' "$JUNIT"` for retired test names; compare junit mtime to the commit time of the retiring commit | Junit is freshly generated (mtime after the last deletion) and contains none of the retired testcase names | CMD | T1 | none | S6 / verifier | UC-3-EC4 |
| 3.24 | UC-3-EC5 | Run the checker on a scratch copy WITHOUT the `## Retired TCs` table and on the real file WITH it, for the same slice and junit | Identical exit status and identical collected/owned sets (the table is ignored by construction; its header does not collide with `## Assignment` table detection) | NEG | T1 | none | S6 / verifier | UC-3-EC5, AC-60 |

### 3.4 UC-4 Findings document for T0 unit/static and T1 backend (investigate-only)

| TC | UC | Test (command / steps) | Expected result | Lvl | Tier | Marker | Slice / Owner | Refs |
|----|----|------------------------|-----------------|-----|------|--------|---------------|------|
| 4.1 | UC-4 | `test -f docs/plans/ci-first-green_findings.md; echo $?`; `grep -n -e '_edge_capture' -e 'edge_collector.py:63' -e 'COMPOSE_PROJECT_NAME' -e 'docker compose exec' -e '668' -e '1447' docs/plans/ci-first-green_findings.md` | File exists; T0 unit section names the corrected root cause: workflow-level `COMPOSE_PROJECT_NAME` (ci.yml:18-20) activates autouse `_edge_capture` (`tests/fixtures/plugins/edge_collector.py:63`) in a stackless job; 668 teardown errors; `1 failed, 672 passed, 1085 deselected, 668 errors` in 24 min; each teardown runs `docker compose exec api` 3 times with two 1 s sleeps | DOC | T2 | none | S7 / doc-updater | AC-54, AC-57, FR-104 |
| 4.2 | UC-4 | Extract per-directory counts and verify arithmetic: `echo $((431+86+52+30+27+26+16))` and `awk 'BEGIN{printf "%.2f\n",1447/668}'` | Per-directory counts in the doc are unit 431, safety 86, tooling 52, mock_app 30, integration 27, providers 26, worker 16 and sum to 668; timing arithmetic 1447 s / 668 about 2.17 s each is stated | CMD | T2 | none | S7 / verifier | AC-57, UC-4-E4 |
| 4.3 | UC-4 | `grep -n 'test_api_and_orchestrator_containers_have_no_foreign_bp_vars' docs/plans/ci-first-green_findings.md` | Named as the one genuine misclassification (module-level `pytest.mark.unit` on a test that uses the `stack` fixture), stated separately from the 668 teardown errors | DOC | T2 | none | S7 / doc-updater | AC-57, FR-104 |
| 4.4 | UC-4 | `grep -n -i -e 'T0 static' -e 'fifth' -e 'C11' -e '1 passed, 1 error' docs/plans/ci-first-green_findings.md` | T0 static section: C11 scan `1 passed, 1 error` from the same cause; T0 static recorded as the fifth failing job (supply-chain, T0 unit, T0 static, T1 backend, T1 UI smoke) | DOC | T2 | none | S7 / doc-updater | AC-57, UC-4 |
| 4.5 | UC-4 / UC-4-A3 | `grep -n -e 'H1' -e 'H2' -e 'H3' -e 'H4' docs/plans/ci-first-green_findings.md`; read each hypothesis | T1 backend section: H1 per-test `_edge_capture` docker exec on about 749 stack-attached tests (about 12-25 min); H2 private testcontainers in db/con legs; H3 unbounded wait/hang in one leg; H4 `make up-test` + `playwright install` time; each states what supports and what would refute it; none asserted as fact; root cause stated "not established" | DOC | T2 | none | S7 / doc-updater | AC-54, FR-104, UC-4-A3 |
| 4.6 | UC-4-A3 | Evidence gathering (read-only): `gh run view 46424500980 --json jobs` step timings; `gh run download 46424500980 -n junit-t1-backend`; locally `make up-test` and each leg with `--durations=50`; `docker compose exec -T api true` latency; `grep -n -i -e 'durations' -e 'timings' -e 'unavailable' docs/plans/ci-first-green_findings.md` | Either the gathered evidence (step timings, per-leg durations, exec latency) is recorded per hypothesis, or the doc states plainly which evidence was unavailable and why (no fabricated numbers, UC-4-E3); no command writes to the repo | CMD | T1 | none | S7 / verifier | UC-4-A3, UC-4-E3 |
| 4.7 | UC-4 / UC-4-A2 | `grep -n -e 'O1' -e 'O2' -e 'O3' -e 'user decision' -e 'Recommend' docs/plans/ci-first-green_findings.md` | T0 options present: O1 job-level `COMPOSE_PROJECT_NAME` scoping on `t1-backend` and `t1-ui-smoke` (about 6 lines, low risk; fixes T0 static and the 668 errors; no marker/selection/timeout change); O2 move the stack-using test out of the unit-marked module (marker change); O3 attach `_edge_capture` only when `"stack" in request.fixturenames` (outside NFR-31, medium risk to TC-M.7); recommendation O1 + O2, O3 later; O1 flagged as a USER scope decision NOT implemented | DOC | T2 | none | S7 / doc-updater | AC-54, AC-57, R7, FR-104 |
| 4.8 | UC-4-A2 / UC-4-E2 | Read the T1 backend section options | At least two fix options for T1 backend each with cost and risk and a recommendation (diagnostic-first allowed per UC-4-A1); none implemented | DOC | T2 | none | S7 / doc-updater | AC-54, UC-4-E2 |
| 4.9 | UC-4 | `grep -n -i -e 'pip-audit' -e 'PYSEC-2018-28' -e 'TC-12.6' -e 'TC-11.9' -e 'phantom' -e 'npm audit' -e 'A.01' -e 'shallow' docs/plans/ci-first-green_findings.md` | Findings also records pip-audit evidence (1.2, 1.3, 1.12), FR-102 root causes (TC-12.6 = missing 58e14d6; TC-11.9 = `uv` missing, Makefile:30), the classification table (2.1), masked downstream failures (npm audit red; first CI run of the A.01 smoke), diff_guards phantom-pass evidence (exit 128, empty stdout), R2 widening, shallow-clone evidence | DOC | T2 | none | S7 / doc-updater | FR-104, AC-52, AC-57 |
| 4.10 | UC-4 | `git diff main --stat -- pyproject.toml tests/fixtures/plugins`; `git diff main -U0 -- .github/workflows \| grep -n -e 'timeout-minutes' -e ' -m ' -e 'pytest.mark'`; `git diff main -U0 -- 'tests/**/*.py' \| grep -n -e 'pytest.mark' -e 'markers'` (positive control: grep against a scratch diff containing `timeout-minutes: 90` must hit) | No change to `pyproject.toml`, markers (the `tc_marker` plugin), `-m` selections or any `timeout-minutes`; the only `tests/**/*.py` diff is the `QA_TC_TOTAL` line | CMD | T2 | none | S7 / verifier | AC-54, NFR-31 |
| 4.11 | UC-4 | `grep -n -i -e 'red by design' -e 'R4' -e 'user' docs/plans/ci-first-green_findings.md` | Doc states that after UC-1/UC-2 the CI run stays red by design until the user decides on T0/T1 follow-ups; the user receives a decision, not an unrequested change | DOC | T2 | none | S7 / doc-updater | UC-4, R4 |
| 4.12 | UC-4-A1 | Read each T0/T1 section for separation of "verified from logs" vs "hypothesis" | Each section marks verified facts and hypotheses distinctly; partly-provable causes recommend a diagnostic-first step | DOC | T2 | none | S7 / doc-updater | UC-4-A1 |
| 4.13 | UC-4-E1 | `git diff main -U0 -- .github/workflows/ci.yml \| grep -n COMPOSE_PROJECT_NAME`; read ci.yml workflow-level `env:` block | Zero hunks touching `COMPOSE_PROJECT_NAME`; workflow-level `env:` identical to `main` (O1 NOT implemented); negative control: a scratch diff moving the var to job level is flagged by the same grep | NEG | T1 | none | S7 / security-auditor | UC-4-E1, AC-57, R7 |
| 4.14 | UC-4-E2 | Parse the options tables (T0 and T1) | Every option row has non-empty cost and risk cells; each job has two or more options; a row missing either fails the check | DOC | T2 | none | S7 / doc-updater | UC-4-E2, AC-54 |
| 4.15 | UC-4-E3 | Cross-check every number in the findings (668, 1447, per-dir counts, 749, durations) against the PRD / architecture review / retrieved logs | Each number is traceable to a source in the doc; where logs were unavailable the doc says so; no invented counts | DOC | T2 | none | S7 / verifier | UC-4-E3 |
| 4.16 | UC-4-E4 | `grep -n -i 'worker tests' docs/plans/ci-first-green_findings.md` | The stale claim "worker tests needing the stack" is absent as a root cause (permitted only as an explicitly superseded earlier claim); 4.2 sums hold | DOC | T2 | none | S7 / doc-updater | UC-4-E4 |
| 4.17 | UC-4-EC1 | Read the overlap paragraph | States the shared `_edge_capture` mechanism: in T0 it errors at teardown; in T1 backend it is a slowdown (H1); the two jobs are not conflated | DOC | T2 | none | S7 / doc-updater | UC-4-EC1 |
| 4.18 | UC-4-EC2 | `grep -n -e '46424500980' -e 'f630f1d' docs/plans/ci-first-green_findings.md` | Counts are explicitly pinned to run 46424500980 at commit f630f1d | DOC | T2 | none | S7 / doc-updater | UC-4-EC2 |
| 4.19 | UC-4-EC3 | Read the O1 option text | States that O1 fixes T0 static and the 668 teardown errors but NOT the genuine marker misclassification (needs O2); O1 alone is not oversold | DOC | T2 | none | S7 / doc-updater | UC-4-EC3 |

### 3.5 UC-5 Workflow change is security-reviewed and does not silently weaken any gate

| TC | UC | Test (command / steps) | Expected result | Lvl | Tier | Marker | Slice / Owner | Refs |
|----|----|------------------------|-----------------|-----|------|--------|---------------|------|
| 5.1 | UC-5 | `grep -nE '^\s*-?\s*uses:' .github/workflows/ci.yml \| grep -vE '@[0-9a-f]{40}'; echo ${PIPESTATUS[1]}` (zsh: `$pipestatus[2]`); positive control on a file containing `uses: actions/checkout@v4` | Real file: no non-SHA `uses:` line (grep exit 1); positive control exits 0 | CMD | T0 | none | S1+S2 / security-auditor | NFR-32, AC-55 |
| 5.2 | UC-5 | Compare the sorted set of `uses:` action names (owner/repo) in `ci.yml` on `main` vs the branch; `grep -n 'astral-sh/setup-uv' .github/workflows/ci.yml` | Branch set is a subset of `main`'s (identical names and identical SHAs); no `astral-sh/setup-uv`; the moved `setup-python` uses the identical SHA-pinned line | CMD | T2 | none | S1+S2 / security-auditor | NFR-32, AC-55, D-4 |
| 5.3 | UC-5 | `git diff main -U0 -- .github/workflows/ci.yml \| grep -n -e 'permissions' -e 'contents:' -e 'write' -e 'pull_request_target' -e 'secrets\.'` | No added or widened permission; top-level `permissions: contents: read` unchanged; no `pull_request_target`; no new `${{ secrets.* }}` and no echoed env values | CMD | T2 | none | S1+S2 / security-auditor | NFR-32, AC-55 |
| 5.4 | UC-5 | `git diff --name-only main...HEAD \| grep -E '^(backend/\|mock_app/\|frontend/src/\|infra/\|config/)'; echo $?` (zsh: `$pipestatus`); positive control: `printf 'backend/x.py\n' \| grep -E …` hits | grep exits 1 (no matching path); the changed-file set is confined to ci.yml, `frontend/tests/**`, `docs/plans/**`, `docs/qa/**`, `docs/PRD.md`, `docs/use-cases/**`, `tests/tooling/test_tc_assignment_completeness.py`, `CHANGELOG.md` | CMD | T2 | none | S7 / verifier | AC-55, NFR-31 |
| 5.5 | UC-5 | `git diff main -U0 \| grep -n '^+' \| grep -n -e 'continue-on-error' -e '\|\| true' -e 'if: false' -e '\.skip(' -e '\.todo('`; check each retirement, the strictness change and the dropped byte-freeze appear in the findings doc | No added line weakens a gate; every retirement / strictness / freeze drop has a documented justification; the self-test step is present | CMD | T2 | none | S7 / security-auditor | UC-5, NFR-33, AC-52 |
| 5.6 | UC-5 | For every ci-first-green commit: `git show --name-only --format= <sha>`; then `git diff --cached --name-only` after all commits | No commit contains `.claude/settings.json`, `.claude/scratchpad.md.bak`, `.claude/statusline.js`, anything under `.playwright-mcp/`, or anything under `frontend/tests/unit/.claude/`; the user's staged files are STILL staged afterwards (the pipeline did not unstage them) | CMD | T2 | none | all slices / verifier | NFR-36, AC-61, D-9 |
| 5.7 | UC-5 | Security-auditor review of the `ci.yml` and `docs/PRD.md` diff; after `/merge-ready` finalization `grep -n -i 'ci-first-green\|first green' CHANGELOG.md` and read the entry heading | Security gate verdict PASS; one CHANGELOG entry with real UTC time (`### <name> — HH:MM UTC`, Summary, Details ≤ 500 chars) written once at finalization, not by any slice | REVIEW | T2 | none | merge-ready / security-auditor | AC-56, UC-5 |
| 5.8 | UC-5-A1 | `git diff main -- .github/workflows/ci.yml`; compare the multiset of removed vs added lines within `t1-ui-smoke`; read `checkout` step `with:` | In `t1-ui-smoke` the removed and added lines are the same steps relocated (setup-python, pip install uv, uv sync); `fetch-depth` and `persist-credentials` unchanged | CMD | T1 | none | S2 / security-auditor | UC-5-A1, NFR-32 |
| 5.9 | UC-5-E1 | In a scratch copy plant `uses: actions/checkout@v4` and `uses: astral-sh/setup-uv@main`; run 5.1 and 5.2 against it | Both checks FAIL on the plant; real file passes | NEG | T1 | none | S2 / security-auditor | UC-5-E1 |
| 5.10 | UC-5-E2 | In a scratch copy set `permissions: contents: write` (and add `pull-requests: write`); run 5.3 | Check FAILS on the plant; real file passes | NEG | T1 | none | S2 / security-auditor | UC-5-E2 |
| 5.11 | UC-5-E3 | In a scratch copy plant (a) `\|\| true` after the audit, (b) `continue-on-error: true` on the self-test, (c) `--strict` removed, (d) the self-test relaxed to accept exit 2; run 1.11, 1.4 and 5.5 | Each plant is caught by at least one named check; real file passes all | NEG | T1 | none | S1 / security-auditor | UC-5-E3, NFR-37 |
| 5.12 | UC-5-E4 | `grep -rnE -e '/Users/' -e '/home/' -e 'ghp_' -e 'AKIA' -e 'BEGIN [A-Z ]*PRIVATE' -e 'Bearer ' frontend/tests/unit/fixtures/mock_freeze_726ed3f.json frontend/tests/tools/gen_mock_freeze_manifest.mjs docs/plans/ci-first-green_findings.md; echo $?` | grep exit 1 (no tokens, no run-log secrets, no absolute personal paths); positive control on a planted `/Users/x` string hits | CMD | T2 | none | S3+S7 / security-auditor | UC-5-E4, NFR-32 |
| 5.13 | UC-5-E5 | Compare each commit's `git show --name-only --format= <sha>` to the slice's declared file list in the plan (S1: ci.yml; S2: ci.yml; S3: mock_freeze_guards.test.ts + manifest + generator; S4: color_purity + contrast_matrix; S5: vt_guard + eslint_style_guard; S5b: diff_guards deletion; S6: docs/plans, docs/qa, the tooling constant; S7: findings); inspect command history for `git commit -a`/bare `git commit` | Each commit's file set is a subset of its slice's declared list; all were made with `git commit -- <paths>`; a commit sweeping unrelated staged files is rejected and redone with a pathspec | REVIEW | T2 | none | all slices / code-reviewer | UC-5-E5, NFR-36, AC-61 |
| 5.14 | UC-5-EC1 | `git diff main -U0 -- .github/workflows/ci.yml \| grep -n -e 'concurrency' -e 'cancel-in-progress'` | No hunk; `concurrency: ci-${{ github.ref }}` with `cancel-in-progress: true` unchanged | CMD | T2 | none | S2 / security-auditor | UC-5-EC1 |
| 5.15 | UC-5-EC2 | Parse the final workflow: `uv run python -I -c 'import sys,yaml; yaml.safe_load(open(sys.argv[1]))' .github/workflows/ci.yml; echo $?` (use `actionlint` if installed); read step order of both edited jobs | Valid YAML (exit 0, actionlint clean when available); evidence limits stated: the workflow cannot run locally, so verification = read-through + local pip-audit runs + depth-1 reproduction; first CI run after the user's push is out of scope (R5) | CMD | T1 | none | S1+S2 / verifier | UC-5-EC2, R5 |
| 5.16 | UC-5-EC3 | `git diff main -U0 -- docs/PRD.md`; check that hunk line ranges lie inside §5 / amendment sections; `git diff main --stat -- .github/workflows` | `docs/PRD.md` and `.github/workflows/` change only in the intended hunks (no unrelated PRD sections, no other workflow file) | CMD | T2 | none | S7 / security-auditor | UC-5-EC3 |
| 5.17 | UC-5-EC4 | `git status --porcelain frontend/tests/unit/.claude; git ls-files frontend/tests/unit/.claude; git log --all --name-only --format= -- frontend/tests/unit/.claude` | Status shows untracked (`??`), `ls-files` and `log` empty; no glob in any commit added it | CMD | T2 | none | all slices / verifier | UC-5-EC4, NFR-36, AC-61 |

---

## 4. Traceability: UC scenario → TC

| Scenario | TC(s) | Scenario | TC(s) |
|----------|-------|----------|-------|
| UC-1 | 1.1-1.6 | UC-3-EC1 | 3.20 |
| UC-1-A1 | 1.7 | UC-3-EC2 | 3.21 |
| UC-1-A2 | 1.8 | UC-3-EC3 | 3.22 |
| UC-1-E1 | 1.9 | UC-3-EC4 | 3.23 |
| UC-1-E2 | 1.10 | UC-3-EC5 | 3.24 |
| UC-1-E3 | 1.11 | UC-4 | 4.1-4.4, 4.9-4.11 |
| UC-1-E4 | 1.12 | UC-4-A1 | 4.12 |
| UC-1-E5 | 1.13 | UC-4-A2 | 4.7, 4.8 |
| UC-1-E6 | 1.14 | UC-4-A3 | 4.5, 4.6 |
| UC-1-E7 | 1.15 | UC-4-E1 | 4.13 |
| UC-1-EC1 | 1.16 | UC-4-E2 | 4.8, 4.14 |
| UC-1-EC2 | 1.17 | UC-4-E3 | 4.6, 4.15 |
| UC-1-EC3 | 1.18 | UC-4-E4 | 4.2, 4.16 |
| UC-1-EC4 | 1.19 | UC-4-EC1 | 4.17 |
| UC-1-EC5 | 1.17, 1.20 | UC-4-EC2 | 4.18 |
| UC-1-EC6 | 1.7 | UC-4-EC3 | 4.19 |
| UC-2 | 2.1-2.6 | UC-5 | 5.1-5.7 |
| UC-2-A1 | 2.7-2.9 | UC-5-A1 | 5.8 |
| UC-2-A2 | 2.10 | UC-5-E1 | 5.9 |
| UC-2-A3 | 2.11 | UC-5-E2 | 5.10 |
| UC-2-E1 | 2.3, 2.12 | UC-5-E3 | 5.11 |
| UC-2-E2 | 2.13-2.17 | UC-5-E4 | 5.12 |
| UC-2-E3 | 2.4, 2.18 | UC-5-E5 | 5.6, 5.13 |
| UC-2-E4 | 2.19 | UC-5-EC1 | 5.14 |
| UC-2-E5 | 2.9, 2.20 | UC-5-EC2 | 5.15 |
| UC-2-E6 | 2.21 | UC-5-EC3 | 5.16 |
| UC-2-E7 | 2.22 | UC-5-EC4 | 5.17 |
| UC-2-E8 | 2.23 | UC-3 | 3.1-3.12 |
| UC-2-EC1 | 2.24 | UC-3-A1 | 3.13 |
| UC-2-EC2 | 2.25 | UC-3-A2 | 3.14 |
| UC-2-EC3 | 2.26 | UC-3-E1 | 3.15 |
| UC-2-EC4 | 2.2, 2.27 | UC-3-E2 | 3.16 |
| UC-2-EC5 | 2.28 | UC-3-E3 | 3.17 |
| UC-2-EC6 | 2.29 | UC-3-E4 | 3.18 |
| UC-2-EC7 | 2.30 | UC-3-E5 | 3.19 |
| UC-2-EC8 | 2.31 | | |
| UC-2-EC9 | 2.32 | | |
| UC-2-EC10 | 2.33 | | |
| UC-2-EC11 | 2.34 | | |
| UC-2-EC12 | 2.9 | | |

**Use-case coverage: all 5 primary flows, 11 alternative flows, 29 error flows and 30 edge cases from the use-case Summary Counts (75 scenarios) map to at least one TC. Gaps: none.**

## 5. Traceability: requirements → TC

| Requirement | TC(s) |
|-------------|-------|
| FR-98 | 1.1-1.6, 1.11, 1.12, 1.17 |
| FR-105 | 1.3, 1.4, 1.9, 1.10, 5.11 |
| FR-99 | 2.1, 2.5, 2.32 |
| FR-100 | 2.2, 2.23, 2.27, 2.29 |
| FR-101 | 2.7, 2.10, 2.11, 2.34 |
| FR-102 | 2.4, 2.18, 2.19 |
| FR-106 | 2.3, 2.8, 2.17, 2.22 |
| FR-103 | 3.1-3.5, 3.8-3.12 |
| FR-104 | 4.1-4.19 |
| NFR-31 | 3.2, 3.6, 4.10, 5.4 |
| NFR-32 | 5.1-5.3, 5.8, 5.12 |
| NFR-33 | 1.5, 2.26, 2.33, 3.18, 5.5 |
| NFR-34 | 2.6, 2.30 |
| NFR-35 | 2.5, 2.25 |
| NFR-36 | 5.6, 5.13, 5.17 |
| NFR-37 | 1.9, 1.10, 1.13, 1.18, 2.17, 5.11 |
| AC-48 | 1.1-1.3, 1.8, 1.11 |
| AC-49 | 1.5, 1.16 |
| AC-50 | 2.3, 2.5, 2.12 |
| AC-51 | 2.4, 2.18 |
| AC-52 | 2.1, 2.2, 5.5 |
| AC-53 | 3.3-3.5 |
| AC-54 | 2.6, 4.1, 4.5, 4.7, 4.8, 4.10, 4.14 |
| AC-55 | 5.1-5.4 |
| AC-56 | 5.7 |
| AC-57 | 4.1-4.4, 4.7, 4.13 |
| AC-58 | 2.7, 2.8, 2.9 |
| AC-59 | 2.8, 2.13-2.17, 2.22 |
| AC-60 | 3.2, 3.3, 3.5-3.12 |
| AC-61 | 5.6, 5.13, 5.17 |
| R1 | 2.10, 2.20, 3.18 |
| R2 | 2.31 |
| R3 | 1.5 |
| R4 | 1.15, 2.32, 4.11 |
| R5 | 5.15 |
| R6 | 2.26, 2.33 |
| R7 | 4.7, 4.13 |

## 6. Gaps, waivers and honest limits

- **G-C1 (out of scope):** The first real CI run after the user pushes (R5) is not a TC here; pushing is out of scope. Its eventual failures on npm audit and the TC-A.01 smoke are masked downstream failures (R4, UC-1-E7, UC-2-EC9), not regressions of this feature. 2.32 supplies the only local evidence for A.01.
- **G-C2 (stated limit):** `ci.yml` cannot be executed locally (R5). Cases 1.4, 2.4, 5.1-5.3, 5.8 and 5.15 are structural reads of the parsed workflow plus local equivalents of each command (1.1-1.3), and the `file://` depth-1 reproduction (2.5) for the vitest side; none of them proves runner behavior.
- **G-C3 (ambiguity for planner/test-writer):** `QA_TC_TOTAL 91 to 89` requires the ui-m QA doc's inventory (the only doc that test parses) to lose exactly the TC-1.6 and TC-10.4 rows as recognized rows, while the architecture review for mistral says retired rows stay in the QA doc with a `RETIRED` prefix. For ui-m the retirement must therefore move the two rows out of the parsed inventory (for example into the new Retired section) or otherwise make the parser drop them; 3.5 and 3.7 check the outcome (89 parsed, exactly-once expansion), not the mechanism. The planner should pin the mechanism in S6.
- **G-C4 (counts not derived):** No case asserts a numeric retired-test count taken from the architecture review (its "RETIRE 6" summary does not reconcile with its table). Disposition is per TC id and file (§0.6); the final per-test count is whatever the findings table (2.1) reconciles from the executed test set (2.24).
- **G-C5 (sequencing):** Reproduction cases 2.5, 2.7 (shallow part), 2.12, 2.17 (shallow part), 2.18, 2.30 need the slice commits to exist; they run in S7. Negative controls that mutate files (2.13-2.16, 2.34, 3.15-3.19, 5.9-5.11) run in a scratch worktree or are reverted immediately; none leaves a change in the user's tree, and none touches the user's staged files or `frontend/tests/unit/.claude/`.
- **G-C6 (no new pytest marker or file):** per AC-54 and the testing rules, no case introduces a marker; `QA_TC_TOTAL` is the only edit to any pytest file.

## 7. Case counts

- **Total: 114 TCs** — UC-1: 20, UC-2: 34, UC-3: 24, UC-4: 19, UC-5: 17.
- **By tier:** **T0: 20** (slice-local) · **T1: 42** (depth-1 reproduction / planted-violation negatives) · **T2: 52** (`/merge-ready` gate-time diffs, doc reviews, coverage re-runs, security gate).
- **By level (Lvl column):** CMD 51 · DOC 28 · NEG 23 · VITEST 6 · REVIEW 5 · PYTEST 1.
- **By marker:** `none` (command/doc verified) is the large majority; `vitest` marks cases carried by tests in `frontend/tests/unit/`; `pytest:tooling` marks the three cases touching `tests/tooling/test_tc_assignment_completeness.py` (3.7, 3.14, 3.19). No case adds or changes a marker.
- **Net-new test artifacts the `test-writer` must produce:** the TC-7.2 manifest-based tests plus negative controls (S3), the re-anchored TC-2.5(b)/TC-10.5 tests with planted-violation/synthetic-list checks (S4), the TC-12.6 inline-hash test (S5), and removal of the retired tests (S3, S5, S5b). Everything else is a `dev` workflow edit, a `doc-updater` doc edit, or a `verifier` command run.
- The inherited vitest/pytest suites are the floor, not counted above; their green state is asserted by 2.21 and 2.24.

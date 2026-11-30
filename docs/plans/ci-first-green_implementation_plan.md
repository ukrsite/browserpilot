# Implementation Plan: ci-first-green (branch `fix/ci-first-green`, base `main` at f630f1d)

> PRD §5 (FR-98 to FR-106, NFR-31 to NFR-37, AC-48 to AC-61, R1 to R7). Use cases UC-1 to UC-5. QA: `docs/qa/ci-first-green_test_cases.md` (114 TCs). Architecture review: PASS-WITH-CONDITIONS, and Conditions 1 to 7 bind every slice below.
> **TC naming:** this feature's own QA ids are written `cfg-n.m`, so `cfg-2.5` is QA row 2.5 of the ci-first-green doc. Ids from other features carry a qualifier: `TC-7.2 (mistral)`, `TC-12.6 (ui-m)`.
> **Slice labels:** the plan keeps the QA doc's labels (S1 to S7 plus S5b, which follows the ui-m `S8a` precedent). Every "Slice / Owner" cell in the QA doc therefore maps 1:1 to a slice here with no renumbering. There are 8 slices.

**Deliverables checklist (all mandatory):**
- [x] PRD section: `docs/PRD.md` §5 (FR-98 to FR-106, NFR-31 to NFR-37, AC-48 to AC-61, R1 to R7)
- [x] Use cases: `docs/use-cases/ci-first-green_use_cases.md`
- [x] Architecture review verdict: `docs/plans/ci-first-green_architecture_review.md` (PASS-WITH-CONDITIONS)
- [x] QA test cases: `docs/qa/ci-first-green_test_cases.md`
- [x] Implementation plan: this file
- [ ] CHANGELOG.md entry: written once, by `/merge-ready` Finalization (no slice writes it)

**Execution mode (binding, supersedes any wave/worktree wording elsewhere):** all slices run SEQUENTIALLY, ONE AT A TIME, in the main checkout on branch `fix/ci-first-green`, in the order S1, S2, S3, S4, S5, S5b, S6, S7. There are NO parallel worktrees or subagents and NO merge or cherry-pick into the main checkout: merge-ort and cherry-pick refuse when the index differs from HEAD, and the user's staged files must not be stashed or unstaged (NFR-36 / AC-61). Each slice is committed by explicit pathspec, which tolerates the dirty index. The Wave labels are kept only to mark file-disjointness; they do not imply parallelism. Scratch clones used for depth-1 reproduction (SC) are fine; they are read-only copies, not integration vehicles.

**User-staged set (recorded before the feature began; literal list, must remain staged and uncommitted by this feature).** `git diff --cached --name-only` must equal exactly:
```
.claude/scratchpad.md.bak
.claude/settings.json
.claude/statusline.js
.playwright-mcp/console-2026-11-05T23-42-42-786Z.log
.playwright-mcp/console-2026-11-06T00-02-45-135Z.log
.playwright-mcp/console-2026-11-06T00-04-29-715Z.log
.playwright-mcp/console-2026-11-06T01-55-25-383Z.log
.playwright-mcp/page-2026-11-05T23-42-44-564Z.yml
.playwright-mcp/page-2026-11-06T00-02-45-490Z.yml
.playwright-mcp/page-2026-11-06T00-04-30-013Z.yml
.playwright-mcp/page-2026-11-06T01-55-25-650Z.yml
```

## 1. Prerequisites verified

- **PRD section:** `docs/PRD.md` §5, "ci-first-green — First green CI run: fix what is fixable, diagnose the rest". I read only lines 611 to 705.
- **Use cases:** `docs/use-cases/ci-first-green_use_cases.md`. It has 75 scenarios: 5 primary, 11 alternative, 29 error and 30 edge.
- **QA test cases:** `docs/qa/ci-first-green_test_cases.md`. It has 114 TCs (UC-1: 20, UC-2: 34, UC-3: 24, UC-4: 19, UC-5: 17).
- **Architecture review:** `docs/plans/ci-first-green_architecture_review.md`. Verdict PASS-WITH-CONDITIONS.
- **Prior-feature context:** I took digest rows §3 (ui-modernization) and §4 (mistral-redesign). I read their TC assignment docs, the QA rows this feature touches, the mistral implementation plan (house format), and the PRD §4 requirements FR-89, FR-93 and NFR-26.
- **Instinct store:** `.claude/instincts.md` `## Prevention Rules` holds one entry, `worktree-guard-rejects-chained-shell`. Its `Rule:` text fails FR-6.2a / D1 validation because it contains a disallowed character, so it is excluded from attachment. As a result, no slice carries a `Prevention:` field. No rule is phrased as a directive to the planner, and no URLs appear.

**Before Slice 1 (bootstrap Git Setup, not a slice):**
- Commit the documentation set by pathspec only:
  `git add -- docs/use-cases/ci-first-green_use_cases.md docs/qa/ci-first-green_test_cases.md docs/plans/ci-first-green_architecture_review.md docs/plans/ci-first-green_implementation_plan.md`
  then `git commit -m "chore(core): add ci-first-green PRD, use cases, architecture review, QA cases and plan" -- docs/PRD.md docs/use-cases/ci-first-green_use_cases.md docs/qa/ci-first-green_test_cases.md docs/plans/ci-first-green_architecture_review.md docs/plans/ci-first-green_implementation_plan.md`.
- Never commit any of these:
  - the user's staged entries: `.claude/settings.json`, `.claude/scratchpad.md.bak`, `.claude/statusline.js`, `.playwright-mcp/*`;
  - `frontend/tests/unit/.claude/`;
  - the unrelated untracked `docs/jev_agent_loop_client_report_2026-11-27.html`. It would also fail cfg-5.4's allowed changed-file set.

## 2. Verify conventions (shared by every slice)

- **Preamble (step 0 of every slice; shell state does not survive between Bash calls).** Pick a literal scratch directory outside the repo, `T=<session scratchpad dir>/cfg-<slice>` (for example `.../scratchpad/cfg-s3`), and run once: `mkdir -p <T literal>` then write `<T literal>/env.sh` containing `REPO=<literal repo root>`, `BR=fix/ci-first-green` and `T=<T literal>` (values from `git rev-parse --show-toplevel` and `git branch --show-current`, written out literally). Every later Bash call that uses `$REPO`, `$BR` or `$T` begins with `. <T literal>/env.sh &&`; no step relies on a variable exported in an earlier call. Each slice owns its own `$T`.
- **One command per step.** Following the mistral plan's D-4, each step is a separate command, `make down` runs explicitly last, and there are no `trap`-form chains. Every compose-related command (`make up-test`, `make down`, `docker compose -p ...`, stack-scoped pytest) is prefixed with `COMPOSE_PROJECT_NAME=<literal project name>` (for example `COMPOSE_PROJECT_NAME=bp-s7-1733000000`, the literal fixed in step 0 and recorded in `env.sh`); there is never a bare `export COMPOSE_PROJECT_NAME`. Long legs (`make up-test`, the T1 legs of up to 30 min) run in the background (`run_in_background`) with output to a log file under `$T`, and completion is awaited before the next step.
- **Negative checks are never judged by exit code alone.** Run the negative with `--reporter=junit --outputFile=<file>` and assert from the junit that the SPECIFIC test named for that plant (classifier, literal scan, TC-7.2 test, and so on) has a `<failure` child while the remaining testcases passed. Helper: extract per-testcase status with `uv run python -I` over the junit XML, kept outside the clone.
- **SC: shallow scratch clone.** Steps:
  1. `git clone -q --depth 1 --branch "$BR" "file://$REPO" "$T/c"`. The `file://` form is mandatory and so is `--branch`: the recipe in cfg-2.5 omits `--branch`, and a plain clone checks out the source repo's HEAD branch.
  2. `git -C "$T/c" cat-file -e 726ed3f` and `git -C "$T/c" cat-file -e 58e14d6` must both exit non-zero. This proves the reproduction is real.
  3. `npm --prefix "$T/c/frontend" ci --no-audit --no-fund`.
- **OV: overlay.** Copies the slice's edited files into `$T/c` so they can be tested pre-commit in a history that lacks the base commits.
  1. For each file: `mkdir -p "$T/c/<dir>"` then `cp "$REPO/<file>" "$T/c/<file>"`. A deleted file instead gets `git -C "$T/c" rm -q -- <file>`.
  2. `git -C "$T/c" add -A`.
  3. `git -C "$T/c" -c user.name=scratch -c user.email=scratch@invalid commit -qm overlay`. This is a scratch-only commit, never pushed.
  4. Revert a plant with `git -C "$T/c" reset -q --hard` followed by `git -C "$T/c" clean -fdq -- frontend mock_app`.
- **NAMES.** Extract test names from a junit file with `grep '<testcase' F | grep -oE ' name="[^"]*"' | sort -u`.
- **SHIM.** Two fake `git` binaries for fail-closed checks. A slice that uses them (S3, S4, S5, S7) creates them itself as an explicit step in its own `$T`:
  - `mkdir -p "$T/s128" "$T/s0"`
  - `printf '#!/bin/sh\nexit 128\n' > "$T/s128/git"`
  - `printf '#!/bin/sh\nexit 0\n' > "$T/s0/git"`
  - `chmod +x "$T/s128/git" "$T/s0/git"`
- **NOUV shim.** A uv-less PATH for fail-closed checks; created explicitly by each slice that uses it (S2, S7) in its own `$T`:
  - `mkdir -p "$T/nouv"`
  - `printf '#!/bin/sh\necho "uv: command not found" >&2\nexit 127\n' > "$T/nouv/uv"`
  - `chmod +x "$T/nouv/uv"`
- **COMMIT.**
  - New files: `git add -- <new files>`. Deletions: `git rm -q -- <file>`.
  - Then `git commit -m "<subject>" -m "<body>" -- <exact Files list>`.
  - Never `git commit -a`, never a bare commit, and never unstage the user's entries.
- **HYG, run after every commit (cfg-5.6, cfg-5.13, cfg-5.17).**
  - `git show --name-only --format= HEAD | sort` equals exactly the slice's `Files:` list.
  - `git ls-files frontend/tests/unit/.claude` is empty.
  - Staged-set check (every slice runs in the main checkout): `git diff --cached --name-only | sort` equals EXACTLY the literal user-staged list recorded in the "User-staged set" list above §1 (no additions, no removals), so the user's staged files are untouched and no slice leaves anything of its own staged after its commit.
- **Pytest hygiene.** Any local `uv run pytest` in this feature runs as `env -u COMPOSE_PROJECT_NAME uv run pytest …`. Otherwise `_edge_capture` activates, which is exactly the T0 defect.
- **Changelog.** No slice touches `CHANGELOG.md`. Every slice runs `/implement-slice` with `no-changelog`, and `/merge-ready` Finalization writes the single entry (AC-56, cfg-5.7).

## 3. Implementation plan

### Slice 1: pip-audit gate runs for real, with an inline seeded self-test (tracer)
- **Wave:** 1
- **Tracer:** yes
- **Use cases:** UC-1, UC-1-A1, UC-1-A2, UC-1-E1 to E7, UC-1-EC1 to EC6, UC-5 (pinning/permissions half), UC-5-E3, UC-5-EC2. QA: cfg-1.1, 1.2, 1.3, 1.4, 1.7, 1.9, 1.10, 1.11, 1.12 (evidence half), 1.13, 1.14, 1.15 (ci.yml half), 1.16, 1.17, 1.18, 1.19, 1.20, 5.1, 5.2, 5.3, 5.11, 5.15, plus 1.5 and 1.8 (step-name and commit halves).
- **Files:** `.github/workflows/ci.yml`
- **Changes:** in job `supply-chain`, replace the single step at ci.yml:158-159 (`pip-audit (fail on high severity)`) with three steps placed directly after `uv sync --frozen`. Everything else in the file stays byte-identical, including the npm audit step, `permissions`, `concurrency`, workflow `env` and every `uses:` SHA.
  1. Step named `Export the locked dependency set for pip-audit (hashed pins, workspace members excluded)` with `run: uv export --frozen --no-emit-workspace --all-groups -o "$RUNNER_TEMP/audit-req.txt"`.
  2. Step named `pip-audit gate — any known vulnerability fails (stricter than the former high-only filter; pip-audit 2.10.1 has no severity data)` with `run: uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$RUNNER_TEMP/audit-req.txt"`.
     - The `run:` is a single command with no pipe.
     - One `#` comment states the fail-closed rationale. A second comment says future exceptions go only through pip-audit's ignore-vuln option with a justification comment naming the advisory.
     - Comments must NOT contain the literal tokens `--ignore-vuln`, `--severity`, `with pip-audit`, `|| true` or `continue-on-error`, because cfg-1.7 and cfg-1.11 grep for them.
     - Step names contain no colon-space (they are plain YAML scalars).
  3. Step named `pip-audit self-test — seeded requests==2.19.1 must report PYSEC-2018-28 with exit 1` with this `run: |` block:
     ```
     seed="$RUNNER_TEMP/audit-seed.txt"
     printf 'requests==2.19.1 --hash=sha256:%064d\n' 0 > "$seed"
     set +e
     out="$(uv run --frozen pip-audit --strict --disable-pip --require-hashes --progress-spinner off --requirement "$seed" 2>&1)"
     status=$?
     set -e
     printf '%s\n' "$out"
     if [ "$status" -ne 1 ]; then echo "::error::pip-audit self-test expected exit 1, got $status"; exit 1; fi
     if ! printf '%s\n' "$out" | grep -q 'PYSEC-2018-28'; then echo "::error::pip-audit self-test output lacks PYSEC-2018-28"; exit 1; fi
     echo "pip-audit self-test correctly reports the seeded advisory"
     ```
     `set +e` is needed because the runner's default shell is `bash -e`.
  - No `--with pip-audit`, no `|| true`, no `continue-on-error`. Nothing is added to `uv.lock`.
  - Commit subject: `fix(infra): run pip-audit for real; any known vulnerability now fails the supply-chain gate`. The body states the strictness change (2.10.1 has no severity data, so the fail-closed rule makes every advisory fatal) and the seeded self-test.
- **Verify:** (cfg-1.x / cfg-5.x ids inline)
  0. Step 0 preamble (env.sh; §2).
  1. RED, before editing (reproduces CI): `uv run --with pip-audit pip-audit --strict --severity high; echo "exit=$?"`. Expect exit 2 with `unrecognized arguments: --severity`.
  2. cfg-1.12 evidence: run `uv run --frozen pip-audit --strict --progress-spinner off; echo "exit=$?"`, then the same with `--skip-editable`. Both exit 1 with `Dependency not found on PyPI`. Record the outcome in the slice report; S7 recomputes this evidence itself (step 7 there) rather than depending on it.
  3. Edit ci.yml.
  4. Write `$T/extract.py`:
     ```
     import sys, yaml
     steps = yaml.safe_load(open(sys.argv[1]))["jobs"][sys.argv[2]]["steps"]
     hits = [s for s in steps if s.get("name", "").startswith(sys.argv[3])]
     assert len(hits) == 1, (sys.argv[3], len(hits))
     sys.stdout.write(hits[0]["run"])
     ```
  5. Extract the three committed steps:
     - `uv run python -I "$T/extract.py" .github/workflows/ci.yml supply-chain "Export the locked" > "$T/export.sh"`
     - the same with `"pip-audit gate"` into `$T/audit.sh`
     - the same with `"pip-audit self-test"` into `$T/selftest.sh`
  6. Run the export (cfg-1.1): `RUNNER_TEMP="$T" bash -e "$T/export.sh"; echo "exit=$?"` gives 0. Then:
     - `grep -cE '^[A-Za-z0-9_.-]+==' "$T/audit-req.txt"` gives the pin count (expect 105; record the actual number);
     - `grep -c -e '--hash=sha256:' "$T/audit-req.txt"` is at least the pin count;
     - `grep -ciE '^-e ' "$T/audit-req.txt"` gives 0.
  7. Run the audit (cfg-1.2): `RUNNER_TEMP="$T" bash -e "$T/audit.sh" > "$T/audit.out" 2>&1; echo "exit=$?"` gives 0, and `grep -c 'No known vulnerabilities found' "$T/audit.out"` gives 1.
  8. Run the self-test (cfg-1.3): `RUNNER_TEMP="$T" bash -e "$T/selftest.sh"; echo "exit=$?"` gives 0 and prints `PYSEC-2018-28`.
  9. NEG cfg-1.9 / cfg-1.10 / cfg-5.11(d). Each mutated copy must exit non-zero:
     - `sed 's/uv run --frozen pip-audit/true/' "$T/selftest.sh" > "$T/st-a.sh"`. Fails with "expected exit 1, got 0".
     - `sed 's/uv run --frozen pip-audit/false/'`. Fails with "lacks PYSEC-2018-28".
     - `sed 's/--progress-spinner off/--progress-spinner off --no-such-flag/'`. Exit 2 makes the self-test fail.
     - `sed 's#--requirement "$seed"#--requirement "$seed.missing"#'`. Exit 1 without the advisory makes it fail.
     - Run each with `RUNNER_TEMP="$T" bash -e <copy>; echo "exit=$?"`.
  10. cfg-1.13 (offline/proxy fail-closed, against an EMPTY cache so a warm local cache cannot mask the failure): build a sed-derived copy, never editing the committed step: `sed 's#--requirement "$RUNNER_TEMP/audit-req.txt"#--requirement "$RUNNER_TEMP/audit-req.txt" --cache-dir "'"$T"'/empty-cache"#' "$T/audit.sh" > "$T/audit-offline.sh"` (confirm with `grep -c -e '--cache-dir' "$T/audit-offline.sh"` giving 1). Then `mkdir -p "$T/empty-cache"` and run `HTTPS_PROXY=http://127.0.0.1:9 HTTP_PROXY=http://127.0.0.1:9 RUNNER_TEMP="$T" bash -e "$T/audit-offline.sh"; echo "exit=$?"`, which must be non-zero. The audit-req.txt from step 6 is still in `$T`.
  11. cfg-1.19: run `uv pip list --format=freeze > "$T/b.txt"`, then step 8, then `uv pip list --format=freeze > "$T/a.txt"`, then `diff "$T/b.txt" "$T/a.txt"`. The diff exits 0.
  12. Static checks:
      - cfg-1.11: `awk '/^  supply-chain:/{f=1} f' .github/workflows/ci.yml | grep -nE -e '--severity' -e 'continue-on-error' -e 'with pip-audit' -e '\|\| true'` exits 1. Positive control: `printf 'run: pip-audit --severity high || true\n' | grep -E -e '--severity' -e '\|\| true'` exits 0.
      - cfg-1.7: `grep -n -e '--ignore-vuln' .github/workflows/ci.yml` exits 1.
      - cfg-1.18: `grep -c '|' "$T/audit.sh"` gives 0.
      - cfg-1.17: `uv run --frozen pip-audit --version` prints 2.10.1.
      - cfg-1.17 / cfg-1.20: `git diff --exit-code -- uv.lock` exits 0; `git ls-files | grep -ci audit-req` gives 0; `grep -c 'RUNNER_TEMP' .github/workflows/ci.yml` is at least 2.
      - cfg-1.5 / cfg-1.16: `grep -niE 'any known vuln' .github/workflows/ci.yml` hits.
      - cfg-1.15: `npm --prefix frontend audit --audit-level=high; echo "exit=$?"` gives 1. This is informational only; record the counts for S7.
  13. cfg-5.1: `grep -nE '^\s*-?\s*uses:' .github/workflows/ci.yml | grep -vE '@[0-9a-f]{40}'` returns no lines.
  14. cfg-5.2: `diff <(git show main:.github/workflows/ci.yml | grep -oE 'uses: [^ ]+' | sort -u) <(grep -oE 'uses: [^ ]+' .github/workflows/ci.yml | sort -u)` exits 0.
  15. cfg-5.3: `git diff main -U0 -- .github/workflows/ci.yml | grep -nE -e 'permissions' -e 'contents:' -e 'write' -e 'pull_request_target' -e 'secrets\.' -e 'COMPOSE_PROJECT_NAME' -e 'timeout-minutes'` exits 1.
  16. cfg-5.15: `uv run python -I -c 'import sys,yaml; yaml.safe_load(open(sys.argv[1]))' .github/workflows/ci.yml` exits 0. Also run `actionlint` if installed.
  17. COMMIT, then HYG.
- **Done when:** all of the following hold.
  - The three steps extracted from the committed ci.yml run locally as follows: export exits 0 with 105 hashed pins; the gate exits 0 and prints `No known vulnerabilities found`; the self-test exits 0.
  - All four mutated self-test copies exit non-zero.
  - The supply-chain job contains none of `--severity`, `--with pip-audit`, `|| true`, `continue-on-error`, `--ignore-vuln`.
  - The `uses:` set and `uv.lock` are unchanged versus `main`.
  - The commit contains exactly `.github/workflows/ci.yml`.
- **Pre-review:** security (`.github/workflows/` is a sensitive path; NFR-32)

### Slice 2: t1-ui-smoke sets up Python and uv before vitest
- **Wave:** 2
- **Use cases:** UC-2 step 4, UC-2-E3, UC-2-EC7, UC-5-A1, UC-5-E1, UC-5-E2, UC-5-EC1, UC-5-EC2. QA: cfg-2.4, 2.6, 2.18 (local half), 5.1, 5.2, 5.3, 5.8, 5.9, 5.10, 5.14, 5.15, 2.31 (ci.yml half).
- **Files:** `.github/workflows/ci.yml`
- **Changes:**
  - In job `t1-ui-smoke` only, reorder the steps to: `checkout` → `setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0` (same `with: python-version: "3.12"`) → `run: pip install uv==0.13.6` → `run: uv sync --frozen` → `setup-node@949feb…` (unchanged block) → `run: npm --prefix frontend ci --no-audit --no-fund` → `UI component tests (vitest)` → `run: uv run playwright install chromium` → stack up → TC-A.01 → teardown → upload.
  - The three Python/uv steps are moved. The later copies are removed, so each occurs exactly once.
  - One optional `#` comment line may be added above `setup-python`: "Python + uv precede vitest: TC-11.9 runs make lint inside the unit suite".
  - No new action, no `astral-sh/setup-uv`. No change to `fetch-depth`, `persist-credentials`, `permissions`, `timeout-minutes: 60`, `concurrency` or workflow `env`.
  - Commit subject: `fix(infra): set up Python and uv before vitest in t1-ui-smoke so make lint can run`.
- **Verify:**
  0. Step 0 preamble (env.sh; §2).
  1. Write `$T/order.py`:
     ```
     import sys, yaml
     job = yaml.safe_load(open(sys.argv[1]))["jobs"]["t1-ui-smoke"]; steps = job["steps"]
     def idx(p):
         h = [i for i, s in enumerate(steps) if p(s)]; assert len(h) == 1, h; return h[0]
     py = idx(lambda s: s.get("uses", "").startswith("actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"))
     uv = idx(lambda s: s.get("run", "").strip() == "pip install uv==0.13.6")
     sy = idx(lambda s: s.get("run", "").strip() == "uv sync --frozen")
     nd = idx(lambda s: s.get("uses", "").startswith("actions/setup-node@"))
     ci = idx(lambda s: "npm --prefix frontend ci" in s.get("run", ""))
     vt = idx(lambda s: s.get("run", "").strip() == "npm --prefix frontend test")
     assert py < uv < sy < nd < ci < vt, (py, uv, sy, nd, ci, vt)
     assert job["timeout-minutes"] == 60
     print("order ok", py, uv, sy, nd, ci, vt)
     ```
  2. RED: `uv run python -I "$T/order.py" .github/workflows/ci.yml` raises AssertionError on the current order.
  3. RED cfg-2.18: first create the NOUV shim (explicit step, §2 NOUV shim: `mkdir -p "$T/nouv"`, write `$T/nouv/uv` as a script that prints `uv: command not found` to stderr and exits 127, `chmod +x`). Then:
     - `PATH="$T/nouv:$PATH" npm --prefix frontend test -- tests/unit/gate_commands.test.ts -t "make lint"; echo "exit=$?"` is non-zero.
  4. GREEN cfg-2.18: `npm --prefix frontend test -- tests/unit/gate_commands.test.ts -t "make lint"; echo "exit=$?"` gives 0.
  5. Edit ci.yml.
  6. cfg-2.4: `uv run python -I "$T/order.py" .github/workflows/ci.yml` prints `order ok`. Positive control: `git show HEAD:.github/workflows/ci.yml > "$T/before.yml"` followed by `uv run python -I "$T/order.py" "$T/before.yml"` must fail.
  7. cfg-5.8, pure relocation: `diff <(git diff HEAD -U0 -- .github/workflows/ci.yml | grep -E '^-[^-]' | grep -vE '^-\s*#' | cut -c2- | sort) <(git diff HEAD -U0 -- .github/workflows/ci.yml | grep -E '^\+[^+]' | grep -vE '^\+\s*#' | cut -c2- | sort)` exits 0.
  8. cfg-2.6 / cfg-5.3 / cfg-5.14: `git diff HEAD -U0 -- .github/workflows/ci.yml | grep -nE -e 'timeout-minutes' -e 'fetch-depth' -e 'persist-credentials' -e 'permissions' -e 'contents:' -e 'write' -e 'concurrency' -e 'cancel-in-progress' -e 'COMPOSE_PROJECT_NAME' -e 'secrets\.'` exits 1.
  9. Pinning checks: cfg-5.1 and cfg-5.2, as in S1 steps 13 and 14.
  10. NEG cfg-5.9 / cfg-5.10:
      - `cp .github/workflows/ci.yml "$T/plant.yml"`, then append `      - uses: actions/checkout@v4` and `      - uses: astral-sh/setup-uv@main`. Both the cfg-5.1 grep and the cfg-5.2 set-diff, run against `$T/plant.yml`, detect them.
      - In a second copy, `sed 's/  contents: read/  contents: write/'`. `diff .github/workflows/ci.yml "$T/plant2.yml" | grep -c 'contents: write'` gives at least 1, so the cfg-5.3 grep would hit.
  11. cfg-5.15: YAML parse exits 0.
  12. `git diff main --stat -- .github/workflows/nightly.yml` is empty.
  13. COMMIT, then HYG.
- **Done when:**
  - `order.py` passes on HEAD and fails on the S1-era copy.
  - The `t1-ui-smoke` diff is a pure relocation, with removed and added multisets equal apart from at most one comment line.
  - `make lint` inside gate_commands fails without uv and passes with uv synced.
  - No timeout, permissions, fetch-depth, concurrency or env hunk exists.
  - The commit contains exactly `.github/workflows/ci.yml`.
- **Pre-review:** security (sensitive path; NFR-32, UC-5-A1)

### Slice 3: TC-7.2 (mistral) re-anchored to a committed manifest and generator; TC-7.3 (mistral) retired
- **Wave:** 2
- **Use cases:** UC-2-A1, UC-2-E1, UC-2-E2 (items 3 and 5), UC-2-E5, UC-2-E6, UC-2-EC4, UC-2-EC6, UC-2-EC12, UC-3-A1. QA: cfg-2.2, 2.3, 2.7, 2.8, 2.9 (authoring half), 2.15, 2.17, 2.20 (code half), 2.21, 2.22, 2.27, 2.29, 3.13, 5.12 (artifact half).
- **Files:** `frontend/tests/unit/mock_freeze_guards.test.ts`, `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json [new]`, `frontend/tests/tools/gen_mock_freeze_manifest.mjs [new]`
- **Changes:**
  - **Generator** (`gen_mock_freeze_manifest.mjs`, plain ESM Node, stdlib only):
    - ROOT is resolved from its own file location (`new URL("../../..", import.meta.url)`), never from git.
    - Its ONLY git invocation is `spawnSync("git", ["cat-file", "-p", \`726ed3f:${rel}\`], {cwd: ROOT})`, with the base pinned as a constant (no `--base` flag; UC-2-E5).
    - It first runs `cat-file -p 726ed3f:mock_app/src/mock_app/ui/templates` (tree listing) and refuses with a non-zero exit, writing nothing, if that fails or if the listing does not hold exactly 15 blob entries.
    - It reads each blob with `cat-file -p`. It does no filesystem read of worktree templates.
    - The strip regex is `/<style\b[^>]*>[\s\S]*?<\/style>/gi`. Hashes are sha256 hex over the UTF-8 of the style-stripped text.
    - It writes `{ "base": "726ed3f", "generator": "frontend/tests/tools/gen_mock_freeze_manifest.mjs", "templatesDir": "mock_app/src/mock_app/ui/templates", "stripRegex": {"source": …, "flags": "gi"}, "baseStyleBlocks": <count in base.html at base>, "baseStyleBlockSha256": …, "templates": [{"path", "strippedSha256"}…15, sorted] }`.
    - Output is 2-space JSON with a trailing newline and no timestamps or absolute paths, so it is deterministic.
    - Optional `--out <path>`. The write is atomic: temp file, then rename, only after all reads succeed.
  - **Test, TC-7.2 legs.** Delete `git()`, `baseBlob`, `baseTemplates` and every git call. Read the manifest via `fs.readFileSync` + `JSON.parse`. Keep the `[TC-7.2]` describe and ALL TC-7.2 titles unchanged.
    1. 15 manifest templates including base.html; `baseStyleBlocks === 1`; worktree base.html has exactly 1 style block.
    2. Every manifest template's worktree stripped sha256 equals `strippedSha256`.
    3. The templates dir listing equals the manifest's path set, so nothing was added or removed.
    4. Negative control, unchanged in intent but now run against the worktree base.html (whose stripped hash equals the manifest): the wrapper, text and attr tweaks change the stripped hash; a style-only edit does not.
    5. The restyle exists: the worktree style-block sha256 differs from `baseStyleBlockSha256`.
    6. The warm-paper `--bg` test is unchanged.
    7. NEW: `STYLE_BLOCK_RE.source` and `.flags` equal `manifest.stripRegex`.
    8. NEW, in-memory: a pure `freezeViolations(manifest, listing, read)` (signature pinned; `listing` = the templates directory listing, `read` = per-template content reader) reports a mutated sha, a missing template and an extra 16th template. Leg 2 (byte-identity) checks manifest entries only; the added or removed file is caught by the listing check (leg 3), so plant (c)'s expected set stays {listing, TC-7.7 15-template scan}.
  - **Test, TC-7.3.** Delete the `[TC-7.3]` describe (5 tests: hunk-parser self-check, file-set, hunk-range, tests/mock_app empty diff, router/verify/testing empty diff) together with `hunks`, `isInsideStyleRange` and `STYLE_FIRST/LAST_LINE`. No `.skip` or stub.
  - **Test, TC-7.7.** Untouched.
  - **Header comment.** Updated to name the manifest anchor and the ci-first-green retirement. The only remaining `726ed3f` occurrences are in comments, the manifest filename constant, and the unchanged `[TC-7.2]` describe/test title strings (which are junit-name carriers and are deliberately NOT renamed); all of these are documentation/provenance, never executable git input. The header comment must NOT use the bracketed `[TC-7.3]` form (write "TC-7.3" without brackets), because S6 Verify 4 greps for `\[TC-7.3\]` and requires zero hits.
  - Commit subject: `test(ui): re-anchor the mock-freeze guard to a committed 726ed3f manifest; retire the TC-7.3 base-diff audits`. The body gives the reason (feature-scoped audit, absent base in depth-1 CI) and the precedent 914a31e.
- **Verify:**
  0. Step 0 preamble (env.sh), then create the SHIM dirs (explicit step, §2 SHIM: `$T/s128/git` exits 128, `$T/s0/git` exits 0, both `chmod +x`).
  1. SC (clone the pre-change HEAD).
  2. RED: `npm --prefix "$T/c/frontend" test -- tests/unit/mock_freeze_guards.test.ts --reporter=junit --outputFile="$T/before.xml"; echo "exit=$?"` is non-zero (TC-7.2 ×5 and TC-7.3 ×2 fail, as in CI).
  3. Implement. Run `node frontend/tests/tools/gen_mock_freeze_manifest.mjs; echo "exit=$?"`, which gives 0.
  4. Determinism: `node frontend/tests/tools/gen_mock_freeze_manifest.mjs --out "$T/regen.json"` then `cmp "$T/regen.json" frontend/tests/unit/fixtures/mock_freeze_726ed3f.json`. The cmp exits 0 (base equals manifest).
  5. cfg-2.7: `node -e 'const m=JSON.parse(require("fs").readFileSync(process.argv[1],"utf8")); if(m.templates.length!==15||m.baseStyleBlocks!==1||!/^[0-9a-f]{64}$/.test(m.baseStyleBlockSha256)||!m.templates.every(t=>/^[0-9a-f]{64}$/.test(t.strippedSha256))||m.stripRegex.flags!=="gi") process.exit(1)' frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` exits 0.
  6. cfg-2.7 / cfg-2.20: `grep -nE 'spawnSync|execFileSync|execSync' frontend/tests/tools/gen_mock_freeze_manifest.mjs` finds exactly one call site of `spawnSync`/`execFileSync` (excluding the import line), whose argv starts with `"cat-file", "-p"`. `grep -nE 'readFileSync|readdirSync' frontend/tests/tools/gen_mock_freeze_manifest.mjs` gives no hits.
  7. cfg-2.9: `npm --prefix frontend test -- tests/unit/mock_freeze_guards.test.ts` exits 0. Together with step 4 this shows worktree = manifest = base for all 15 templates. Print the 15-row hash table (`node -e` of the manifest's `path`/`strippedSha256` pairs) into the slice report as a record; S7 recomputes it from the full checkout (which has both base commits) rather than depending on this note.
  8. OV with the 3 Files. GREEN: `npm --prefix "$T/c/frontend" test -- tests/unit/mock_freeze_guards.test.ts --reporter=junit --outputFile="$T/after.xml"; echo "exit=$?"` gives 0.
  9. cfg-2.29: compare NAMES of `$T/before.xml` and `$T/after.xml` with `comm`. The removed set is exactly the 5 TC-7.3 names. Every `[TC-7.7]` name is unchanged. ALL TC-7.2 titles are unchanged (every former `[TC-7.2]` name is still present).
  10. cfg-2.7 refusal: `node "$T/c/frontend/tests/tools/gen_mock_freeze_manifest.mjs" --out "$T/refused.json"; echo "exit=$?"` is non-zero. `test ! -e "$T/refused.json"` passes. `git -C "$T/c" status --porcelain -- frontend/tests/unit/fixtures` is empty.
  11. NEG cfg-2.15 in `$T/c`. Each plant is run with `--reporter=junit --outputFile="$T/neg-<x>.xml"` and asserted from the junit by an EXACT EXPECTED-FAILURE SET: the set of failing testcase names must equal exactly the set listed for that plant, and every other testcase (the remaining TC-7.2 and TC-7.7 tests included) passes. Exit code alone, or "non-zero", is not accepted. Names below abbreviate the real titles in `mock_freeze_guards.test.ts` (all prefixed `[TC-7.2]` or `[TC-7.7]`); the TC-7.7 tests are untouched by S3 and assert `tpls.length == 15` (the "zero <link rel=stylesheet> ..." test) and "base.html has exactly one style block ..." (the Jinja-closure test).
      - (a) planted DOM tweak in a template: `printf '<div>x</div>\n' >> "$T/c/mock_app/src/mock_app/ui/templates/dashboard.html"`. Expected failing set: {TC-7.2 "every template, style block stripped, is byte-identical to its baseline" (byte-identity)}.
      - (b) `rm "$T/c/mock_app/src/mock_app/ui/templates/mfa.html"`. Expected failing set: {TC-7.2 byte-identity, TC-7.2 "no template was added or removed under the templates dir" (listing), TC-7.7 "zero <link rel=stylesheet> and zero @import/url() subresources in any mock template" (15-template scan)}.
      - (c) `cp "$T/c/mock_app/src/mock_app/ui/templates/login.html" "$T/c/mock_app/src/mock_app/ui/templates/extra.html"`. Expected failing set: {TC-7.2 listing, TC-7.7 15-template scan}.
      - (d) `printf '<style>a{}</style>\n' >> "$T/c/mock_app/src/mock_app/ui/templates/base.html"`. Expected failing set: {TC-7.2 "baseline enumerates the 15 templates and base.html carries exactly one <style> block" (single-style-block), TC-7.2 byte-identity, TC-7.7 "base.html has exactly one style block and zero Jinja tags ..."}.
      - If the real failing set differs from a listed set (for example because the new manifest-based tests are structured differently from the prescribed legs), the slice reconciles: it records the ACTUAL failing set and the reason in the slice report and in `.claude/scratchpad.md`, and carries it into the S7 findings doc (§3 classification and §5 provenance). It does NOT edit this plan file (committed in the bootstrap commit and in no slice's Files). It never relaxes the assertion to "non-zero exit" or "at least the named test".
      - Revert after each plant with `git -C "$T/c" checkout -- mock_app && git -C "$T/c" clean -fdq -- mock_app`, then confirm `git -C "$T/c" status --porcelain -- mock_app` is empty before the next plant.
  12. NEG cfg-2.8, on the manifest `"$T/c/frontend/tests/unit/fixtures/mock_freeze_726ed3f.json"` (absolute path). (a) A `sed -i ''` mutating `stripRegex.source` in that file, run with `--outputFile="$T/neg-12a.xml"`: the regex-tripwire test must be the failing one, with the rest passing. Then `git -C "$T/c" checkout -- frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` and confirm `git -C "$T/c" status --porcelain --untracked-files=no -- frontend/tests` is empty. (b) Flip the first hex digit of one `strippedSha256` in the same file, run with `--outputFile="$T/neg-12b.xml"`: the byte-identity test must be the failing one, with the rest passing. Then the same `git checkout` and the same empty-status check. Step 13 therefore runs on an unmutated manifest.
  13. cfg-2.17: `PATH="$T/s128:$PATH" npm --prefix "$T/c/frontend" test -- tests/unit/mock_freeze_guards.test.ts` exits 0. The test has no git dependency left.
  14. cfg-2.3 / cfg-2.22: the check forbids only EXECUTABLE git invocations or fixtures that dereference a historical SHA; it does NOT forbid the SHA text. `grep -nE '726ed3f' frontend/tests/unit/mock_freeze_guards.test.ts` may hit comment lines, the manifest-filename constant, and the unchanged `[TC-7.2]` describe/test title strings (junit-name carriers, deliberately not renamed), all accepted as documentation. The real check inspects the git argument lists: `grep -nE 'spawnSync|execFileSync|execSync' frontend/tests/unit/mock_freeze_guards.test.ts` must give no hits at all, and no string in any such call (there are none) may contain `726ed3f` or `58e14d6`.
  15. cfg-5.12: `grep -nE -e '/Users/' -e '/home/' -e 'ghp_' -e 'AKIA' -e 'BEGIN [A-Z ]*PRIVATE' -e 'Bearer ' frontend/tests/unit/fixtures/mock_freeze_726ed3f.json frontend/tests/tools/gen_mock_freeze_manifest.mjs` exits 1.
  16. cfg-2.21: `npm --prefix frontend test; echo "exit=$?"` gives 0 with 0 failed. `npm --prefix frontend run lint` and `npm --prefix frontend run typecheck` both exit 0.
  17. COMMIT (`git add` the two new files), then HYG.
- **Done when:**
  - The re-anchored file passes in the scratch clone that lacks 726ed3f and fails on each of plants (a) to (d) and both manifest mutations.
  - The generator refuses without writing when the base is absent, and reproduces the committed manifest byte-for-byte when the base is present.
  - Exactly the 5 TC-7.3 tests are gone and every TC-7.2 and TC-7.7 title survives (titles that contain the text `726ed3f` are accepted: no executable git call or fixture dereferences a historical SHA).
  - The full local suite, lint and typecheck are green.
  - The commit contains exactly the 3 Files.
- **Pre-review:** architect (new durable-anchor mechanism; UC-2-E5 provenance)

### Slice 4: TC-2.5(b) and TC-10.5 (mistral) re-anchored to working-tree scans
- **Wave:** 2
- **Use cases:** UC-2-A2, UC-2-E1, UC-2-E2 (items 1, 2 and 5), UC-2-E6, UC-2-EC11, UC-3-A1. QA: cfg-2.3, 2.10, 2.13, 2.14, 2.17, 2.21, 2.22, 2.34, 3.13.
- **Files:** `frontend/tests/unit/color_purity.test.ts`, `frontend/tests/unit/contrast_matrix.test.ts`
- **Changes:**
  - **color_purity.test.ts.**
    - Remove `BASE` and `gitDiffLines()`.
    - Add `worktreeLines()`. It runs `spawnSync("git", ["ls-files", "-co", "--exclude-standard", "-z", "--", "frontend/src"], {cwd: ROOT, encoding: "utf8", maxBuffer: 64 MiB})`.
    - It asserts `status === 0` (FR-106) and asserts the list contains `frontend/src/styles/tokens.css`, so an empty but successful output cannot pass.
    - It skips paths that no longer exist and files containing a NUL byte, then yields every line of every file. This is a superset of the old added-lines scan.
    - Factor the literal check into a pure `orangeRedLiterals(lines)`.
    - Test (b) keeps its token-stats leg verbatim and runs `orangeRedLiterals(worktreeLines())`, expecting `[]`.
    - NEW test "(fixture) the literal scan is live": `orangeRedLiterals([{file:"x.css", line:"color: #e8590c"}])` has length 1, and a teal literal gives `[]`.
    - The header comment is updated to describe the scope and the ci-first-green re-anchor.
    - The `[TC-2.5]` and `[TC-2.6]` describe titles keep their tags.
  - **contrast_matrix.test.ts.**
    - Remove `BASE` and the `git diff BASE...HEAD` leg.
    - Add `worktreeFrontendPaths()` using `git ls-files -co --exclude-standard -z -- frontend`. It asserts status 0 and that the list contains `frontend/src/styles/tokens.css` and `frontend/package.json`.
    - Add a pure `parallelPipelineOffenders(paths)` with the same basename regex (`tailwind.config.`, `postcss.config.`, `.postcssrc`, `.scss`/`.sass`, `^tokens.*\.css$`) that excludes exactly `frontend/src/styles/tokens.css`.
    - The re-anchored test, retitled "no parallel CSS pipeline or second token surface exists in the working tree", expects `[]`.
    - NEW test "(fixture) the pipeline classifier refuses planted configs": `frontend/postcss.config.mjs`, `frontend/tailwind.config.ts`, `frontend/src/styles/tokens.dark.css` and `frontend/src/app/x.scss` are each flagged; `["frontend/src/styles/tokens.css"]` gives `[]`.
    - All other TC-10.2 and TC-10.5 tests are untouched.
  - Commit subject: `test(ui): re-anchor TC-2.5(b) and TC-10.5 scans from the 726ed3f diff to the working tree`.
- **Verify:**
  0. Step 0 preamble (env.sh), then create the SHIM dirs (explicit step, §2 SHIM: `$T/s128/git` exits 128, `$T/s0/git` exits 0, both `chmod +x`).
  1. SC. RED: `npm --prefix "$T/c/frontend" test -- tests/unit/color_purity.test.ts tests/unit/contrast_matrix.test.ts --reporter=junit --outputFile="$T/before.xml"; echo "exit=$?"` is non-zero (2 failing, as in CI).
  2. Implement. Locally (dirty tree with the user's staged files and `.claude/`, cfg-2.34 dirty-tree half): `npm --prefix frontend test -- tests/unit/color_purity.test.ts tests/unit/contrast_matrix.test.ts` exits 0.
  3. cfg-2.10: run `git diff -- frontend/tests/unit/color_purity.test.ts frontend/tests/unit/contrast_matrix.test.ts` and confirm every previous `expect(` survives or is replaced by an equal-or-stronger assertion. code-reviewer confirms this.
  4. OV (the scratch clone `$T/c`; never a worktree or merge into the main checkout). GREEN: the same command in `$T/c` with `--outputFile="$T/after.xml"` exits 0. NAMES diff shows no former test name missing other than the retitled TC-10.5 scan.
  5. NEG cfg-2.13: `printf 'a{color:#e8590c}\n' > "$T/c/frontend/src/__planted__.css"`. Then run `npm --prefix "$T/c/frontend" test -- tests/unit/color_purity.test.ts --reporter=junit --outputFile="$T/neg-5.xml"`. Assert from the junit that the literal-scan test (the TC-2.5(b) "orange/red literal" scan over the working tree) has a `<failure` and every other testcase (including "(fixture) the literal scan is live") passed. Exit code alone is not accepted. Remove the file with `rm -f "$T/c/frontend/src/__planted__.css"` and re-run: exit 0 and no failures.
  6. NEG cfg-2.14: plant `"$T/c/frontend/postcss.config.mjs"`, then `"$T/c/frontend/tailwind.config.ts"`, then `"$T/c/frontend/src/styles/tokens.dark.css"` (for example `printf 'export default {}\n' > "$T/c/frontend/postcss.config.mjs"`, and the same `export default {}` content for `tailwind.config.ts`, so a config-load error cannot masquerade as the named test failing; `tokens.dark.css` takes `printf ':root{}\n'`; absolute paths only, since cwd resets between Bash calls), one at a time, each run with `--reporter=junit --outputFile="$T/neg-6-<n>.xml"`. Assert from the junit that exactly the retitled "no parallel CSS pipeline or second token surface exists in the working tree" test failed and the classifier fixture test and all other TC-10.2 / TC-10.5 tests passed. Revert each plant with `rm -f` on the same absolute `"$T/c/..."` path (or `git -C "$T/c" clean -fdq -- frontend`), confirm `git -C "$T/c" status --porcelain -- frontend` is empty; after each revert: exit 0 and no failures.
  7. NEG cfg-2.34 ignored half: `echo 'frontend/src/__ignored__.css' >> "$T/c/.git/info/exclude"` and `printf 'a{color:#e8590c}\n' > "$T/c/frontend/src/__ignored__.css"`. color_purity still exits 0.
  8. cfg-2.17: `PATH="$T/s128:$PATH" npm --prefix "$T/c/frontend" test -- tests/unit/color_purity.test.ts tests/unit/contrast_matrix.test.ts` is non-zero (the scan tests fail). `PATH="$T/s0:$PATH"` with the same command is also non-zero (the anchor assertion fails on empty output).
  9. cfg-2.3 / cfg-2.22: `grep -nE '726ed3f|58e14d6' frontend/tests/unit/color_purity.test.ts frontend/tests/unit/contrast_matrix.test.ts` hits comments only. Every `spawnSync("git"` site is followed by a status assertion.
  10. cfg-3.13: `grep -c '\[TC-2.5\]' frontend/tests/unit/color_purity.test.ts` and `grep -c '\[TC-10.5\]' frontend/tests/unit/contrast_matrix.test.ts` are each at least 1.
  11. Full suite, lint and typecheck, as in S3 step 16.
  12. COMMIT, then HYG.
- **Done when:**
  - Both files pass in the clone without the base and on the dirty local tree.
  - The planted `#e8590c`, postcss, tailwind and tokens.dark plants each fail, while gitignored plants and `tokens.css` alone pass.
  - Both the exit-128 and exit-0-empty git shims fail the scan tests.
  - Full suite, lint and typecheck are green.
  - The commit contains exactly the 2 Files.
- **Pre-review:** none

### Slice 5: vt_guard frozen-file tests retired; TC-12.6 (ui-m) pinned to inline sha256 values
- **Wave:** 2
- **Use cases:** UC-2-A3, UC-2-E1, UC-2-E2 (items 4 and 5), UC-2-E4, UC-2-E6, UC-2-E8, UC-2-EC5, UC-2-EC6, UC-2-EC10, UC-3-A1. QA: cfg-2.2, 2.3, 2.11, 2.16, 2.17, 2.19 (test half), 2.21, 2.22, 2.23, 2.27, 2.29, 3.13.
- **Files:** `frontend/tests/unit/vt_guard.test.ts`, `frontend/tests/unit/eslint_style_guard.test.ts`
- **Changes:**
  - **vt_guard.test.ts.**
    - Delete the `[TC-10.4] (mistral S7 view-transition guard) frozen files` describe (the `test.each` over the 4 files) and the `BASE` constant.
    - In `scannedSources()`, assert `r.status === 0` on the `git status` call. This is FR-106; today the exit status is ignored.
    - The "existing eslint style/danger guards … unmodified" test keeps its per-file `status === 0` assertion vs HEAD.
    - The header tag note is updated: `diff_guards.test.ts` is retired by ci-first-green, and the D-8 junit-filtering rule stands.
    - Every other TC-10.4 test (22) is untouched.
  - **eslint_style_guard.test.ts.**
    - Remove the `spawnSync` import, `BASE` and `baseBlob`.
    - Add `PINNED_SHA256` for `frontend/tests/unit/eslint_guard.test.ts` and `frontend/tests/unit/fixtures/DangerousFixture.tsx`. The values are computed at authoring from `git cat-file -p 58e14d6:<path> | shasum -a 256` and must equal `shasum -a 256 <path>`. If either pair differs, stop: that is a Rule 4 escalation, because the guard has already drifted.
    - Add a pure `pinMismatches(read: (rel) => Buffer)` that hashes raw bytes.
    - The third test is retitled "…match the sha256 pinned from the 58e14d6 blobs (mirror, never modify)" and expects `[]`.
    - NEW test "(fixture) the pin is live: a one-byte tamper of either file is detected": append 0x20 in memory and expect a mismatch for that file.
    - SHA text (`58e14d6`) is accepted in comments, provenance constants and the retitled test title string; it is documentation, not git input. The file has no git call at all, so no `spawnSync`/`execFileSync`/`execSync` argument list can contain `726ed3f` or `58e14d6`. The `[TC-12.6]` describe is unchanged.
  - Commit subject: `test(ui): pin TC-12.6 to inline sha256 of the 58e14d6 guard blobs; retire vt_guard frozen-file base diffs`. The body gives the reason: the S7-only freeze would block legitimate dependency and CSP changes, the FR-89 guard survives, and the precedent is 914a31e.
- **Verify:**
  0. Step 0 preamble (env.sh), then create the SHIM dirs (explicit step, §2 SHIM: `$T/s128/git` exits 128, `$T/s0/git` exits 0, both `chmod +x`).
  1. SC. RED: `npm --prefix "$T/c/frontend" test -- tests/unit/vt_guard.test.ts tests/unit/eslint_style_guard.test.ts --reporter=junit --outputFile="$T/before.xml"; echo "exit=$?"` is non-zero (4 + 1 fail, as in CI).
  2. cfg-2.11 authoring:
     - `git cat-file -p 58e14d6:frontend/tests/unit/eslint_guard.test.ts | shasum -a 256` equals `shasum -a 256 frontend/tests/unit/eslint_guard.test.ts`.
     - The same equality holds for `frontend/tests/unit/fixtures/DangerousFixture.tsx`.
     - Record the four values in the slice report; S7 recomputes them from the full checkout (which has 58e14d6) rather than depending on this note.
  3. Implement. `npm --prefix frontend test -- tests/unit/eslint_style_guard.test.ts` exits 0.
  4. cfg-2.23, red window: `npm --prefix frontend test -- tests/unit/vt_guard.test.ts; echo "exit=$?"` is non-zero, with exactly one failure: the "existing eslint style/danger guards … unmodified" test. This is the expected uncommitted window (UC-2-E8).
  5. OV. GREEN: the same command as step 1 in `$T/c` with `--outputFile="$T/after.xml"` exits 0. (The OV commit makes the HEAD-diff test pass.)
  6. cfg-2.29: compute the NAMES diff (`comm`) separately per file. Scoped to vt_guard's classname/file (`vt_guard.test.ts`), the removed set is exactly the 4 vt_guard frozen-file names and all other `[TC-10.4]` names are present. For `eslint_style_guard.test.ts`, list its expected change separately: the third test is retitled to "...match the sha256 pinned from the 58e14d6 blobs (mirror, never modify)" (old title removed, new title added) and the "(fixture) the pin is live" test is added; no other name changes.
  7. NEG cfg-2.16, all paths absolute under `$T/c` (cwd resets between Bash calls; never touch the main checkout): `printf ' ' >> "$T/c/frontend/tests/unit/fixtures/DangerousFixture.tsx"`, then run `eslint_style_guard.test.ts` with `--reporter=junit --outputFile="$T/neg-7a.xml"`; assert the pin-match test (the retitled third test) has a `<failure` and the "(fixture) the pin is live" test and the remaining testcases passed. Revert with `git -C "$T/c" checkout -- frontend/tests/unit/fixtures/DangerousFixture.tsx`. Repeat with `printf ' ' >> "$T/c/frontend/tests/unit/eslint_guard.test.ts"` (`$T/neg-7b.xml`), same assertion, reverting with `git -C "$T/c" checkout -- frontend/tests/unit/eslint_guard.test.ts`. Confirm `git -C "$T/c" status --porcelain -- frontend/tests` is empty after each revert. Exit code alone is not accepted.
  8. cfg-2.17: `PATH="$T/s128:$PATH" npm --prefix "$T/c/frontend" test -- tests/unit/vt_guard.test.ts` is non-zero (the git-using tests fail). `PATH="$T/s128:$PATH"` on `eslint_style_guard.test.ts` exits 0 (no git).
  9. cfg-2.19 test half: `npm --prefix frontend test -- tests/unit/eslint_guard.test.ts tests/unit/eslint_style_guard.test.ts` exits 0.
  10. cfg-2.3 / cfg-2.22: `grep -nE '726ed3f|58e14d6' frontend/tests/unit/vt_guard.test.ts frontend/tests/unit/eslint_style_guard.test.ts` may hit comments, provenance constants and test-title strings, including the retitled "...match the sha256 pinned from the 58e14d6 blobs (mirror, never modify)" title (SHA text is accepted as documentation). The real check is on git invocations: `grep -nE 'spawnSync|execFileSync|execSync' frontend/tests/unit/eslint_style_guard.test.ts` gives no hits, and no `spawnSync`/`execFileSync`/`execSync` argument list in `vt_guard.test.ts` contains `726ed3f` or `58e14d6`.
  11. Lint and typecheck exit 0.
  12. COMMIT, then HYG.
  13. Post-commit full run (cfg-2.23, mandated by FR-100's commit-then-full-suite sequencing): `git status --porcelain --untracked-files=no -- frontend/tests` is empty (tracked-file cleanliness only; the untracked `frontend/tests/unit/.claude/` artifacts are not ignored and would make a plain status non-empty), then `npm --prefix frontend test; echo "exit=$?"` gives 0. If it is red, fix forward with a follow-up commit. No amend, no rebase.
- **Done when:**
  - Both files pass in the clone without 58e14d6 and 726ed3f.
  - Exactly 4 vt_guard tests are removed and 22 TC-10.4 tests survive.
  - A one-byte tamper of either pinned file fails TC-12.6, and the inline constants equal both the 58e14d6 blob hashes and the worktree hashes.
  - The exit-128 shim fails vt_guard's git tests.
  - The post-commit full suite is green with no modified or staged tracked file under `frontend/tests` (the untracked `frontend/tests/unit/.claude/` artifacts are ignored by design).
  - The commit contains exactly the 2 Files.
- **Pre-review:** security (recommended; tamper tripwire on the C12 / react/no-danger guard)

### Slice 5b: diff_guards.test.ts retired (phantom pass, ui-m TC-1.6 and TC-10.4)
- **Wave:** 2
- **Use cases:** UC-2-E7, UC-2-EC4, UC-3-A2 (adopted branch). QA: cfg-2.2, 2.22, 2.27, 3.14 (state half).
- **Files:** `frontend/tests/unit/diff_guards.test.ts [delete]`
- **Changes:**
  - Delete the file whole. No stub.
  - Commit subject: `test(ui): retire diff_guards.test.ts, a phantom-passing ui-modernization branch audit`. The body records that `git()` ignores exit status, that depth-1 `git diff 58e14d6` exits 128 with empty stdout so 6 tests pass while checking nothing, that this is a feature-scoped audit of a merged feature (FR-100), and the precedent 914a31e.
  - The `QA_TC_TOTAL` flip lands in S6, together with the ui-m QA-doc change it counts.
- **Verify:**
  0. Step 0 preamble (env.sh).
  1. SC. Phantom-pass evidence: `npm --prefix "$T/c/frontend" test -- tests/unit/diff_guards.test.ts; echo "exit=$?"` gives 0, while `git -C "$T/c" diff 58e14d6 --name-only; echo "exit=$?"` gives 128. Record both in the slice report; S7 recomputes this evidence itself from the full checkout (`git diff 58e14d6 --name-only` there succeeds, and the same command in a depth-1 clone exits 128).
  2. `git rm -q -- frontend/tests/unit/diff_guards.test.ts`, then `test ! -e frontend/tests/unit/diff_guards.test.ts`.
  3. cfg-2.2: `grep -rnE '\.skip\(|\.todo\(|xit\(|xdescribe\(' frontend/tests/unit --include='*.ts'` exits 1.
  4. cfg-2.22: `grep -rln 'diff_guards' frontend/tests/unit --include='*.ts'` hits at most vt_guard.test.ts comments.
  5. Full suite, lint and typecheck exit 0.
  6. `env -u COMPOSE_PROJECT_NAME uv run pytest tests/tooling/test_tc_assignment_completeness.py -q` exits 0. The docs are still at 91; the 91 to 89 move is S6's job.
  7. COMMIT, then HYG.
- **Done when:**
  - The file is absent and no `.skip`/`.todo` was added.
  - The full suite, lint and typecheck are green.
  - The phantom-pass evidence (vitest 0 while git exits 128) is recorded in the slice report.
  - The commit contains exactly the deletion.
- **Pre-review:** none

### Slice 6: Retired-TC bookkeeping, QA_TC_TOTAL 91 to 89, fresh coverage re-runs
- **Wave:** 3
- **Use cases:** UC-3, UC-3-A1, UC-3-A2, UC-3-E1 to E5, UC-3-EC1 to EC5, UC-2-EC5. QA: cfg-2.28, 3.1 to 3.12, 3.14 to 3.17, 3.19 to 3.24.
- **Files:** `docs/plans/mistral-redesign_tc_assignment.md`, `docs/qa/mistral-redesign_test_cases.md`, `docs/plans/ui-modernization_tc_assignment.md`, `docs/qa/ui-modernization_test_cases.md`, `tests/tooling/test_tc_assignment_completeness.py`
- **Changes:** `scripts/check_tc_coverage.py` is NOT changed. Retiring-commit shas are taken from `git log -1 --format=%h -- <carrier file>` for the S3, S5 and S5b commits.
  - **`docs/plans/mistral-redesign_tc_assignment.md`:**
    - Assignment row `| 7 | S6 | …` becomes `TC-7.1, TC-7.2, TC-7.4, TC-7.6..9`.
    - Assignment row `| 11 | S8 | …` becomes `TC-11.9`. **See finding F-1 below.**
    - Report-sources `vitest | S6` becomes `TC-7.2, TC-7.7`, and `vitest | S8` becomes `TC-11.9`.
    - Line 3 is corrected: 88 authored and 85 owned. Exactly-once ownership is enforced by the checker's duplicate exit 3, and `tests/tooling/test_tc_assignment_completeness.py` covers ui-modernization only.
    - Line 7 notes that `diff_guards.test.ts` was retired by ci-first-green.
    - A new `## Retired TCs` heading is appended after the final carrier-files paragraph, so no table row falls under `## Report sources`. It has one sentence saying the checker ignores it, then this table:

      | TC | former slice | reason | retiring commit | feature |
      |---|---|---|---|---|
      | TC-7.3 | S6 | feature-scoped base-diff audit; residual gap PRD §5 R6 | `<S3 sha>` | ci-first-green |
      | TC-11.4 | S8 | carrier `scope_guard.test.ts` retired | `914a31e` | mistral-redesign (recorded by ci-first-green) |
      | TC-11.6 | S8 | carrier `scope_guard.test.ts` retired | `914a31e` | mistral-redesign (recorded by ci-first-green) |
      | TC-10.4 (frozen-file leg only; TC stays owned by S7) | S7 | S7-only freeze of 4 files; FR-89 guard survives | `<S5 sha>` | ci-first-green |

  - **`docs/qa/mistral-redesign_test_cases.md`:**
    - The rows TC-7.3, TC-11.4 and TC-11.6 are kept. Their first cell becomes `TC-x.y (RETIRED)`, and their Test cell is prefixed `RETIRED (ci-first-green, <sha>): ` (for 11.4 and 11.6: `RETIRED (scope_guard retirement 914a31e; recorded by ci-first-green): `).
    - TC-2.5, TC-10.5 and TC-7.2 get `RE-ANCHORED (ci-first-green, <sha>): <anchor>` appended.
    - TC-10.4 is annotated with two notes: its frozen-file leg is retired (`<S5 sha>`), and its "eslint_style_guard UNMODIFIED" clause now means "byte-pinned by sha256, re-anchored `<S5 sha>`".
    - The §7 total becomes "88 authored; 85 owned (TC-7.3, TC-11.4, TC-11.6 RETIRED)". S6 also either updates the mistral §7 per-UC counts (UC-7 loses TC-7.3, UC-11 loses TC-11.4 and TC-11.6) to match, or states explicitly in that §7 note that the per-UC counts are NOT updated and still count authored rows; the choice is recorded in the slice report (no silent mismatch).
  - **`docs/plans/ui-modernization_tc_assignment.md`:**
    - Delete the Assignment rows `| 1 | S2 | TC-1.6 |` and `| 10 | S2 | TC-10.4 |`.
    - Report-sources `vitest | S2` becomes `TC-12.5..7`.
    - Line 3 becomes "91 authored, 89 owned".
    - Append `## Retired TCs` with the rows TC-1.6 and TC-10.4 (former slice S2, reason "phantom pass of `diff_guards.test.ts`, feature-scoped branch audit", `<S5b sha>`, ci-first-green).
  - **`docs/qa/ui-modernization_test_cases.md`, G-C3 mechanism pinned:**
    - The TC-1.6 and TC-10.4 rows stay in place. Their FIRST cell becomes `TC-1.6 (RETIRED)` / `TC-10.4 (RETIRED)`, and their Test cell is prefixed `RETIRED (ci-first-green, <S5b sha>): `.
    - This works because `QA_ROW_RE` (`^\|\s*TC-…\.\d+\s*\|`) is NOT section-scoped and counts a row only when its first cell is a bare token. The test's docstring documents this qualifier idiom.
    - The rows must therefore NOT be moved or copied into any table whose first cell is a bare `TC-1.6`/`TC-10.4`; that would still be counted.
    - The TC-12.6 row keeps its bare first cell, because it is still owned. Its Expected cell gets `RE-ANCHORED (ci-first-green, <S5 sha>): sha256 pins of the 58e14d6 blobs`.
    - The §7 total line becomes "Total: 89 owned TCs (91 authored; TC-1.6, TC-10.4 retired by ci-first-green) — UC-1: 11, …, UC-10: 10, …".
  - **`tests/tooling/test_tc_assignment_completeness.py`:** exactly one contiguous hunk. Add a comment line `# 91→89: ci-first-green retired TC-1.6 and TC-10.4 (diff_guards.test.ts phantom pass); their QA rows stay as "TC-x.y (RETIRED)", which QA_ROW_RE does not count.` immediately above `QA_TC_TOTAL = 89`. No other edit.
  - Commit subject: `chore(core): record ci-first-green TC retirements and pin QA_TC_TOTAL to 89`.
- **Verify:**
  0. Step 0 preamble (env.sh; §2).
  0b. F-1 carrier confirmation, BEFORE writing the reason into the mistral table: `git show --stat --format='%h %s' 914a31e` must show exactly one file changed, `frontend/tests/unit/scope_guard.test.ts` (verified at planning time: 117 deletions, one file). Confirm the TC-11.4 / TC-11.6 carrier lived in that file with `git show 914a31e -- frontend/tests/unit/scope_guard.test.ts | grep -nE 'TC-11\.(4|6)'` (expect hits among the removed lines). If either confirmation fails, stop and record a Rule 4 blocker rather than writing the reason. Note: `[TC-11.4]` in `frontend/tests/e2e/modernization_cross_surface.spec.ts` is a ui-modernization TC, not the mistral one, and is not a carrier.
  0c. Edit the bookkeeping files (only after 0b passes), exactly as described in Changes: (i) `docs/plans/mistral-redesign_tc_assignment.md`: rows `| 7 | S6 |` and `| 11 | S8 |`, the two report-sources rows, line 3 (88 authored / 85 owned), the line 7 note, and the appended `## Retired TCs` table; (ii) `docs/qa/mistral-redesign_test_cases.md`: the TC-7.3, TC-11.4 and TC-11.6 `(RETIRED)` rows, the TC-2.5 / TC-10.5 / TC-7.2 `RE-ANCHORED` suffixes, the TC-10.4 notes, and the §7 total; (iii) `docs/plans/ui-modernization_tc_assignment.md`: delete the TC-1.6 and TC-10.4 rows, the `vitest | S2` row edit, line 3 (91 authored / 89 owned), and the appended `## Retired TCs` table; (iv) `docs/qa/ui-modernization_test_cases.md`: the TC-1.6 and TC-10.4 `(RETIRED)` first cells with the `RETIRED (ci-first-green, <S5b sha>): ` Test prefix, the TC-12.6 `RE-ANCHORED` suffix, and the §7 total; (v) `tests/tooling/test_tc_assignment_completeness.py`: the single comment line above `QA_TC_TOTAL = 89`. Substitute the real `<S3 sha>`, `<S5 sha>` and `<S5b sha>` from `git log -1 --format=%h -- <carrier file>`. Steps 1 to 3 below then check the result.
  1. cfg-3.7: `env -u COMPOSE_PROJECT_NAME uv run pytest tests/tooling/test_tc_assignment_completeness.py -q; echo "exit=$?"` gives 0 (89 parsed, exactly once).
  2. cfg-3.6: `git diff HEAD -U0 -- tests/tooling/test_tc_assignment_completeness.py | grep -c '^@@'` gives 1, and the `+` lines are only the comment and `QA_TC_TOTAL = 89`.
  3. cfg-3.2: `git diff main --stat -- scripts/check_tc_coverage.py` is empty.
  4. cfg-3.1 / cfg-3.13: `grep -rn --include='*.ts' --exclude-dir=.claude '\[TC-7.2\]' frontend/tests/unit/mock_freeze_guards.test.ts`, `grep -rn --include='*.ts' --exclude-dir=.claude '\[TC-12.6\]' frontend/tests/unit/eslint_style_guard.test.ts` and `grep -rn --include='*.ts' --exclude-dir=.claude '\[TC-10.4\]' frontend/tests/unit/vt_guard.test.ts` all hit. `grep -rn --include='*.ts' --exclude-dir=.claude '\[TC-7.3\]' frontend/tests/unit` and the same for `'\[TC-1.6\]'` give no hits (this scan excludes the untracked `frontend/tests/unit/.claude/` and relies on S3's header comment not using the bracketed `[TC-7.3]` form).
  5. cfg-3.22 provenance: `git check-ignore -q reports/pw-s1.json reports/pw-s6.json reports/pw-s7.json` exits 0. For each, `node -e 'const d=JSON.parse(require("fs").readFileSync(process.argv[1],"utf8"));const f=new Set();const w=s=>{for(const x of s||[]){if(x.file)f.add(x.file);w(x.suites)}};w(d.suites);console.log([...f].sort().join(","),d.stats&&d.stats.startTime)' reports/pw-s1.json` lists exactly `mistral_identity.spec.ts` (s6: `mistral_mock.spec.ts`; s7: `mistral_motion.spec.ts`). Record the startTime. If a file is missing or foreign, regenerate it with the mistral plan's consumed-leg stack command for that slice (D-4): every compose command prefixed with `COMPOSE_PROJECT_NAME=bp-s6-<literal epoch>` (no bare `export`), `make up-test` run in the background with a log file under `$T`, and `COMPOSE_PROJECT_NAME=<same literal> make down` explicitly last.
  6. Mistral S1 coverage (cfg-3.8):
     - `rm -f reports/junit-s1-vitest.xml`
     - `npm --prefix frontend run test -- tests/unit/contrast_matrix.test.ts tests/unit/color_purity.test.ts tests/unit/token_parity.test.ts --reporter=junit --outputFile=../reports/junit-s1-vitest.xml`
     - `uv run python scripts/check_tc_coverage.py S1 --assignment docs/plans/mistral-redesign_tc_assignment.md --junit reports/junit-s1-vitest.xml --playwright-json reports/pw-s1.json; echo "exit=$?"` gives 0.
  7. Mistral S6 (cfg-3.9):
     - `rm -f reports/junit-s6-vitest.xml`
     - `npm --prefix frontend run test -- tests/unit/mock_freeze_guards.test.ts --reporter=junit --outputFile=../reports/junit-s6-vitest.xml`
     - `uv run python scripts/check_tc_coverage.py S6 --assignment docs/plans/mistral-redesign_tc_assignment.md --junit reports/junit-s6-vitest.xml --playwright-json reports/pw-s6.json --defer-release-run` gives 0.
  8. Mistral S7 (cfg-3.10): the same pattern with `tests/unit/vt_guard.test.ts`, giving `reports/junit-s7-vitest.xml` and `--playwright-json reports/pw-s7.json --defer-release-run`. Result 0.
  9. Mistral S8 (cfg-3.11):
     - `rm -f reports/junit-s8-vitest.xml`
     - `npm --prefix frontend run test -- --reporter=junit --outputFile=../reports/junit-s8-vitest.xml`
     - `uv run python scripts/check_tc_coverage.py S8 --assignment docs/plans/mistral-redesign_tc_assignment.md --junit reports/junit-s8-vitest.xml` gives 0.
  10. ui-m S2 (cfg-3.12):
      - `rm -f reports/junit-s2-vitest.xml`
      - `npm --prefix frontend run test -- --reporter=junit --outputFile=../reports/junit-s2-vitest.xml`
      - `uv run python scripts/check_tc_coverage.py S2 --assignment docs/plans/ui-modernization_tc_assignment.md --junit reports/junit-s2-vitest.xml` gives 0.
  11. cfg-3.23 (deliberate deviation: the QA row's grep is narrowed to the retired-test markers `frozen files` and `diff_guards` plus `TC-7.3`, i.e. the frozen/retired carriers only, because the freshly generated junit legitimately contains other text; this narrowing is intentional and noted in the findings doc): `grep -c -e 'diff_guards' -e 'frozen files' -e 'TC-7.3' reports/junit-s1-vitest.xml reports/junit-s6-vitest.xml reports/junit-s7-vitest.xml reports/junit-s8-vitest.xml reports/junit-s2-vitest.xml` gives 0 for each file.
  12. NEG cfg-3.15: `sed 's/\[TC-7\.2\]//g' reports/junit-s6-vitest.xml > "$T/j.xml"`, then run the checker for S6 with `--junit "$T/j.xml"` (same pw/defer flags). Exit 1.
  13. NEG cfg-3.16: `sed 's/| 7 | S6 | TC-7.1,/| 7 | S6 | TC-7.3 (retired), TC-7.1,/' docs/plans/mistral-redesign_tc_assignment.md > "$T/m.md"`, then the checker S6 with `--assignment "$T/m.md"`. Exit 2.
  14. NEG cfg-3.17: `sed 's/| 7 | S1 | TC-7.5 |/| 7 | S1 | TC-7.5, TC-7.2 |/'` into `$T/d.md`, then the checker. Exit 3.
  15. NEG cfg-3.24: `awk '/^## Retired TCs/{exit} {print}' docs/plans/mistral-redesign_tc_assignment.md > "$T/n.md"`. Run the checker S6 with `$T/n.md` and with the real file, capturing stdout. Both exit 0 and `diff` the outputs gives no difference.
  16. NEG cfg-3.20:
      - `npm --prefix frontend run test -- tests/unit/token_parity.test.ts --reporter=junit --outputFile="$T/legacy.xml"`
      - checker S7 `--junit "$T/legacy.xml" --playwright-json reports/pw-s7.json --defer-release-run` exits 1 (TC-10.4 missing).
  17. NEG cfg-3.19, scratch tree:
      - `mkdir -p "$T/r/tests/tooling" "$T/r/docs/plans" "$T/r/docs/qa"`
      - Copy the test to `"$T/r/tests/tooling/test_tc_assignment_completeness.py"`, `docs/plans/ui-modernization_tc_assignment.md` to `"$T/r/docs/plans/ui-modernization_tc_assignment.md"` and `docs/qa/ui-modernization_test_cases.md` to `"$T/r/docs/qa/ui-modernization_test_cases.md"`.
      - (a) `sed -i '' 's/^QA_TC_TOTAL = 89/QA_TC_TOTAL = 91/' "$T/r/tests/tooling/test_tc_assignment_completeness.py"`, then `env -u COMPOSE_PROJECT_NAME uv --directory "$REPO" run pytest -q --rootdir "$T/r" "$T/r/tests/tooling/test_tc_assignment_completeness.py"` is non-zero (no chained `cd`). If the test resolves its docs relative to its own file location, confirm that by checking the failure message names a count mismatch, not an import or path error.
      - (b) Restore 89 with `sed -i '' 's/^QA_TC_TOTAL = 91/QA_TC_TOTAL = 89/' "$T/r/tests/tooling/test_tc_assignment_completeness.py"`, write `git show main:docs/qa/ui-modernization_test_cases.md` to `"$T/r/docs/qa/ui-modernization_test_cases.md"` and the main assignment to `"$T/r/docs/plans/ui-modernization_tc_assignment.md"`, and re-run. Non-zero.
      - Afterwards assert the main checkout was never touched by the mutation: `git diff --quiet -- tests/tooling/test_tc_assignment_completeness.py` holds before S6's commit apart from the intended hunk (the QA_TC_TOTAL 91 to 89 edit and its related changes only).
  18. cfg-3.21: `grep -n '^## Split TCs' docs/plans/mistral-redesign_tc_assignment.md docs/plans/ui-modernization_tc_assignment.md` exits 1 (confirmed absent).
  19. cfg-3.3 / cfg-3.4 / cfg-3.5 DOC checks:
      - `grep -n '| 7 | S6 | TC-7.1, TC-7.2, TC-7.4, TC-7.6..9 |' docs/plans/mistral-redesign_tc_assignment.md` hits.
      - `grep -n '^## Retired TCs' <both assignment docs>` hits.
      - `grep -c 'RETIRED (ci-first-green' docs/qa/mistral-redesign_test_cases.md docs/qa/ui-modernization_test_cases.md` is at least 1 in each.
      - `grep -cE '^\| TC-(1\.6|10\.4) \|' docs/qa/ui-modernization_test_cases.md` gives 0.
      - `grep -cE '^\| TC-12\.6 \|' docs/qa/ui-modernization_test_cases.md` gives 1.
  20. COMMIT, then HYG.
- **Done when:**
  - The completeness test passes at 89, and its diff is one hunk containing only the comment and the constant.
  - The coverage checker exits 0 for mistral S1, S6, S7 and S8 and ui-m S2, using freshly regenerated junit files and pw JSON with recorded provenance.
  - Negatives 3.15, 3.16, 3.17, 3.19 (both halves) and 3.20 return 1, 2, 3, non-zero and 1 respectively.
  - The `## Retired TCs` tables do not change the checker's output.
  - `check_tc_coverage.py` is unchanged.
  - The commit contains exactly the 5 Files.
- **Pre-review:** architect (pins the G-C3 mechanism and records the prior 914a31e retirement, F-1)

### Slice 7: Findings document, depth-1 reproduction, local TC-A.01 smoke, T1 evidence
- **Wave:** 4
- **Use cases:** UC-4 (all), UC-2 step 5, UC-2-E1, UC-2-EC1 to EC3, UC-2-EC7 to EC10, UC-1-A2 (recording), UC-1-E4 and UC-1-E7 (recording), UC-3-E4, UC-5, UC-5-E4, UC-5-E5, UC-5-EC3, UC-5-EC4. QA: cfg-1.5, 1.6, 1.8, 1.12, 1.15, 2.1, 2.5, 2.9, 2.12, 2.18 (shallow half), 2.19, 2.20, 2.24, 2.25, 2.26, 2.30, 2.31, 2.32, 2.33, 3.18, 4.1 to 4.19, 5.4, 5.5, 5.12, 5.16, and 5.6 / 5.13 / 5.17 over every feature commit.
- **Files:** `docs/plans/ci-first-green_findings.md [new]`
- **Changes:** write the findings doc. Separate "verified (source)" statements from "hypothesis" ones. Pin every count to run 46424500980 at f630f1d. Use no absolute personal paths: use `$REPO` and `$T`. Sections:
  1. Scope and five failing jobs.
  2. **pip-audit (FR-98, FR-105):**
     - facts: 2.10.1, no severity data, `--severity` does not exist;
     - why the export is mandatory: strict and skip-editable both exit 1;
     - the mechanism;
     - the strictness change "any known vulnerability fails", with justification;
     - local evidence: clean exit 0 and seed exit 1 + `PYSEC-2018-28`, with the commands used;
     - recovery path for a real advisory;
     - npm audit stays red (13 vulnerabilities: 2 critical, 2 high, 9 moderate). This is a user decision and a masked failure (R4a).
  3. **Per-test classification table.** One row per test, with file, name, TC, disposition and anchor or justification, covering the 15 failing tests, the TC-7.3 phantom and self-check tests, and the 6 diff_guards tests. The rows are reconciled from the before/after junit name sets (G-C4), not from the architecture review's summary count.
  4. **FR-102 root causes.** TC-11.9: `uv: command not found` at Makefile:30. TC-12.6: absent 58e14d6.
  5. **Re-anchor provenance.** Manifest generator run, the 15-row base/worktree/manifest hash cross-check from S3, and the TC-12.6 constants with the 58e14d6 blob hashes from S5.
  6. **Accepted residual gaps (R6, NFR-33).**
     - TC-7.3 retirement: routers and `tests/mock_app/` are no longer diff-guarded, with the mitigations.
     - The dropped byte-freeze of `middleware.ts`, `next.config.ts`, `package.json` and `SessionProvider.tsx`, with the mitigations.
     - For each retired TC, the lasting invariant it guarded and why none remains or where it survives (cfg-3.18).
     - diff_guards phantom-pass evidence (exit 128, empty stdout).
     - F-1: the 914a31e TC-11.4 / TC-11.6 bookkeeping gap.
     - Accepted stale comments: `tests/tooling/test_tc_assignment_completeness.py` line ~11 ("90/90") and line ~114 ("Total: 91 TCs") are left as-is, because AC-60 / NFR-31 permit exactly one comment-plus-constant hunk in that file; the doc notes them as known-stale historical text.
     - cfg-3.23 deviation: S6's junit grep narrows to the retired-test markers (`frozen files`, `diff_guards`, `TC-7.3`); recorded as deliberate.
  7. **Shallow-clone reproduction evidence.**
  8. **TC-A.01 local smoke evidence.** Command, outcome, project name. A CI failure there is masked (R4b).
  9. **T0 unit.**
     - Root cause: workflow-level `COMPOSE_PROJECT_NAME` (ci.yml:18-20) activates the autouse `_edge_capture` fixture (`tests/fixtures/plugins/edge_collector.py:63`).
     - `1 failed, 672 passed, 1085 deselected, 668 errors`, 24 min.
     - Per-directory table: unit 431, safety 86, tooling 52, mock_app 30, integration 27, providers 26, worker 16, summing to 668.
     - Timing: 1447 s / 668 ≈ 2.17 s, from 3 `docker compose exec api` calls and two 1 s sleeps.
     - The one misclassification, named separately: `tests/safety/test_settings_separation.py::test_api_and_orchestrator_containers_have_no_foreign_bp_vars`.
     - The stale "worker tests needing the stack" claim appears only as an explicitly superseded claim.
  10. **T0 static.** The fifth failing job; the C11 scan gives `1 passed, 1 error` from the same cause.
  11. **T0 options table** with cost, risk and what each fixes:
      - O1: job-level env scoping. About 6 lines, low risk. Fixes T0 static and all 668 errors, but NOT the misclassification.
      - O2: move the stack test out of the unit-marked module. This is a marker change.
      - O3: `_edge_capture` attaches only when `"stack" in request.fixturenames`. Outside NFR-31, medium risk to TC-M.7.
      - Recommendation: O1 + O2, then O3 later. **O1 is a USER scope decision and NOT implemented.**
  12. **T1 backend.** Root cause "not established". H1 to H4, each with what supports it and what would refute it, plus the gathered evidence or "unavailable, because …". At least two options with cost and risk, for example:
      - diagnostic-first (per-step timing, `--durations`);
      - split legs into parallel jobs;
      - O3-style fixture scoping;
      - raise the timeout. Flagged NOT recommended because it masks H3.
      - Plus a recommendation.
  13. **Overlap paragraph.** `_edge_capture` errors at teardown in T0 but only slows T1. The two jobs are not conflated.
  14. **R2 widened.** 16 e2e specs reference a base commit (mistral ×7, modernization ×8, a11y_diff_axe), and nightly runs at depth 1. This is out of scope, with a warning against a blanket `fetch-depth: 0`.
  15. **R4.** The run stays red by design until the user decides. Open decisions: O1 / O2 / O3, the T1 options, npm audit dependencies.
  16. **Diff-guard results** (AC-54, AC-55, AC-57).
  17. **CHANGELOG-neutral note.** No slice wrote `CHANGELOG.md`; `/merge-ready` Finalization owns the single entry (AC-56).
  - Commit subject: `chore(core): add ci-first-green findings for the first complete CI run`.
- **Verify:**
  0. Step 0 preamble (env.sh; §2), then create the SHIM dirs and the NOUV shim as explicit steps in this slice's own `$T` (§2 SHIM and NOUV shim). S7 is large; its structure is deliberate and not split: evidence gathering (steps 1 to 9) precedes writing the doc (step 10), and S7 recomputes, from the full checkout (which has both 726ed3f and 58e14d6), every piece of evidence earlier slices produced (the 15-row manifest/base/worktree hash cross-check, the four 58e14d6 TC-12.6 hashes, the diff_guards phantom-pass exit 128 vs 0 evidence, the pip-audit clean/seed outputs, and the strict/skip-editable exit-1 evidence), rather than relying on "saved for S7" notes. Any evidence that must persist is stored only under a gitignored path (`reports/` or `$T`), never tracked.
  1. cfg-2.25 / cfg-2.5: `git clone -q --depth 1 --branch "$BR" "file://$REPO" "$T/sh"`. Then:
     - `git -C "$T/sh" rev-list --count HEAD` gives 1;
     - `git -C "$T/sh" cat-file -e 726ed3f; echo "exit=$?"` and the same for `58e14d6` are both non-zero;
     - `uv --directory "$T/sh" sync --frozen` and `npm --prefix "$T/sh/frontend" ci --no-audit --no-fund` (no chained `cd`);
     - `npm --prefix "$T/sh/frontend" test -- --reporter=junit --outputFile="$T/junit-shallow.xml"; echo "exit=$?"` gives 0.
  2. cfg-2.12: `grep -c 'failures="0"' "$T/junit-shallow.xml"` is at least 1. `grep -ciE 'bad object|unknown revision|fatal: ' "$T/junit-shallow.xml"` gives 0.
  3. cfg-2.30: read the `time=` of the `[TC-11.9] make lint exits 0` testcase; it must be under 600.
  4. cfg-2.18 shallow half: `PATH="$T/nouv:$PATH" npm --prefix "$T/sh/frontend" test -- tests/unit/gate_commands.test.ts -t "make lint"` is non-zero.
  5. cfg-2.17 shallow half: `PATH="$T/s128:$PATH" npm --prefix "$T/sh/frontend" test -- tests/unit/color_purity.test.ts tests/unit/contrast_matrix.test.ts tests/unit/vt_guard.test.ts` is non-zero, and no git-dependent test passes.
  6. cfg-2.24:
     - `git clone -q --depth 1 --branch main "file://$REPO" "$T/mn"` and `npm --prefix "$T/mn/frontend" ci --no-audit --no-fund`;
     - `npm --prefix "$T/mn/frontend" test -- --reporter=junit --outputFile="$T/junit-main.xml"` (red is expected; only the names are used);
     - `comm -23` of the NAMES of main versus the shallow branch run equals exactly the retired set: 5 TC-7.3 + 4 vt_guard frozen-file + 6 diff_guards + any renamed titles, each reconciled in the §3 table.
  7. Re-run S1's extracted pip-audit steps (S1 steps 4 to 9) against the final HEAD. Record exit 0 / 0 / 0 and the self-test output (cfg-1.8).
  8. cfg-2.32 and cfg-4.6, local stack, one command per step. The project name is a literal fixed once (for example `bp-s7-1733000000`, taken from `date +%s` at step 0 and written into `$T/env.sh`); there is NO bare `export COMPOSE_PROJECT_NAME`, and every command below that touches compose or the stack is prefixed `COMPOSE_PROJECT_NAME=bp-s7-<literal>`:
     - `COMPOSE_PROJECT_NAME=bp-s7-<literal> make up-test`, run in the background with output to `$T/up.log`; wait for completion before continuing
     - `uv run playwright install chromium`
     - `COMPOSE_PROJECT_NAME=bp-s7-<literal> uv run pytest -m e2e tests/e2e/test_acceptance.py::test_a01_new_run_full_chain_succeeds --junitxml="$T/junit-a01.xml"; echo "exit=$?"` gives 0 (record it)
     - `/usr/bin/time -p docker compose -p bp-s7-<literal> exec -T api true`, five times (H1 latency; here `-p` carries the literal name, so no env prefix is needed)
     - `env -u COMPOSE_PROJECT_NAME uv run pytest -m "db or con" tests --collect-only -q | tail -1`, plus the same for `-m int tests/integration/core` and `-m sec tests/safety` (H1 count, about 749)
     - each T1 leg exactly as ci.yml runs it (with the same `COMPOSE_PROJECT_NAME=bp-s7-<literal>` prefix) plus `--durations=50 --junitxml="$T/t1-<leg>.xml"`, timed with `/usr/bin/time -p`. Each leg runs in the background with a log file under `$T` (`$T/t1-<leg>.log`); a leg exceeding 30 min wall-clock is interrupted and recorded as evidence for H3 or H1
     - `COMPOSE_PROJECT_NAME=bp-s7-<literal> make down`, explicitly last, and also on any failure
  9. cfg-4.6, read-only GitHub evidence:
     - `gh run view 46424500980 --json jobs > "$T/run-jobs.json"` (step start/end times)
     - `gh run download 46424500980 -n junit-t1-backend -D "$T/t1-artifact"`. This is untrusted data: parse it only with `uv run python -I` scripts kept in a different directory, and never execute it. If an artifact or log is unavailable, the doc says so (UC-4-E3).
  10. Write the doc. DOC greps:
      - cfg-4.1: `grep -n -e '_edge_capture' -e 'edge_collector.py:63' -e '668' -e '1447' -e 'docker compose exec'`
      - cfg-4.3: `grep -n 'test_api_and_orchestrator_containers_have_no_foreign_bp_vars'`
      - cfg-4.4: `grep -niE 'T0 static|fifth|1 passed, 1 error'`
      - cfg-4.5: `grep -n -e 'H1' -e 'H2' -e 'H3' -e 'H4'`
      - cfg-4.7 / cfg-4.19: `grep -n -e 'O1' -e 'O2' -e 'O3' -e 'user decision'`
      - cfg-4.9: `grep -niE 'PYSEC-2018-28|TC-12.6|TC-11.9|phantom|npm audit|A.01|shallow'`
      - cfg-4.11: `grep -niE 'red by design'`
      - cfg-4.16: `grep -ni 'worker tests'`, with any hit marked superseded only
      - cfg-4.18: `grep -n -e '46424500980' -e 'f630f1d'`
      - cfg-1.5 / cfg-1.16: `grep -niE 'any known vulnerab'`
      - cfg-1.6: `grep -n -e '2.10.1' -e 'severity'`
      - cfg-1.12: `grep -niE 'editable|Dependency not found'`
      - cfg-2.26 / cfg-2.33: `grep -niE 'accepted|middleware.ts|SessionProvider'`
      - cfg-2.31: `grep -niE 'nightly|fetch-depth'`
      - cfg-2.9 / cfg-2.20: `grep -niE 'cross-check|provenance'`
      - cfg-4.2: `echo $((431+86+52+30+27+26+16))` prints 668 and `awk 'BEGIN{printf "%.2f\n",1447/668}'` prints 2.17. Both numbers appear in the doc.
      - cfg-4.14: every option row has non-empty cost and risk cells.
  11. Diff guards:
      - cfg-4.10: `git diff main --stat -- pyproject.toml tests/fixtures/plugins` is empty.
      - cfg-4.10: `git diff main -U0 -- .github/workflows | grep -nE 'timeout-minutes| -m |pytest\.mark'` exits 1. Positive control: `printf '+  timeout-minutes: 90\n' | grep -E 'timeout-minutes'` exits 0.
      - cfg-4.10: `git diff main -U0 -- 'tests/**/*.py' | grep -c '^+[^+]'` gives 2 (the comment and the constant).
      - cfg-4.13: `git diff main -U0 -- .github/workflows/ci.yml | grep -c COMPOSE_PROJECT_NAME` gives 0.
      - cfg-5.4: `git diff --name-only main...HEAD | grep -E '^(backend/|mock_app/|frontend/src/|infra/|config/)'` exits 1.
      - cfg-5.5 (weakening tokens; docs are excluded because the plan/findings/PRD text legitimately names these tokens): `git diff main -U0 -- .github frontend/tests tests ':!docs' | grep '^+' | grep -nE 'continue-on-error|\|\| true|if: false|\.skip\(|\.todo\('` exits 1. Positive control: write a temp diff file under `$T` whose added line is `+  continue-on-error: true` and `+test.skip("x")`, and confirm `grep '^+' "$T/planted.diff" | grep -nE 'continue-on-error|\|\| true|if: false|\.skip\(|\.todo\('` exits 0 (matches); a pipeline that cannot match its own planted token is invalid.
      - cfg-5.16: `git diff main --stat -- .github/workflows` lists ci.yml only, and the `docs/PRD.md` hunks lie within §5.
      - cfg-2.3, AC-50 final: `grep -rnE '726ed3f|58e14d6' frontend/tests/unit --include='*.ts' --exclude-dir=.claude` may hit comments, provenance constants, the unchanged `[TC-7.2]` describe/test title strings (junit-name carriers) and the retitled eslint_style_guard third-test title "...match the sha256 pinned from the 58e14d6 blobs (mirror, never modify)" (SHA text is accepted as documentation). It must NOT hit any executable git invocation: `grep -nE 'spawnSync|execFileSync|execSync' frontend/tests/unit/mock_freeze_guards.test.ts frontend/tests/unit/eslint_style_guard.test.ts` gives no hits, and in every remaining `spawnSync("git"` / `execFileSync("git"` argument list in `frontend/tests/unit/*.ts` no string contains `726ed3f` or `58e14d6` (check the argument lists, not the title strings).
  12. cfg-5.12: the personal-path and secret grep over `docs/plans/ci-first-green_findings.md` exits 1.
  13. `git diff main --stat -- CHANGELOG.md` is empty.
  14. COMMIT, then HYG.
  15. cfg-5.6 / cfg-5.13 / cfg-5.17 over every commit: for each `git log --format=%h main..HEAD` sha, `git show --name-only --format= <sha>` is a subset of that slice's Files (the bootstrap docs commit has its own list). `git log --all --name-only --format= -- frontend/tests/unit/.claude` is empty.
- **Done when:**
  - The depth-1 `file://` clone lacks both base SHAs and runs vitest with exit 0, 0 failures and no git-missing-object text.
  - The executed-name delta equals the retired set.
  - TC-A.01 passes locally, with the result recorded.
  - All DOC greps hit and the arithmetic holds.
  - Every diff guard (markers, `-m`, `pyproject.toml`, `timeout-minutes`, `COMPOSE_PROJECT_NAME`, forbidden dirs, weakening tokens, CHANGELOG) is clean.
  - Every feature commit passes the hygiene check.
- **Pre-review:** none

## 4. Wave summary

| Wave | Slices | Files (union) | Rationale |
|------|--------|----------------|-----------|
| 1 | 1 | .github/workflows/ci.yml | Tracer — occupies Wave 1 alone |
| 2 | 2, 3, 4, 5, 5b | .github/workflows/ci.yml, frontend/tests/unit/mock_freeze_guards.test.ts, frontend/tests/unit/fixtures/mock_freeze_726ed3f.json [new], frontend/tests/tools/gen_mock_freeze_manifest.mjs [new], frontend/tests/unit/color_purity.test.ts, frontend/tests/unit/contrast_matrix.test.ts, frontend/tests/unit/vt_guard.test.ts, frontend/tests/unit/eslint_style_guard.test.ts, frontend/tests/unit/diff_guards.test.ts [delete] | Pairwise file-disjoint. ci.yml is shared with S1 only across waves, never within one. No stack is needed, so there is no address-pool pressure. Execution mode: the five slices run SEQUENTIALLY, one at a time, in the main checkout on `fix/ci-first-green` (S2, S3, S4, S5, S5b in that order), each committed by explicit pathspec; no parallel worktrees or subagents and no merge or cherry-pick into the main checkout (NFR-36 / AC-61). The wave label marks file-disjointness only. After each slice, the HYG staged-set check confirms `git diff --cached --name-only` still equals the literal user-staged list recorded above §1. |
| 3 | 6 | docs/plans/mistral-redesign_tc_assignment.md, docs/qa/mistral-redesign_test_cases.md, docs/plans/ui-modernization_tc_assignment.md, docs/qa/ui-modernization_test_cases.md, tests/tooling/test_tc_assignment_completeness.py | Logically depends on the S3, S4, S5 and S5b commits (retiring shas, re-anchor annotations, coverage re-runs) |
| 4 | 7 | docs/plans/ci-first-green_findings.md [new] | Depends on all commits (depth-1 clone of committed state, full evidence) |

Expected transient state: between Wave 2 and Wave 3, coverage for mistral S6 is red (TC-7.3 is owned but has no collected carrier) and for ui-m S2 is red only for TC-1.6 (its sole carrier, `diff_guards.test.ts`, is gone); ui-m TC-10.4 stays collected through vt_guard's bare `[TC-10.4]` describes, so only TC-1.6 is missing there. `QA_TC_TOTAL` still reads 91 while diff_guards is already gone. Wave 3 resolves both. This is never the final state.

## 5. Acceptance criteria

- **AC-48 / AC-49 (S1, S7).** The extracted CI steps give export 0, gate 0 ("No known vulnerabilities found") and self-test 0. The self-test logic requires exit 1 AND `PYSEC-2018-28`, and every mutated copy fails. The strictness change appears in the step name, the commit message and the findings doc.
- **AC-50 / AC-59 (S3, S4, S5, S5b, S7).** vitest exits 0 in the depth-1 `file://` clone. Unit tests run no git command against 726ed3f or 58e14d6. Every remaining git call asserts its status. The exit-128 and exit-0-empty shims fail the git-using tests, and every plant fails.
- **AC-51 (S2).** In `t1-ui-smoke`, setup-python, pip install uv and uv sync precede setup-node, npm ci and vitest, each exactly once.
- **AC-52 (S7).** Every formerly failing or phantom test appears exactly once in the classification table, and kept tests assert at least what they asserted before.
- **AC-53 / AC-60 (S5b, S6).** Retired TCs are marked in both features' QA and assignment docs. `QA_TC_TOTAL = 89` in a one-hunk diff. `check_tc_coverage.py` is unchanged. The checker exits 0 for mistral S1, S6, S7, S8 and ui-m S2 on fresh junit files.
- **AC-54 / AC-57 (S7).** The findings doc meets all of cfg-4.x. There is no marker, `-m`, `pyproject.toml`, `timeout-minutes` or `COMPOSE_PROJECT_NAME` change.
- **AC-55.** No change under `backend/`, `mock_app/`, `frontend/src/`, `infra/` or `config/`. The `uses:` set is identical to main. `permissions` are unchanged.
- **AC-56.** The changelog is written only at `/merge-ready` Finalization.
- **AC-58 (S3).** The manifest and generator exist, TC-7.2 passes at depth 1, and the cross-check is recorded.
- **AC-61 (every slice).** All commits use pathspecs. The user's staged set and `frontend/tests/unit/.claude/` never enter a commit and remain staged or untracked.

## 6. Files to modify

- `.github/workflows/ci.yml` (S1, S2)
- `frontend/tests/unit/mock_freeze_guards.test.ts` (S3)
- `frontend/tests/unit/fixtures/mock_freeze_726ed3f.json` [new] (S3)
- `frontend/tests/tools/gen_mock_freeze_manifest.mjs` [new] (S3)
- `frontend/tests/unit/color_purity.test.ts`, `frontend/tests/unit/contrast_matrix.test.ts` (S4)
- `frontend/tests/unit/vt_guard.test.ts`, `frontend/tests/unit/eslint_style_guard.test.ts` (S5)
- `frontend/tests/unit/diff_guards.test.ts` [delete] (S5b)
- `docs/plans/mistral-redesign_tc_assignment.md`, `docs/qa/mistral-redesign_test_cases.md`, `docs/plans/ui-modernization_tc_assignment.md`, `docs/qa/ui-modernization_test_cases.md`, `tests/tooling/test_tc_assignment_completeness.py` (S6)
- `docs/plans/ci-first-green_findings.md` [new] (S7)

## 7. Risk assessment

- **Data sensitivity:** none. No secrets are introduced or echoed. The seed is a public advisory. The findings doc must carry no tokens or personal paths (cfg-5.12).
- **Auth impact:** none. Sensitive paths touched are `.github/workflows/ci.yml` (S1, S2: security pre-review) and `docs/PRD.md` (bootstrap commit only).
- **Persistence:** none. No schema or lockfile change, and `uv.lock` is asserted unchanged.
- **External calls:** pip-audit queries vulnerability services in CI and locally; an outage fails closed (cfg-1.13). S7 makes read-only `gh` calls against the user's own repository; downloaded artifacts are untrusted and only parsed.
- **Gate strength (R1, NFR-33):**
  - The color_purity and contrast_matrix whole-tree scans are strictly stronger than the old diff scans. If they surface a pre-existing hit in `frontend/src`, that is a real NFR-26 product finding. NFR-31 forbids fixing it here, so it becomes a Rule 4 escalation, never an exclusion added silently.
  - TC-7.3 and the 4-file freeze are accepted gaps, documented (R6).
- **R4:** the CI run stays red after this feature (T0 unit, T0 static, T1 backend, npm audit), by design.
- **R5:** ci.yml cannot run locally. The evidence is the step text extracted from the committed file and executed locally, plus the depth-1 reproduction.

## 8. Dependencies

No new dependencies. Already available: pip-audit 2.10.1 and pyyaml (both locked in `uv.lock`), Node 22 / vitest 3, Docker (S6 fallback and the S7 stack), and the `gh` CLI (S7 evidence; if it is unavailable, the doc states so).

## 9. Planner findings for the orchestrator

- **F-1 (WARNING, scope-adjacent).** Commit 914a31e retired `scope_guard.test.ts` but left mistral **TC-11.4 and TC-11.6** owned by S8 in `## Assignment` and Report sources. No carrier exists anywhere (grep), so mistral S8 coverage exits 1 today regardless of this feature, and AC-60's "S8 passes" cannot be met without recording them. S6 records them in `## Retired TCs` (retiring commit 914a31e, "recorded by ci-first-green"). This is bookkeeping only: the permitted docs change, no gate is weakened, and the test is already gone. It is flagged for architect pre-review on S6 and mentioned in the findings doc. The alternative is to leave S8 red with a documented reason, which fails AC-60.
- **F-2 (G-C3 resolved).** `QA_ROW_RE` is not section-scoped. Moving TC-1.6 / TC-10.4 into a `## Retired TCs` table in the ui-m QA doc with bare first cells would still count them. The mechanism is pinned to an in-place first-cell qualifier, `TC-x.y (RETIRED)`, which is the parser's documented exclusion idiom. TC-12.6's first cell must stay bare.
- **F-3.** QA recipe cfg-2.5 omits `--branch`. Every clone in this plan pins `--branch "$BR"`.
- **F-4.** vt_guard's `scannedSources()` ignores the `git status` exit status today. S5 adds the assertion (FR-106, cfg-2.22).
- **F-5.** The mistral QA row TC-10.4 says `eslint_style_guard.test.ts` stays "UNMODIFIED", which conflicts with S5's re-anchor. S6 annotates it.
- **F-6.** `docs/jev_agent_loop_client_report_2026-11-27.html` is untracked and unrelated. It must not be committed, and it would fail cfg-5.4.
- **F-7.** Any local pytest run must unset `COMPOSE_PROJECT_NAME`, or it hits the `_edge_capture` teardown defect itself.
- **F-8.** The step comments in S1 must avoid the literal tokens `--ignore-vuln`, `--severity` and `with pip-audit`, because cfg-1.7 and cfg-1.11 grep the whole file or job.
- **Prevention Rules.** One rule was excluded at attach time: `worktree-guard-rejects-chained-shell`. It failed D1 validation (disallowed character). No rule was phrased as a directive to the planner, and none contained a URL.

## 10. One-line-per-slice summary

| Slice | Wave | Summary | Files | QA TCs (main) | Pre-review |
|---|---|---|---|---|---|
| S1 (tracer) | 1 | pip-audit export + strict hashed audit + inline seeded self-test; committed step text run locally | ci.yml | cfg-1.1 to 1.20, 5.1 to 5.3, 5.11, 5.15 | security |
| S2 | 2 | Move setup-python, uv and uv sync before vitest in t1-ui-smoke | ci.yml | cfg-2.4, 2.6, 2.18, 5.8 to 5.10, 5.14 | security |
| S3 | 2 | TC-7.2 manifest + generator re-anchor; retire 5 TC-7.3 tests | mock_freeze_guards.test.ts, manifest [new], generator [new] | cfg-2.7, 2.8, 2.9, 2.15, 2.17, 2.20, 2.29 | architect |
| S4 | 2 | TC-2.5(b) and TC-10.5 working-tree scans with planted checks | color_purity.test.ts, contrast_matrix.test.ts | cfg-2.10, 2.13, 2.14, 2.17, 2.34 | none |
| S5 | 2 | Retire 4 vt_guard frozen-file tests; TC-12.6 inline sha256 pins; assert the git status exit | vt_guard.test.ts, eslint_style_guard.test.ts | cfg-2.11, 2.16, 2.17, 2.23, 2.29 | security (recommended) |
| S5b | 2 | Delete phantom-passing diff_guards.test.ts | diff_guards.test.ts [delete] | cfg-2.2, 2.22, 2.27 | none |
| S6 | 3 | Retired-TC tables, QA annotations, QA_TC_TOTAL 89, fresh coverage for mistral S1/S6/S7/S8 and ui-m S2 | 4 bookkeeping docs + completeness test | cfg-3.1 to 3.24 | architect |
| S7 | 4 | Findings doc, depth-1 file:// reproduction, local A.01 smoke, T1 evidence, final diff guards | ci-first-green_findings.md [new] | cfg-4.1 to 4.19, 2.5, 2.12, 2.24, 2.32, 5.4 to 5.6, 5.12, 5.16 | none |

## Review Notes

### Critic Findings
- Total: 29 findings across 3 loops (loop 1: 3 BLOCKER, 6 WARNING, 7 INFO; loop 2: 2 BLOCKER, 2 WARNING, 2 INFO; loop 3: 1 BLOCKER, 3 WARNING, 3 INFO)
- All BLOCKER/WARNING addressed: Yes. Loops 1 and 2 were re-verified by the next loop; loop 3's findings were fixed by targeted edits (mechanical command-hygiene corrections; the BLOCKER's premise was reproduced empirically by the orchestrator) and NOT re-reviewed by a fourth critic pass (max 3 loops).

### Changes Made
- Loop 1: sequential execution in the main checkout (no worktrees/merge, because merge/cherry-pick refuse with the user's staged index), SHA text allowed in test titles (only git argument lists forbidden), weakening-token grep scoped away from docs, empty-cache offline check, scoped NAMES diffs, explicit SHIM/NOUV shim steps, $T/env.sh convention + literal compose project names + background long legs, junit-based negatives, S6 step 0b confirming 914a31e before retiring mistral TC-11.4/TC-11.6 (PRD FR-103/AC-60 amended), plus INFO fixes.
- Loop 2: exact expected-failure sets per plant (S3), SHA-in-title rule applied to S5/S7, S6 step order 0, 0b, 0c, 1..20, absolute $T/c paths for plants/reverts, 'ALL TC-7.2 titles unchanged'.
- Loop 3: S5 Verify 13 / Done-when use tracked-only status; S3 Verify 12 absolute paths, per-mutation checkout and status check; S6 Verify 17 literal `$T/r` paths and main-checkout unchanged assertion; S3 Verify 11 reconcile rule records in the slice report/scratchpad/S7 findings instead of editing the plan; S3 leg 8 `freezeViolations(manifest, listing, read)` signature pinned; S3 Verify 6 exact call-site wording; S4 Verify 6 plants `export default {}`.

### Acknowledged Minor Issues
- S7 is large (evidence gathering precedes writing the doc) and deliberately not split.
- Stale comments in tests/tooling/test_tc_assignment_completeness.py (lines ~11 '90/90', ~114 'Total: 91 TCs') accepted under AC-60 and noted in the findings doc.
- The exact S3 failing sets were derived by reading the test file and must be reconciled by the implementer from a real junit run (recorded in the slice report, not by editing this plan).

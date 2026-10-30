"""Self-tests of scripts/check_tc_coverage.py on synthetic reports (plan S1, "TC tooling").

CLI contract assumed (plan Slice 1 plus one addition the plan leaves open):
  check_tc_coverage.py <slice-id> [--assignment <file>] --junit <f>... [--playwright-json <f>]
                       [--release-report <f> | --defer-release-run]
``--assignment`` overrides the default ``docs/plans/browserpilot-mvp_tc_assignment.md`` so the
tests can use synthetic assignment files. Exit 0 = covered, 1 = uncovered/failing,
other non-zero = malformed input. Failing TC ids are named on stdout or stderr.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "scripts" / "check_tc_coverage.py"
REAL_ASSIGNMENT = ROOT / "docs" / "plans" / "browserpilot-mvp_tc_assignment.md"


def assignment(tmp_path, rows=(("2", "S2", "TC-2.1, TC-2.2"),), split=(), release=("TC-N.7",)):
    lines = ["# synthetic", "", "## Assignment", "", "| Family | Slice | TC tokens |", "|---|---|---|"]
    lines += [f"| {f} | {s} | {t} |" for f, s, t in rows]
    lines += ["", "## Split TCs", "", "| TC | Owner slice | Part tag | Part slice | Part |", "|---|---|---|---|---|"]
    lines += [f"| {tc} | {o} | {tag} | {ps} | x |" for tc, o, tag, ps in split]
    lines += ["", "## Report sources", "", "| Source | Slice | TC tokens | Report |", "|---|---|---|---|"]
    lines += [f"| release-run | S9 | {', '.join(release)} | `reports/release-run.json` |"]
    p = tmp_path / "assignment.md"
    p.write_text("\n".join(lines) + "\n")
    return p


def junit(tmp_path, cases, name="junit.xml"):
    """cases: (testcase name, [tc ids], outcome pass|fail|error|skip|xfail, [warning props])."""
    out = ['<?xml version="1.0"?><testsuites><testsuite name="pytest">']
    for cname, tcs, outcome, warns in cases:
        out.append(f'<testcase classname="t" name="{cname}"><properties>')
        out += [f'<property name="tc" value="{t}"/>' for t in tcs]
        out += [f'<property name="budget_breach" value="{w}"/>' for w in warns]
        out.append("</properties>")
        if outcome == "fail":
            out.append('<failure message="boom"/>')
        elif outcome == "error":
            out.append('<error message="boom"/>')
        elif outcome == "skip":
            out.append('<skipped type="pytest.skip" message="s"/>')
        elif outcome == "xfail":
            out.append('<skipped type="pytest.xfail" message="x"/>')
        out.append("</testcase>")
    out.append("</testsuite></testsuites>")
    p = tmp_path / name
    p.write_text("".join(out))
    return p


def pw(tmp_path, specs, name="pw.json"):
    """specs: (title, status passed|failed|skipped)."""
    data = {"suites": [{"title": "s", "specs": [
        {"title": t, "ok": st == "passed",
         "tests": [{"status": {"passed": "expected", "failed": "unexpected", "skipped": "skipped"}[st],
                    "results": [{"status": st}]}]}
        for t, st in specs]}]}
    p = tmp_path / name
    p.write_text(json.dumps(data))
    return p


def run(slice_id, *args):
    r = subprocess.run([sys.executable, str(TOOL), slice_id, *map(str, args)],
                       capture_output=True, text=True, cwd=ROOT)
    return r.returncode, r.stdout + r.stderr


def both_pass(tmp_path):
    return junit(tmp_path, [("a", ["TC-2.1"], "pass", []), ("b", ["TC-2.2"], "pass", [])])


def test_all_owned_tcs_passed_exits_0(tmp_path):
    code, out = run("S2", "--assignment", assignment(tmp_path), "--junit", both_pass(tmp_path))
    assert code == 0, out


def test_missing_tc_exits_1_naming_it(tmp_path):
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", [])])
    code, out = run("S2", "--assignment", assignment(tmp_path), "--junit", j)
    assert code == 1 and "TC-2.2" in out


@pytest.mark.parametrize("outcome", ["skip", "xfail", "fail", "error"])
def test_non_passed_outcomes_exit_1(tmp_path, outcome):
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", []), ("b", ["TC-2.2"], outcome, [])])
    code, out = run("S2", "--assignment", assignment(tmp_path), "--junit", j)
    assert code == 1 and "TC-2.2" in out and "TC-2.1" not in out.replace("TC-2.1x", "")


def test_pass_with_budget_warning_counts_as_passed_and_prints_warning(tmp_path):
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", []), ("b", ["TC-2.2"], "pass", ["measured=9 limit=5"])])
    code, out = run("S2", "--assignment", assignment(tmp_path), "--junit", j)
    assert code == 0 and "measured=9" in out


@pytest.mark.parametrize("sid", ["S7a", "s7a", "S7A"])
def test_slice_id_is_case_insensitive(tmp_path, sid):
    a = assignment(tmp_path, rows=(("2", "S7a", "TC-2.1"),))
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", [])])
    code, out = run(sid, "--assignment", a, "--junit", j)
    assert code == 0, out


def test_tag_in_testcase_name_and_playwright_title_count(tmp_path):
    j = junit(tmp_path, [("test_x [TC-2.1]", [], "pass", [])])
    p = pw(tmp_path, [("[TC-2.2] title", "passed")])
    code, out = run("S2", "--assignment", assignment(tmp_path), "--junit", j, "--playwright-json", p)
    assert code == 0, out


def test_duplicate_ownership_exits_nonzero(tmp_path):
    a = assignment(tmp_path, rows=(("2", "S2", "TC-2.1"), ("2", "S3", "TC-2.1")))
    code, out = run("S2", "--assignment", a, "--junit", junit(tmp_path, [("a", ["TC-2.1"], "pass", [])]))
    assert code != 0 and "TC-2.1" in out


def test_one_tag_on_two_testcases_one_fail_exits_1(tmp_path):
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", []), ("a2", ["TC-2.1"], "fail", []),
                         ("b", ["TC-2.2"], "pass", [])])
    code, out = run("S2", "--assignment", assignment(tmp_path), "--junit", j)
    assert code == 1 and "TC-2.1" in out


def test_one_tag_on_two_testcases_both_pass_exits_0(tmp_path):
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", []), ("a2", ["TC-2.1"], "pass", []),
                         ("b", ["TC-2.2"], "pass", [])])
    code, out = run("S2", "--assignment", assignment(tmp_path), "--junit", j)
    assert code == 0, out


SPLIT = (("TC-2.1", "S2", "TC-2.1#ui", "S8"),)


def test_split_part_slice_requires_part_tag_present(tmp_path):
    a = assignment(tmp_path, rows=(("2", "S2", "TC-2.1"), ("2", "S8", "TC-2.9")), split=SPLIT)
    p = pw(tmp_path, [("[TC-2.9] x", "passed"), ("[TC-2.1#ui] y", "passed")])
    code, out = run("S8", "--assignment", a, "--playwright-json", p)
    assert code == 0, out


def test_split_part_missing_exits_1_naming_part(tmp_path):
    a = assignment(tmp_path, rows=(("2", "S2", "TC-2.1"), ("2", "S8", "TC-2.9")), split=SPLIT)
    p = pw(tmp_path, [("[TC-2.9] x", "passed")])
    code, out = run("S8", "--assignment", a, "--playwright-json", p)
    assert code == 1 and "TC-2.1#ui" in out


def test_split_part_failing_exits_1_naming_part(tmp_path):
    a = assignment(tmp_path, rows=(("2", "S2", "TC-2.1"), ("2", "S8", "TC-2.9")), split=SPLIT)
    p = pw(tmp_path, [("[TC-2.9] x", "passed"), ("[TC-2.1#ui] y", "failed")])
    code, out = run("S8", "--assignment", a, "--playwright-json", p)
    assert code == 1 and "TC-2.1#ui" in out


def test_part_tag_does_not_satisfy_base_tag(tmp_path):
    a = assignment(tmp_path, rows=(("2", "S2", "TC-2.1"),), split=SPLIT)
    j = junit(tmp_path, [("a", ["TC-2.1#ui"], "pass", [])])
    code, out = run("S2", "--assignment", a, "--junit", j)
    assert code == 1 and "TC-2.1" in out


def test_range_token_expands_inclusively(tmp_path):
    a = assignment(tmp_path, rows=(("2", "S2", "TC-2.1..3"),))
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", []), ("b", ["TC-2.2"], "pass", [])])
    code, out = run("S2", "--assignment", a, "--junit", j)
    assert code == 1 and "TC-2.3" in out


@pytest.mark.parametrize("token", ["TC-2.5..3", "TC-2.1..", "TC-2.a..4", "TC-2.1..TC-3.4"])
def test_malformed_range_exits_nonzero(tmp_path, token):
    a = assignment(tmp_path, rows=(("2", "S2", token),))
    code, out = run("S2", "--assignment", a, "--junit", junit(tmp_path, []))
    assert code not in (0, 1) and token in out  # malformed input: distinct non-zero code, names the token


RELEASE_ROWS = (("N", "S9", "TC-N.7"),)


def rr(tmp_path, status):
    p = tmp_path / "release-run.json"
    p.write_text(json.dumps({"schema": 1, "tier": "T3", "project": "bp-x",
                             "results": [{"tc": "TC-N.7", "status": status, "warnings": [], "evidence": "e"}]}))
    return p


def test_release_report_missing_exits_1(tmp_path):
    a = assignment(tmp_path, rows=RELEASE_ROWS)
    code, out = run("S9", "--assignment", a, "--junit", junit(tmp_path, []),
                    "--release-report", tmp_path / "absent.json")
    assert code == 1 and "TC-N.7" in out


def test_release_report_failed_exits_1(tmp_path):
    a = assignment(tmp_path, rows=RELEASE_ROWS)
    code, out = run("S9", "--assignment", a, "--junit", junit(tmp_path, []),
                    "--release-report", rr(tmp_path, "failed"))
    assert code == 1 and "TC-N.7" in out


def test_release_report_passed_exits_0(tmp_path):
    a = assignment(tmp_path, rows=RELEASE_ROWS)
    code, out = run("S9", "--assignment", a, "--junit", junit(tmp_path, []),
                    "--release-report", rr(tmp_path, "passed"))
    assert code == 0, out


def test_release_tc_ignores_junit_pass(tmp_path):
    a = assignment(tmp_path, rows=RELEASE_ROWS)
    j = junit(tmp_path, [("a", ["TC-N.7"], "pass", [])])
    code, out = run("S9", "--assignment", a, "--junit", j, "--release-report", rr(tmp_path, "failed"))
    assert code == 1


def test_defer_release_run_reports_deferred_and_ignores(tmp_path):
    a = assignment(tmp_path, rows=(("N", "S9", "TC-N.7"), ("2", "S9", "TC-2.1")))
    j = junit(tmp_path, [("a", ["TC-2.1"], "pass", [])])
    code, out = run("S9", "--assignment", a, "--junit", j, "--defer-release-run")
    assert code == 0 and "DEFERRED" in out and "TC-N.7" in out


def test_defer_release_run_still_fails_other_tcs(tmp_path):
    a = assignment(tmp_path, rows=(("N", "S9", "TC-N.7"), ("2", "S9", "TC-2.1")))
    code, out = run("S9", "--assignment", a, "--junit", junit(tmp_path, []), "--defer-release-run")
    assert code == 1 and "TC-2.1" in out


@pytest.mark.parametrize("sid", ["S1", "s1"])
def test_s1_owns_zero_tcs_against_real_assignment(sid):
    assert REAL_ASSIGNMENT.exists()
    code, out = run(sid, "--assignment", REAL_ASSIGNMENT)
    assert code == 0, out
    assert "0" in out

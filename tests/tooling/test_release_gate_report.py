"""Self-tests of scripts/release_gate_report.py (plan S9, "Gate report").

Synthetic JUnit + Playwright + budgets fixtures pin the gate logic: tier semantics (T1 defers the
release-run TCs, T3 requires them), required-vs-rolled-up evidence, budget breaches never gating
(G-20), the release-run JSON written in the Slice 1 tool-contract format, and the waiver/G8 rules.
The G5 leg drives the REAL traceability script, so the two tools' document contracts cannot drift.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "scripts" / "release_gate_report.py"


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, timeout=120)


def make_junit(path: Path, passed: list[str], failed: list[str] = (), skipped: list[str] = (),
               budgets: list[str] = ()) -> Path:
    cases = []
    for group, child in ((passed, ""), (failed, "<failure message='x'/>"), (skipped, "<skipped/>")):
        for tc in group:
            props = f'<properties><property name="tc" value="{tc}"/></properties>'
            cases.append(f'<testcase classname="g" name="t_{tc.replace(".", "_")}">{props}{child}</testcase>')
    for b in budgets:  # b: "TC-N.4 name limit within"
        tc, name, measured, limit, within = b.split("|")
        props = (
            f'<properties><property name="tc" value="{tc}"/>'
            f'<property name="budget" value="tc={tc} name={name} measured={measured} limit={limit} within={within}"/></properties>'
        )
        extra = f'<property name="budget_breach" value="tc={tc} name={name}"/>' if within == "false" else ""
        cases.append(f'<testcase classname="g" name="b_{tc.replace(".", "_")}">{props}<properties>{extra}</properties></testcase>')
    path.write_text(
        '<testsuites><testsuite name="s" tests="0">' + "".join(cases) + "</testsuite></testsuites>\n",
        encoding="utf-8",
    )
    return path


def make_ui(path: Path, tags: list[str], status: str = "expected") -> Path:
    path.write_text(json.dumps({
        "suites": [{"specs": [{"title": f"[{t}] leg", "tests": [{"status": status}]} for t in tags]}]
    }), encoding="utf-8")
    return path


REQUIRED_PYTEST = (
    [f"TC-C.{i}" for i in range(1, 14) if i != 12]
    + [f"TC-I.{i:02d}" for i in range(1, 25)]
    + [f"TC-A.{i}" for i in range(1, 31) if i != 13]
    + [f"TC-S.{i:02d}" for i in range(1, 48)]
    + ["TC-11.4", "TC-N.4", "TC-N.6", "TC-N.18", "TC-N.23"]
)


def green_args(tmp_path: Path, *extra: str) -> list[str]:
    """A fully passing T1 evidence set, minus whatever the caller overrides."""
    junit = make_junit(
        tmp_path / "junit-s9.xml", REQUIRED_PYTEST,
        budgets=[
            "TC-N.4|sanitizer-400|120.0|300.0|true",
            "TC-N.6|api-rss|10.0|200.0|true",
        ],
    )
    ui = make_ui(tmp_path / "playwright.json", ["TC-A.13", "TC-N.3", "TC-A.21#ui"])
    budgets = tmp_path / "budget-warnings.json"
    budgets.write_text("[]", encoding="utf-8")
    return [
        *extra,
        "--junit", str(junit), "--playwright-json", str(ui), "--budgets", str(budgets),
        "--release-run", str(tmp_path / "release-run.json"),
    ]


def test_all_green_t1(tmp_path: Path) -> None:
    r = run("--tier", "T1", *green_args(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    for gid in ["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7"]:
        assert f"  {gid} " in r.stdout or r.stdout.startswith(f"{gid} ") or f"{gid} " in r.stdout, gid
    assert "G8" in r.stdout and "SKIPPED" in r.stdout
    assert "DEFERRED" in r.stdout
    assert "TC-N.4 sanitizer-400: measured=120.0 limit=300.0 ok" in r.stdout


def test_failed_required_fails_its_gate(tmp_path: Path) -> None:
    junit = make_junit(tmp_path / "junit-s9.xml", [t for t in REQUIRED_PYTEST if t != "TC-C.3"], failed=["TC-C.3"])
    ui = make_ui(tmp_path / "playwright.json", ["TC-A.13", "TC-N.3", "TC-A.21#ui"])
    (tmp_path / "budget-warnings.json").write_text("[]", encoding="utf-8")
    r = run("--tier", "T1", "--junit", str(junit), "--playwright-json", str(ui),
            "--budgets", str(tmp_path / "budget-warnings.json"), "--release-run", str(tmp_path / "nope.json"))
    assert r.returncode == 1
    g0 = [ln for ln in r.stdout.splitlines() if ln.startswith("G0")]
    assert g0 and "FAIL" in g0[0]


def test_budget_breach_is_recorded_but_never_gates(tmp_path: Path) -> None:
    junit = make_junit(tmp_path / "junit-s9.xml", REQUIRED_PYTEST,
                       budgets=["TC-N.4|sanitizer-400|450.0|300.0|false"])
    ui = make_ui(tmp_path / "playwright.json", ["TC-A.13", "TC-N.3", "TC-A.21#ui"])
    warnings = tmp_path / "budget-warnings.json"
    warnings.write_text(json.dumps([{"tc": "TC-N.4", "name": "sanitizer-400", "measured": 450.0, "limit": 300.0}]),
                        encoding="utf-8")
    r = run("--tier", "T1", "--junit", str(junit), "--playwright-json", str(ui),
            "--budgets", str(warnings), "--release-run", str(tmp_path / "nope.json"))
    assert r.returncode == 0, r.stdout
    assert "BREACH — recorded exception" in r.stdout
    assert "G7" in r.stdout and "FAIL" not in [ln for ln in r.stdout.splitlines() if ln.startswith("G7")][0]


def test_missing_ui_evidence_fails_g2(tmp_path: Path) -> None:
    junit = make_junit(tmp_path / "junit-s9.xml", REQUIRED_PYTEST + ["TC-A.13"])
    ui = make_ui(tmp_path / "playwright.json", ["TC-N.3", "TC-A.21#ui"])  # A.13 only in the JUnit report
    (tmp_path / "budget-warnings.json").write_text("[]", encoding="utf-8")
    r = run("--tier", "T1", "--junit", str(junit), "--playwright-json", str(ui),
            "--budgets", str(tmp_path / "budget-warnings.json"), "--release-run", str(tmp_path / "nope.json"))
    assert r.returncode == 1
    g2 = [ln for ln in r.stdout.splitlines() if ln.startswith("G2") or "TC-A.13" in ln]
    assert any("Playwright" in ln for ln in g2)


def test_t3_requires_release_tcs_then_counts_them(tmp_path: Path) -> None:
    base = green_args(tmp_path)
    r = run("--tier", "T3", *base)
    assert r.returncode == 1
    assert "TC-N.1: no result in the provided reports (release-run)" in r.stdout
    rr = tmp_path / "release-run.json"
    rr.write_text(json.dumps({
        "schema": 1, "tier": "T3", "project": "p",
        "results": [{"tc": tc, "status": "passed", "warnings": [], "evidence": "reports/junit-release-s9.xml"}
                    for tc in ["TC-N.1", "TC-N.2", "TC-N.7", "TC-N.12", "TC-N.15", "TC-N.22", "TC-L.5"]],
    }), encoding="utf-8")
    waivers = tmp_path / "waivers.md"
    waivers.write_text(
        "# Waivers\n\n| TC | Gap | Owner | Revisit |\n|----|-----|-------|---------|\n"
        "| TC-6.21 | G-1 | qa-lead | 2026-12-01 |\n", encoding="utf-8",
    )
    r2 = run("--tier", "T3", *base, "--waivers", str(waivers))
    assert r2.returncode == 0, r2.stdout
    assert "G8" in r2.stdout


def test_write_json_matches_the_tool_contract(tmp_path: Path) -> None:
    release_tcs = ["TC-N.1", "TC-N.2", "TC-N.7", "TC-N.12", "TC-N.15", "TC-N.22", "TC-L.5"]
    junit = make_junit(tmp_path / "junit-s9.xml", REQUIRED_PYTEST + release_tcs,
                       budgets=["TC-N.4|sanitizer-400|120.0|300.0|true", "TC-N.6|api-rss|10.0|200.0|true"])
    ui = make_ui(tmp_path / "playwright.json", ["TC-A.13", "TC-N.3", "TC-A.21#ui"])
    waivers = tmp_path / "waivers.md"
    waivers.write_text(
        "| TC-6.21 | G-1 | qa-lead | 2026-12-01 |\n", encoding="utf-8",
    )
    out = tmp_path / "sub" / "release-run.json"
    rep = tmp_path / "run-report.md"
    r = run("--tier", "T3", "--junit", str(junit), "--playwright-json", str(ui),
            "--budgets", str(tmp_path / "none.json"), "--release-run", str(tmp_path / "none.json"),
            "--waivers", str(waivers), "--write-json", str(out), "--report", str(rep),
            "--project", "bp-test")
    assert r.returncode == 0, r.stdout
    data = json.loads(out.read_text())
    assert data["schema"] == 1 and data["tier"] == "T3" and data["project"] == "bp-test"
    assert [e["tc"] for e in data["results"]] == ["TC-N.1", "TC-N.2", "TC-N.3", "TC-N.7", "TC-N.12", "TC-N.15",
                                                   "TC-N.22", "TC-L.5"]
    assert all(e["status"] == "passed" and isinstance(e["warnings"], list) for e in data["results"])
    by_tc = {e["tc"]: e for e in data["results"]}
    assert Path(by_tc["TC-N.3"]["evidence"]) == ui
    assert Path(by_tc["TC-N.1"]["evidence"]) == junit
    md = rep.read_text(encoding="utf-8")
    assert "## Release-run results" in md and "| G7 Non-functional | PASS |" in md


def test_stale_release_run_is_ignored_when_writing(tmp_path: Path) -> None:
    release_tcs = ["TC-N.1", "TC-N.2", "TC-N.7", "TC-N.12", "TC-N.15", "TC-N.22", "TC-L.5"]
    junit = make_junit(tmp_path / "junit-s9.xml", REQUIRED_PYTEST + release_tcs)
    ui = make_ui(tmp_path / "playwright.json", ["TC-A.13", "TC-N.3", "TC-A.21#ui"])
    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps({"schema": 1, "tier": "T3", "project": "old",
                                 "results": [{"tc": t, "status": "failed", "warnings": [], "evidence": "x"}
                                             for t in release_tcs]}), encoding="utf-8")
    waivers = tmp_path / "waivers.md"
    waivers.write_text("| TC-6.21 | G-1 | qa-lead | 2026-12-01 |\n", encoding="utf-8")
    out = tmp_path / "release-run.json"
    r = run("--tier", "T3", "--junit", str(junit), "--playwright-json", str(ui),
            "--budgets", str(tmp_path / "none.json"), "--release-run", str(stale),
            "--waivers", str(waivers), "--write-json", str(out))
    assert r.returncode == 0, r.stdout  # the stale failures must not have leaked into the evaluation
    assert all(e["status"] == "passed" for e in json.loads(out.read_text())["results"])


def test_waiver_without_owner_fails_g8(tmp_path: Path) -> None:
    rr = tmp_path / "release-run.json"
    rr.write_text(json.dumps({"schema": 1, "tier": "T3", "project": "p",
                              "results": [{"tc": tc, "status": "passed", "warnings": [], "evidence": "e"}
                                          for tc in ["TC-N.1", "TC-N.2", "TC-N.7", "TC-N.12", "TC-N.15",
                                                     "TC-N.22", "TC-L.5"]]}), encoding="utf-8")
    waivers = tmp_path / "waivers.md"
    waivers.write_text("| TC-6.21 | G-1 |  | 2026-12-01 |\n", encoding="utf-8")
    r = run("--tier", "T3", *green_args(tmp_path, "--release-run", str(rr)), "--waivers", str(waivers))
    assert r.returncode == 1
    assert "missing owner or revisit date" in r.stdout


def test_unresolved_blocked_spec_aborts(tmp_path: Path) -> None:
    qa = tmp_path / "qa.md"
    qa.write_text(
        "# TCs\n\n## 12. Open items\n\n| Gap | What is missing | Affected TCs | Status |\n"
        "|-----|-----------------|--------------|--------|\n"
        "| G-99 | something | TC-1.1 | BLOCKED-SPEC |\n", encoding="utf-8",
    )
    uc = tmp_path / "uc.md"
    uc.write_text("# Use cases\n", encoding="utf-8")
    r = run("--tier", "T1", *green_args(tmp_path), "--qa-doc", str(qa), "--use-cases", str(uc))
    assert r.returncode == 1
    assert "BLOCKED-SPEC" in r.stdout

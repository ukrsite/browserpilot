#!/usr/bin/env python3
"""Release gate report — QA §11 gates G0-G8 (plan S9, "Gate report").

Aggregates the machine-readable reports of a run (pytest JUnit, the Playwright JSON report and
``reports/budget-warnings.json``) into the cumulative release gates, prints the verdict table, and
optionally writes the two S9 deliverables built on top of it:

* ``--tier T3 --write-json reports/release-run.json`` — the release-run report that
  ``check_tc_coverage.py`` consumes (Slice 1 tool contract): ``{"schema": 1, "tier": "T3",
  "project": "<compose project>", "results": [{"tc": ..., "status": "passed", "warnings": [...],
  "evidence": "<path>"}]}`` with exactly the eight release-run TCs
  (TC-N.1, N.2, N.3, N.7, N.12, N.15, N.22, TC-L.5).
* ``--report docs/qa/browserpilot-mvp_release_run_report.md`` — the readable release run report.

Tier semantics (decision D-10): ``--tier T1`` evaluates G0-G7 with the release-only TCs listed
as DEFERRED (never gating — exactly the ``--defer-release-run`` split the coverage tool uses);
G8 is the T3-only defect/waiver gate and shows SKIPPED at T1. ``--tier T3`` additionally requires
every deferred TC to be ``passed`` in the provided reports and gates on the waiver log
(``docs/qa/browserpilot-mvp_waivers.md``). Exit code 0 iff every evaluated gate PASSes.

How each gate is decided from reports: a gate resolves every tagged TC of its families that appears
in the provided reports — FAIL on any failed/skipped resolution or on any REQUIRED TC missing from
the tier's evidence; the parts that live outside the reports (ruff/mypy/ESLint/tsc) run upstream in
CI and Verify. Budget breaches are never failures (decision G-20) — every budget measurement is
listed, breaches also as recorded exceptions.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TAG_RE = re.compile(r"\bTC-([A-Za-z0-9]+)\.(\d+)(#[A-Za-z0-9_-]+)?")
PASSED, FAILED, SKIPPED, MISSING = "passed", "failed", "skipped", "missing"

# The eight release-run TCs (plan Slice 1 tool contract). N.3 runs in the Phase A Playwright report
# and is therefore not release-only; it belongs to the release-run JSON anyway.
RELEASE_RUN_TCS = [
    "TC-N.1",
    "TC-N.2",
    "TC-N.3",
    "TC-N.7",
    "TC-N.12",
    "TC-N.15",
    "TC-N.22",
    "TC-L.5",
]


@dataclass
class TcResult:
    """One TC's aggregated outcome across every provided report."""

    outcomes: list[tuple[str, str]] = field(default_factory=list)  # (status, "kind:path")
    warnings: list[str] = field(default_factory=list)

    @property
    def sources(self) -> list[str]:
        return sorted({src for _, src in self.outcomes})

    @property
    def status(self) -> str:
        st = [s for s, _ in self.outcomes]
        if FAILED in st:
            return FAILED
        if PASSED in st:
            return PASSED
        if SKIPPED in st:
            return SKIPPED
        return MISSING


def norm(tag: str) -> tuple[str, int]:
    m = TAG_RE.search(tag)
    return (m.group(1), int(m.group(2))) if m else ("?", -1)


def base_of(tag: str) -> str:
    return tag.split("#", 1)[0]


def match_range(tag: str, ranges: list[tuple[str, int, int]]) -> bool:
    fam, num = norm(base_of(tag))
    return any(fam.lower() == rf.lower() and lo <= num <= hi for rf, lo, hi in ranges)


# --------------------------------------------------------------------------- report readers


def read_junit(path: Path, results: dict[str, TcResult], budgets: list[dict[str, object]]) -> None:
    try:
        root = ET.parse(path).getroot()  # noqa: S314 - local CI-produced report
    except (OSError, ET.ParseError) as e:
        raise SystemExit(f"cannot read JUnit report {path}: {e}") from e
    src = f"junit:{path}"
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = FAILED
        elif case.find("skipped") is not None:
            outcome = SKIPPED
        else:
            outcome = PASSED
        tags = {
            f"TC-{fam}.{num}{part or ''}"
            for fam, num, part in TAG_RE.findall(case.get("name", "") or "")
        }
        breaches: list[str] = []
        for prop in case.iter("property"):
            name, value = prop.get("name"), (prop.get("value") or "").strip()
            if name == "tc" and value:
                tags.add(value)
            elif name == "budget_breach":
                breaches.append(value)
            elif name == "budget":
                budgets.append({"line": value, "source": str(path)})
        for tag in sorted(tags):
            rec = results.setdefault(tag, TcResult())
            rec.outcomes.append((outcome, src))
            if breaches:
                rec.warnings.extend(f"budget_breach {b}" for b in breaches)


def _walk_suites(suites):
    for s in suites or []:
        yield from s.get("specs", []) or []
        yield from _walk_suites(s.get("suites"))


def read_playwright(path: Path, results: dict[str, TcResult]) -> None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise SystemExit(f"cannot read Playwright JSON {path}: {e}") from e
    src = f"ui:{path}"
    for spec in _walk_suites(data.get("suites")):
        tests = spec.get("tests") or []
        statuses = []
        for t in tests:
            st = t.get("status")
            statuses.append(
                PASSED if st in ("expected", "flaky") else SKIPPED if st == "skipped" else FAILED
            )
        outcome = (
            SKIPPED
            if not statuses
            else FAILED
            if FAILED in statuses
            else SKIPPED
            if SKIPPED in statuses
            else PASSED
        )
        titles = [spec.get("title", "")] + [t.get("title", "") for t in tests]
        tags = {
            f"TC-{fam}.{num}{part or ''}"
            for title in titles
            for fam, num, part in TAG_RE.findall(title or "")
        }
        for tag in sorted(tags):
            results.setdefault(tag, TcResult()).outcomes.append((outcome, src))


def read_budget_warnings(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def read_release_run(path: Path, results: dict[str, TcResult]) -> None:
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise SystemExit(f"cannot read release-run report {path}: {e}") from e
    for entry in data.get("results", []):
        tc = str(entry.get("tc", ""))
        status = str(entry.get("status", MISSING))
        status = status if status in (PASSED, FAILED, SKIPPED) else MISSING
        rec = results.setdefault(tc, TcResult())
        rec.outcomes.append((status, f"release-run:{path}"))
        rec.warnings.extend(str(w) for w in entry.get("warnings", []))


# --------------------------------------------------------------------------- gate model


@dataclass
class Gate:
    gid: str
    title: str
    # families rolled up: any failed/skipped result in range fails the gate
    ranges: list[tuple[str, int, int]]
    # must resolve to passed at every tier
    required: list[str] = field(default_factory=list)
    # same, and must have Playwright-report evidence
    required_ui: list[str] = field(default_factory=list)
    # required only at T3; DEFERRED at T1
    release_required_t3: list[str] = field(default_factory=list)
    external: bool = False  # G5: decided by the traceability subprocess
    waiver_gate: bool = False  # G8: decided from the waiver log (T3 only)


GATES = [
    Gate(
        "G0",
        "Build hygiene",
        ranges=[("C", 1, 13), ("D", 22, 22), ("M", 6, 6)],
        # C.12 is the frontend vitest job (CI log evidence)
        required=[f"TC-C.{i}" for i in range(1, 14) if i != 12],
    ),
    Gate(
        "G1",
        "Safety invariants",
        ranges=[("I", 1, 24)],
        required=[f"TC-I.{i:02d}" for i in range(1, 25)],
    ),
    Gate(
        "G2",
        "Acceptance",
        ranges=[("A", 1, 30)],
        required=[f"TC-A.{i}" for i in range(1, 31) if i != 13],
        required_ui=["TC-A.13", "TC-A.21#ui"],
    ),
    Gate(
        "G3",
        "Security",
        ranges=[("S", 1, 47), ("D", 1, 29), ("L", 1, 14)],
        required=[f"TC-S.{i:02d}" for i in range(1, 48)],
        release_required_t3=["TC-L.5"],
    ),
    Gate(
        "G4",
        "State and persistence",
        ranges=[("M", 1, 7), ("F", 1, 6), ("12", 1, 20)],
        release_required_t3=["TC-N.15"],
    ),
    Gate("G5", "Use-case coverage (traceability matrix)", ranges=[], external=True),
    Gate("G6", "Provider conformance", ranges=[("P", 1, 30), ("11", 4, 4)], required=["TC-11.4"]),
    Gate(
        "G7",
        "Non-functional",
        ranges=[("N", 1, 23)],
        required=["TC-N.4", "TC-N.6", "TC-N.18", "TC-N.23"],
        required_ui=["TC-N.3"],
        release_required_t3=["TC-N.1", "TC-N.2", "TC-N.7", "TC-N.12", "TC-N.22"],
    ),
    Gate("G8", "Defects and waivers", ranges=[], waiver_gate=True),
]

# I.20 is the crash-matrix umbrella named by QA G4; covered through the I range of G1 as well.


# --------------------------------------------------------------------------- evaluation


def _pool(tc: str, results: dict[str, TcResult]) -> list[tuple[str, str]]:
    """Outcomes for a base TC id plus any split parts (TC-x.y#ui counts toward TC-x.y). Matching is
    on (family, number), so the padded (TC-S.01) and bare (TC-C.1) marker conventions agree."""
    want = norm(base_of(tc))
    pooled: list[tuple[str, str]] = []
    for tag, rec in results.items():
        if norm(base_of(tag)) == want:
            pooled += rec.outcomes
    return pooled


def _resolve(tc: str, results: dict[str, TcResult]) -> tuple[str, str | None]:
    pooled = _pool(tc, results)
    if not pooled:
        return MISSING, "no result in the provided reports"
    st = (
        FAILED
        if any(s == FAILED for s, _ in pooled)
        else PASSED
        if any(s == PASSED for s, _ in pooled)
        else SKIPPED
    )
    return st, None if st == PASSED else "not passed"


def evaluate(
    tier: str, results: dict[str, TcResult], waivers: list[dict[str, str]], trace_ok: bool | None
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for g in GATES:
        if g.waiver_gate and tier == "T1":
            rows.append(
                {"gate": g.gid, "title": g.title, "status": "SKIPPED", "reasons": [], "resolved": 0,
                 "failed": [], "skipped": [], "deferred": [], "note": "T3-only gate"}
            )
            continue
        reasons: list[str] = []
        resolved = failed = skipped = 0
        for tag, rec in sorted(results.items()):
            if match_range(tag, g.ranges):
                resolved += 1
                if rec.status == FAILED:
                    failed += 1
                    reasons.append(f"{tag}: failed in {'; '.join(sorted(rec.sources))}")
                elif rec.status == SKIPPED:
                    skipped += 1
                    reasons.append(f"{tag}: skipped")
        for tc in g.required:
            st, note = _resolve(tc, results)
            if st != PASSED:
                reasons.append(f"{tc}: {note or st}")
        for tc in g.required_ui:
            st, note = _resolve(tc, results)
            if st != PASSED:
                reasons.append(f"{tc}: {note or st}")
            elif not any(src.startswith("ui:") for _, src in _pool(tc, results)):
                reasons.append(f"{tc}: not evidenced from the Playwright report")
        deferred: list[str] = []
        if tier == "T3":
            for tc in g.release_required_t3:
                st, note = _resolve(tc, results)
                if st != PASSED:
                    reasons.append(f"{tc}: {note or st} (release-run)")
        else:
            deferred = list(g.release_required_t3)
        if g.external:
            if trace_ok is None:
                reasons.append("traceability script not run")
            elif not trace_ok:
                reasons.append("traceability script exited non-zero (missing scenario coverage)")
        if g.waiver_gate:
            if not waivers:
                reasons.append("waiver log empty or unreadable")
            for w in waivers:
                if not w.get("owner") or not w.get("revisit"):
                    reasons.append(f"waiver {w.get('tc', '?')}: missing owner or revisit date")
                st, _ = _resolve(str(w.get("tc", "")), results)
                if st == FAILED:
                    reasons.append(f"waived TC {w.get('tc')} is FAILED in the reports")
        rows.append(
            {
                "gate": g.gid,
                "title": g.title,
                "status": "FAIL" if reasons else "PASS",
                "reasons": reasons,
                "resolved": resolved,
                "failed": failed,
                "skipped": skipped,
                "deferred": deferred,
            }
        )
    return rows


# --------------------------------------------------------------------------- waiver log


WAIVER_RE = re.compile(
    r"^\|\s*(TC-[A-Za-z0-9]+\.\d+(?:#[A-Za-z0-9_-]+)?)\s*\|\s*([^|]*)\|\s*([^|]*)\|\s*([^|]*)\|"
)


def read_waivers(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        m = WAIVER_RE.match(line)
        if m:
            out.append(
                {
                    "tc": m.group(1).strip(),
                    "gap": m.group(2).strip(),
                    "owner": m.group(3).strip(),
                    "revisit": m.group(4).strip(),
                }
            )
    return out


# --------------------------------------------------------------------------- release-run JSON


def write_release_run(path: Path, project: str, results: dict[str, TcResult]) -> dict[str, object]:
    entries = []
    for tc in RELEASE_RUN_TCS:
        rec = results.get(tc)
        status = rec.status if rec else MISSING
        evidence = ""
        if rec:
            ordered = sorted(
                rec.sources,
                key=lambda s: (not s.startswith("ui:"), not s.startswith("junit:"), s),
            )
            evidence = ordered[0].split(":", 1)[1] if ordered else ""
        entries.append(
            {
                "tc": tc,
                "status": status,
                "warnings": list(dict.fromkeys(rec.warnings)) if rec else [],
                "evidence": evidence,
            }
        )
    data: dict[str, object] = {"schema": 1, "tier": "T3", "project": project, "results": entries}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    return data


# --------------------------------------------------------------------------- main


def _budget_kv(line: str) -> dict[str, str]:
    return dict(x.split("=", 1) for x in line.split() if "=" in x)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tier", choices=["T1", "T3"], default="T1")
    ap.add_argument("--junit", action="append", default=None,
                    help="JUnit XML (repeatable); default: every reports/junit-s9*.xml that exists")
    ap.add_argument("--playwright-json", type=Path, default=REPO / "reports" / "playwright-s9.json")
    ap.add_argument("--budgets", type=Path, default=REPO / "reports" / "budget-warnings.json")
    ap.add_argument("--release-run", type=Path, default=REPO / "reports" / "release-run.json")
    ap.add_argument(
        "--write-json", type=Path, default=None, help="with --tier T3: write the release-run report"
    )
    ap.add_argument(
        "--report", type=Path, default=None, help="also write a readable markdown report here"
    )
    ap.add_argument(
        "--waivers",
        type=Path,
        default=REPO / "docs" / "qa" / "browserpilot-mvp_waivers.md",
    )
    ap.add_argument(
        "--use-cases",
        type=Path,
        default=REPO / "docs" / "use-cases" / "browserpilot-mvp_use_cases.md",
    )
    ap.add_argument(
        "--qa-doc",
        type=Path,
        default=REPO / "docs" / "qa" / "browserpilot-mvp_test_cases.md",
    )
    ap.add_argument("--project", default=os.environ.get("COMPOSE_PROJECT_NAME", ""))
    args = ap.parse_args(argv)

    default_junits = sorted(str(p) for p in (REPO / "reports").glob("junit-s9*.xml"))
    junits = [Path(p) for p in (args.junit or default_junits)]
    junits = [p for p in junits if p.exists()]
    results: dict[str, TcResult] = {}
    budgets: list[dict[str, object]] = []
    for j in junits:
        read_junit(j, results, budgets)
    if args.playwright_json.exists():
        read_playwright(args.playwright_json, results)
    if not (args.write_json and args.tier == "T3"):
        # when this run WRITES the release report, a stale one must not feed it
        read_release_run(args.release_run, results)

    if Path(args.qa_doc).exists():
        # only a §12 gap row may still carry the flag; the G8 criterion sentence names the word too
        pending = [
            ln for ln in Path(args.qa_doc).read_text().splitlines()
            if ln.strip().startswith("| G-") and "BLOCKED-SPEC" in ln and "RESOLVED" not in ln
        ]
        if pending:
            print(
                f"ERROR QA section 12 still has {len(pending)} unresolved BLOCKED-SPEC gap "
                "row(s) (QA 11: none may remain after v0.6)"
            )
            return 1

    trace_ok: bool | None = None
    if Path(args.use_cases).exists() and Path(args.qa_doc).exists():
        r = subprocess.run(  # noqa: S603 - fixed repo paths, no shell
            [
                sys.executable,
                str(REPO / "scripts" / "check_traceability.py"),
                str(args.use_cases),
                str(args.qa_doc),
            ],
            capture_output=True, text=True, timeout=300, check=False,
        )
        trace_ok = r.returncode == 0

    waivers = read_waivers(Path(args.waivers))
    rows = evaluate(args.tier, results, waivers, trace_ok)
    failed_any = any(row["status"] == "FAIL" for row in rows)

    released = (
        write_release_run(args.write_json, args.project, results) if args.write_json else None
    )

    print(f"release gate report — tier {args.tier}  project {args.project or '(unset)'}")
    for j in junits:
        print(f"  junit:   {j}")
    print(f"  ui:      {args.playwright_json if args.playwright_json.exists() else '(absent)'}")
    breaches = read_budget_warnings(args.budgets)
    print(f"  budgets: {len(budgets)} result(s); {len(breaches)} recorded breach(es)")
    width = max(len(f"{g.gid} {g.title}") for g in GATES)
    for row in rows:
        detail = ""
        if row["deferred"]:
            detail = f"  DEFERRED (release-run, counted at --tier T3): {', '.join(row['deferred'])}"
        print(f"{row['gate'] + ' ' + row['title']:<{width}}  {row['status']}{detail}")
        for why in row["reasons"]:
            print(f"    - {why}")

    if budgets or breaches:
        print("\nG-20 budget results (QA-proposed working targets — recorded, never gating):")
        for b in budgets:
            kv = _budget_kv(str(b["line"]))
            mark = "ok" if kv.get("within") == "true" else "BREACH — recorded exception"
            print(
                f"  {kv.get('tc', '?')} {kv.get('name', '?')}: "
                f"measured={kv.get('measured', '?')} limit={kv.get('limit', '?')} {mark}"
            )

    if released is not None:
        n = len(released["results"])
        print(f"\nwrote {args.write_json} ({n} release-run result(s))")

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(_markdown(args, rows, budgets, breaches, released))
        print(f"wrote {args.report}")

    return 1 if failed_any else 0


def _markdown(args, rows: list[dict[str, object]], budgets, breaches, released) -> str:
    ts = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    lines = [
        "# BrowserPilot MVP — release run report",
        "",
        f"Generated by `scripts/release_gate_report.py --tier {args.tier}` on {ts}.",
        f"Compose project: `{args.project or '(unset)'}`.",
        "",
        "## Gates (QA §11)",
        "",
        "| Gate | Verdict | Notes |",
        "|------|---------|-------|",
    ]
    for row in rows:
        note = "; ".join(str(x) for x in row["reasons"])
        if row["deferred"] and not note:
            note = "release-run TCs deferred to T3: " + ", ".join(row["deferred"])
        if not note:
            note = f"{row['resolved']} TC result(s) resolved, none failed"
        lines.append(f"| {row['gate']} {row['title']} | {row['status']} | {note} |")
    if released is not None:
        lines += [
            "",
            "## Release-run results",
            "",
            "| TC | Status | Evidence | Warnings |",
            "|----|--------|----------|----------|",
        ]
        for e in released["results"]:
            warns = "; ".join(str(w) for w in e["warnings"]) or "—"
            lines.append(f"| {e['tc']} | {e['status']} | `{e['evidence']}` | {warns} |")
    lines += ["", "## G-20 budget results (QA-proposed working targets — never gating)", ""]
    if budgets:
        lines += [
            "| TC | Name | Measured | Limit | Within budget |",
            "|----|------|----------|-------|---------------|",
        ]
        for b in budgets:
            kv = _budget_kv(str(b["line"]))
            lines.append(
                f"| {kv.get('tc', '?')} | {kv.get('name', '?')} | {kv.get('measured', '?')} | "
                f"{kv.get('limit', '?')} | {kv.get('within', '?')} |"
            )
    else:
        lines.append("_No soft-budget measurements were recorded in the JUnit inputs._")
    if breaches:
        lines += ["", "### Recorded exceptions (breaches)", ""]
        lines += [f"- `{json.dumps(b, sort_keys=True)}`" for b in breaches]
    waivers = read_waivers(Path(args.waivers))
    if waivers:
        lines += [
            "",
            "## Waivers (G8)",
            "",
            "| TC | Gap | Owner | Revisit |",
            "|----|-----|-------|---------|",
        ]
        lines += [f"| {w['tc']} | {w['gap']} | {w['owner']} | {w['revisit']} |" for w in waivers]
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())

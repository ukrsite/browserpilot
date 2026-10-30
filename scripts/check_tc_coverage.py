#!/usr/bin/env python3
"""Assert every TC owned by a slice was collected and passed.

Usage:
  check_tc_coverage.py <slice-id> [--assignment FILE] [--junit FILE]...
                       [--playwright-json FILE]
                       [--release-report FILE | --defer-release-run]

Exit codes: 0 covered, 1 uncovered/failing, 2 malformed input (bad token, range,
unreadable report), 3 duplicate ownership.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ASSIGNMENT = ROOT / "docs" / "plans" / "browserpilot-mvp_tc_assignment.md"

EXIT_OK, EXIT_UNCOVERED, EXIT_MALFORMED, EXIT_DUPLICATE = 0, 1, 2, 3

TOKEN_RE = re.compile(r"^TC-([A-Za-z0-9]+)\.(\d+)(?:\.\.(\d+))?$")
TAG_RE = re.compile(r"\[(TC-[A-Za-z0-9]+\.\d+(?:#[A-Za-z0-9_-]+)?)\]")
SLICE_RE = re.compile(r"^s\d+[a-z]?$")

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"


class Malformed(Exception):
    pass


def expand(token: str) -> list[str]:
    token = token.strip()
    m = TOKEN_RE.match(token)
    if not m:
        raise Malformed(f"malformed TC token: {token!r}")
    fam, start, end = m.group(1), m.group(2), m.group(3)
    if end is None:
        return [f"TC-{fam}.{start}"]
    lo, hi, width = int(start), int(end), len(start)
    if hi < lo:
        raise Malformed(f"malformed TC range (end before start): {token!r}")
    return [f"TC-{fam}.{str(n).zfill(width)}" for n in range(lo, hi + 1)]


def expand_cell(cell: str) -> list[str]:
    out: list[str] = []
    for tok in cell.replace("`", "").split(","):
        if tok.strip():
            out += expand(tok)
    return out


def sections(text: str) -> dict[str, list[list[str]]]:
    """Map '## heading' -> table rows (cells) under it, skipping separator rows."""
    result: dict[str, list[list[str]]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            result.setdefault(current, [])
        elif current is not None and line.lstrip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and cells:
                continue
            result[current].append(cells)
    return result


def parse_assignment(path: Path):
    try:
        text = path.read_text()
    except OSError as e:
        raise Malformed(f"cannot read assignment file {path}: {e}") from e
    secs = sections(text)
    owners: dict[str, str] = {}  # tc -> slice (lowercase)
    for cells in secs.get("Assignment", [])[1:]:  # first row is the header
        if len(cells) < 3:
            continue
        slice_id = cells[1].lower()
        for tc in expand_cell(cells[2]):
            if tc in owners:
                raise DuplicateOwnership(
                    f"duplicate ownership of {tc}: slices {owners[tc]} and {slice_id}"
                )
            owners[tc] = slice_id
    splits: list[tuple[str, str, str, str]] = []  # base tc, owner, part tag, part slice
    for cells in secs.get("Split TCs", [])[1:]:
        if len(cells) >= 4:
            splits.append((cells[0], cells[1].lower(), cells[2], cells[3].lower()))
    release: set[str] = set()
    for cells in secs.get("Report sources", [])[1:]:
        if len(cells) >= 3 and cells[0] == "release-run":
            release.update(expand_cell(cells[2]))
    return owners, splits, release


class DuplicateOwnership(Exception):
    pass


Results = dict[str, list[str]]


def _add(results: Results, tag: str, outcome: str) -> None:
    results.setdefault(tag, []).append(outcome)


def read_junit(path: Path, results: Results, warnings: dict[str, list[str]]) -> None:
    try:
        root = ET.parse(path).getroot()  # noqa: S314 - local CI-produced report
    except (OSError, ET.ParseError) as e:
        raise Malformed(f"cannot read JUnit report {path}: {e}") from e
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = FAILED
        elif case.find("skipped") is not None:
            outcome = SKIPPED  # skip and xfail alike
        else:
            outcome = PASSED
        tags: set[str] = set(TAG_RE.findall(case.get("name", "")))
        breaches: list[str] = []
        for prop in case.iter("property"):
            if prop.get("name") == "tc" and prop.get("value"):
                tags.add(prop.get("value", "").strip())
            elif prop.get("name") == "budget_breach":
                breaches.append(prop.get("value", ""))
        for tag in tags:
            _add(results, tag, outcome)
            if breaches and outcome == PASSED:
                warnings.setdefault(tag, []).extend(breaches)


def _walk_suites(suites):
    for s in suites or []:
        yield from s.get("specs", []) or []
        yield from _walk_suites(s.get("suites"))


def read_playwright(path: Path, results: Results) -> None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise Malformed(f"cannot read Playwright JSON {path}: {e}") from e
    for spec in _walk_suites(data.get("suites")):
        tests = spec.get("tests") or []
        statuses = []
        for t in tests:
            st = t.get("status")
            if st in ("expected", "flaky"):
                statuses.append(PASSED)
            elif st in ("skipped",):
                statuses.append(SKIPPED)
            else:
                statuses.append(FAILED)
        if not statuses:
            outcome = SKIPPED
        elif FAILED in statuses:
            outcome = FAILED
        elif SKIPPED in statuses:
            outcome = SKIPPED
        else:
            outcome = PASSED
        titles = [spec.get("title", "")] + [t.get("title", "") for t in tests]
        tags = {tag for title in titles for tag in TAG_RE.findall(title or "")}
        for tag in tags:
            _add(results, tag, outcome)


def judge(tag: str, results: Results) -> str | None:
    """None if passed, else a reason."""
    inst = results.get(tag)
    if not inst:
        return "missing (not collected)"
    bad = [o for o in inst if o != PASSED]
    if bad:
        return f"{len(bad)} of {len(inst)} instance(s) not passed ({', '.join(sorted(set(bad)))})"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("slice_id")
    ap.add_argument("--assignment", type=Path, default=DEFAULT_ASSIGNMENT)
    ap.add_argument("--junit", type=Path, action="append", default=[])
    ap.add_argument("--playwright-json", type=Path, action="append", default=[])
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--release-report", type=Path)
    group.add_argument("--defer-release-run", action="store_true")
    args = ap.parse_args(argv)

    slice_id = args.slice_id.lower()
    try:
        if not SLICE_RE.match(slice_id):
            raise Malformed(f"malformed slice id: {args.slice_id!r}")
        owners, splits, release = parse_assignment(args.assignment)
        results: Results = {}
        warnings: dict[str, list[str]] = {}
        for j in args.junit:
            read_junit(j, results, warnings)
        for p in args.playwright_json:
            read_playwright(p, results)
    except DuplicateOwnership as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_DUPLICATE
    except Malformed as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_MALFORMED

    owned = sorted(tc for tc, s in owners.items() if s == slice_id)
    parts = [(tag, base) for base, _owner, tag, pslice in splits if pslice == slice_id]
    if not owned and not parts:
        print(f"slice {args.slice_id}: owns 0 TCs; nothing to check")
        return EXIT_OK

    release_results: dict[str, dict] = {}
    release_error: str | None = None
    if args.release_report:
        try:
            data = json.loads(args.release_report.read_text())
            release_results = {r["tc"]: r for r in data.get("results", [])}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            release_error = f"release report unreadable ({args.release_report}): {e}"

    failures: list[str] = []
    deferred: list[str] = []
    passed = 0
    for tc in owned:
        if tc in release:
            if args.defer_release_run:
                deferred.append(tc)
                continue
            if args.release_report is None:
                failures.append(f"{tc}: release-run TC, no --release-report given")
                continue
            if release_error:
                failures.append(f"{tc}: {release_error}")
                continue
            entry = release_results.get(tc)
            if entry is None:
                failures.append(f"{tc}: absent from release report")
            elif entry.get("status") != "passed":
                failures.append(f"{tc}: release report status {entry.get('status')!r}")
            else:
                passed += 1
                for w in entry.get("warnings") or []:
                    print(f"WARNING {tc}: {w}")
            continue
        reason = judge(tc, results)
        if reason:
            failures.append(f"{tc}: {reason}")
        else:
            passed += 1
            for w in warnings.get(tc, []):
                print(f"WARNING {tc}: budget_breach {w}")

    part_failures = 0
    for tag, _base in parts:
        reason = judge(tag, results)
        if reason:
            failures.append(f"{tag}: split part {reason}")
            part_failures += 1
        else:
            for w in warnings.get(tag, []):
                print(f"WARNING {tag}: budget_breach {w}")

    for tc in deferred:
        print(f"DEFERRED {tc}: release-run TC, ignored by --defer-release-run")
    for f in failures:
        print(f"FAIL {f}")
    counted = len(owned) - len(deferred)
    print(
        f"slice {args.slice_id}: {passed}/{counted} owned TCs passed, "
        f"{len(deferred)} deferred, {len(parts)} split part(s) required, "
        f"{len(failures)} failure(s)"
    )
    return EXIT_UNCOVERED if failures else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

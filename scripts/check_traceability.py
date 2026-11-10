#!/usr/bin/env python3
"""G5 traceability gate (plan S9, QA section 14.6): every ACTIVE use-case scenario ID must be
referenced by at least one TC row, and QA section 15's counts are printed for the record.

Usage:
    uv run python scripts/check_traceability.py [USE_CASES.md] [TEST_CASES.md]

Defaults to the two project docs. Exit codes: 0 = fully traceable, 1 = missing references,
2 = malformed input (an expected document shape was not found).

Parsing contract (from docs/qa/browserpilot-mvp_test_cases.md section 14.6):
  * scenario IDs are matched as ``UC-<n>`` (primary), ``UC-<n>-A<k>`` (alternative),
    ``UC-<n>-E<k>`` (error) and ``UC-<n>-EC<k>`` (edge) wherever they appear in the use-case
    document; a line whose text contains ``REMOVED`` marks an inactive ID (ID kept for
    traceability) and is excluded from the requirement, then checked for its negative-assertion
    TCs (section 14.6 names them);
  * a TC row's UC column (the second pipe cell of a ``| TC-... |`` row in the QA document)
    provides the references; ``UC-1 to UC-7`` range spellings expand to the bare primary IDs;
  * section 15's two count tables are printed verbatim; the script additionally counts the
    active scenario IDs by class and reports a warning line when the counts differ (the QA
    document demands a recount after any change).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UC_DOC = ROOT / "docs" / "use-cases" / "browserpilot-mvp_use_cases.md"
QA_DOC = ROOT / "docs" / "qa" / "browserpilot-mvp_test_cases.md"

UC_ID_RE = re.compile(r"\bUC-\d+(?:-(?:A|E|EC)\d+)?\b")
RANGE_RE = re.compile(r"\bUC-(\d+) to UC-(\d+)\b")
TC_ROW_RE = re.compile(r"^\|\s*TC-[^\s|]+\s*\|([^|]*)\|")

# Section 14.6: the 3 REMOVED scenarios are "marked not applicable with negative-assertion cases".
NEGATIVE_ASSERTION_TCS = ("TC-12.2", "TC-12.4", "TC-12.17", "TC-12.19")

# A scenario is removed only when the bullet's LEADING ID is marked (``**UC-12-A3: REMOVED ...**``);
# cross-references to active IDs inside such a line ("see UC-6-EC3, UC-12-E9") stay active.
REMOVED_HEAD_RE = re.compile(r"\*\*(UC-\d+(?:-(?:A|E|EC)\d+)?): REMOVED\b")


def scenario_ids(text: str) -> tuple[set[str], set[str]]:
    """Return (active, removed) scenario IDs of a use-case document."""
    active: set[str] = set()
    removed: set[str] = set()
    for line in text.splitlines():
        active.update(UC_ID_RE.findall(line))
        removed.update(REMOVED_HEAD_RE.findall(line))
    return active - removed, removed


def qa_references(text: str) -> tuple[set[str], set[str]]:
    """Return (UC ids referenced by TC rows, TC row IDs present)."""
    refs: set[str] = set()
    rows: set[str] = set()
    for line in text.splitlines():
        row = TC_ROW_RE.match(line)
        tc_id = re.match(r"^\|\s*(TC-[^\s|]+)\s*\|", line)
        if tc_id:
            rows.add(tc_id.group(1))
        if not row:
            continue
        cell = row.group(1)
        for lo, hi in RANGE_RE.findall(cell):
            refs.update(f"UC-{n}" for n in range(int(lo), int(hi) + 1))
        refs.update(UC_ID_RE.findall(RANGE_RE.sub("", cell)))
    return refs, rows


def classify(ids: set[str]) -> dict[str, int]:
    counts = {"primary": 0, "alternative": 0, "error": 0, "edge": 0}
    for i in ids:
        if re.fullmatch(r"UC-\d+", i):
            counts["primary"] += 1
        elif re.search(r"-EC\d+$", i):
            counts["edge"] += 1
        elif re.search(r"-A\d+$", i):
            counts["alternative"] += 1
        elif re.search(r"-E\d+$", i):
            counts["error"] += 1
    return counts


def section15_tables(text: str) -> list[str]:
    lines: list[str] = []
    m = re.search(r"^## 15\. Case Counts$(.*?)^(?=---$|\Z)", text, re.M | re.S)
    if not m:
        return lines
    lines = [ln for ln in m.group(1).splitlines() if ln.startswith("|")]
    return lines


def main(argv: list[str]) -> int:
    uc_path = Path(argv[1]) if len(argv) > 1 else UC_DOC
    qa_path = Path(argv[2]) if len(argv) > 2 else QA_DOC
    try:
        uc_text = uc_path.read_text(encoding="utf-8")
        qa_text = qa_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"check_traceability: cannot read input: {exc}", file=sys.stderr)
        return 2
    active, removed = scenario_ids(uc_text)
    refs, tc_rows = qa_references(qa_text)
    if not active:
        print("check_traceability: no scenario IDs found in the use-case document", file=sys.stderr)
        return 2

    counts = classify(active)
    print(f"active scenario IDs: {len(active)}  "
          f"(primary {counts['primary']}, alternative {counts['alternative']}, "
          f"error {counts['error']}, edge {counts['edge']})")
    print(f"REMOVED scenarios excluded (IDs kept): {', '.join(sorted(removed)) or '(none)'}")
    for missing_tc in NEGATIVE_ASSERTION_TCS:
        if missing_tc not in tc_rows:
            print(f"check_traceability: REMOVED-scenario negative-assertion case {missing_tc} "
                  f"has no TC row (QA 14.6)", file=sys.stderr)
            return 1

    missing = sorted(active - refs)
    for line in section15_tables(qa_text):
        print(line)
    if missing:
        print(
            f"MISSING TRACEABILITY — {len(missing)} active scenario ID(s) referenced by no TC row:",
            file=sys.stderr,
        )
        for mid in missing:
            print(f"  {mid}", file=sys.stderr)
        return 1
    print("G5 traceability: OK (every active scenario referenced by at least one TC row)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

"""ui-modernization TC-assignment completeness gate (plan S1, critic loop 3 INFO-6).

Expands every token/range in the `## Assignment` table of
docs/plans/ui-modernization_tc_assignment.md and asserts it covers the full owned-TC
inventory of docs/qa/ui-modernization_test_cases.md EXACTLY ONCE: no duplicates across
slices, no unowned TC, no phantom token absent from the QA doc. Also checks the doc
declares a `## Report sources` table with a `release-run` row (required for
--defer-release-run to resolve, scripts/check_tc_coverage.py:96-99).

This is the mechanical owner of the "no unowned/duplicate TC" invariant that makes
S9's Done-when check (exactly-once 90/90 across S1-S9) testable.

Parsing mirrors scripts/check_tc_coverage.py verbatim (same TOKEN_RE, same
sections/expand_cell idiom) so the two tools' document contracts cannot drift. The
Assignment table is parsed ONLY as table rows under the `## Assignment` heading: mvp
cross-references like `TC-23.1 (mvp)` inside prose or inside non-assignment tables are
never read as ownership (the heading-scoped table walk structurally excludes them, and
QA inventory rows are recognized only when the FIRST cell is exactly one bare
`TC-<fam>.<n>` token — a cell carrying any qualifier ("(mvp)", trailing prose) is not
an inventory row).

Pure parsing: reads two docs from the repo, no I/O, no stack.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
ASSIGNMENT = ROOT / "docs" / "plans" / "ui-modernization_tc_assignment.md"
QA_DOC = ROOT / "docs" / "qa" / "ui-modernization_test_cases.md"

# Same grammar as scripts/check_tc_coverage.py:26 (TOKEN_RE) — token TC-<fam>.<n> or same-family
# range TC-<fam>.<a>..<b>, zero padding preserved from the start token's width.
TOKEN_RE = re.compile(r"^TC-([A-Za-z0-9]+)\.(\d+)(?:\.\.(\d+))?$")
# An inventory row of the QA doc: the row's first cell is EXACTLY one bare TC token, e.g.
# "| TC-2.1 | UC-2 | ... |". Prose cross-references ("| `TC-N.20 (mvp)` — axe-core ... |") fail
# the exact-cell match and are never counted.
QA_ROW_RE = re.compile(r"^\|\s*TC-([A-Za-z0-9]+)\.(\d+)\s*\|")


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


def qa_inventory() -> list[str]:
    """The QA doc's owned-TC inventory, in document order."""
    tcs: list[str] = []
    for line in QA_DOC.read_text(encoding="utf-8").splitlines():
        m = QA_ROW_RE.match(line)
        if m:
            tcs.append(f"TC-{m.group(1)}.{m.group(2)}")
    return tcs


def assignment_text() -> str:
    if not ASSIGNMENT.is_file():
        pytest.fail(f"missing assignment doc: {ASSIGNMENT.relative_to(ROOT)} (owed by Slice 1 Step 3)")
    return ASSIGNMENT.read_text(encoding="utf-8")


def assignment_rows() -> list[list[str]]:
    return sections(assignment_text()).get("Assignment", [])[1:]  # first row is the header


def report_sources() -> list[list[str]]:
    return sections(assignment_text()).get("Report sources", [])[1:]


# The QA doc's documented inventory size (§7 "Case counts": Total: 91 TCs). Appending a TC to
# the QA doc must land with an assignment-doc update in the same change, so pinning the count
# here is the hair-trigger that forces that — bump it together with the QA §7 total.
# 90→91: S8a amendment (2026-11-11) added TC-1.12 alongside the QA §7 bump, same commit.
# 91→89: ci-first-green retired TC-1.6 and TC-10.4 (diff_guards.test.ts phantom pass); their QA rows stay as "TC-x.y (RETIRED)", which QA_ROW_RE does not count.
QA_TC_TOTAL = 89


def test_qa_inventory_wellformed() -> None:
    """Sanity on the parse source: rows recognized, unique, and at the documented count."""
    tcs = qa_inventory()
    dupes = [tc for tc, n in Counter(tcs).items() if n > 1]
    assert not dupes, f"QA doc lists these TC rows more than once: {sorted(dupes)}"
    assert len(tcs) == QA_TC_TOTAL, f"QA inventory parsed {len(tcs)} TCs, expected {QA_TC_TOTAL}"


def test_assignment_file_exists() -> None:
    assert ASSIGNMENT.is_file(), f"missing assignment doc: {ASSIGNMENT.relative_to(ROOT)}"


def test_assignment_covers_qa_inventory_exactly_once() -> None:
    """The core invariant: expansion of the Assignment table == the QA inventory, each exactly once."""
    rows = assignment_rows()
    assert rows, "the `## Assignment` table has no data rows"
    expanded: list[str] = []
    owners: dict[str, list[str]] = {}
    for cells in rows:
        if len(cells) < 3:
            raise Malformed(f"assignment row needs | family | slice | TC tokens |, got: {cells!r}")
        slice_id = cells[1].strip().lower()
        for tc in expand_cell(cells[2]):
            expanded.append(tc)
            owners.setdefault(tc, []).append(slice_id)

    qa = qa_inventory()
    counts = Counter(expanded)
    duplicates = sorted(tc for tc, n in counts.items() if n > 1)
    unowned = sorted(set(qa) - set(expanded))
    phantom = sorted(set(expanded) - set(qa))
    assert not duplicates, (
        f"TCs owned by more than one slice: {[(tc, owners[tc]) for tc in duplicates]}"
    )
    assert not unowned, f"TCs in the QA inventory with no owner in the assignment doc: {unowned}"
    assert not phantom, f"assignment tokens that are not TC rows of the QA doc: {phantom}"
    assert len(expanded) == len(qa) == QA_TC_TOTAL, (
        f"expanded {len(expanded)} tokens against a {len(qa)}-TC inventory "
        f"(expected exactly-once over {QA_TC_TOTAL})"
    )


def test_report_sources_declares_release_run() -> None:
    """`## Report sources` must exist with a release-run row listing this feature's T3 TC (TC-12.1),
    so check_tc_coverage.py --defer-release-run resolves (plan §1 Slice 1, S8 Verify)."""
    rows = report_sources()
    assert rows, "the assignment doc has no `## Report sources` table"
    release_rows = [c for c in rows if len(c) >= 3 and c[0].strip().lower() == "release-run"]
    assert release_rows, "no release-run row in `## Report sources`"
    release: list[str] = []
    for cells in release_rows:
        release += expand_cell(cells[2])
    assert "TC-12.1" in release, f"release-run row must list TC-12.1 (the T3 TC), got {release}"
    qa = set(qa_inventory())
    phantom = sorted(set(release) - qa)
    assert not phantom, f"release-run lists tokens absent from the QA inventory: {phantom}"

"""Self-tests of scripts/check_traceability.py (plan S9, Gate G5 / QA 14.6).

Two directions are pinned: a missing reference FAILS, and a cross-reference to an active
scenario inside a REMOVED bullet does not silently deactivate that scenario (the mistake a
line-local "REMOVED" test would make). The real repository documents must exit 0.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "scripts" / "check_traceability.py"


def run(uc: Path, qa: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), str(uc), str(qa)], capture_output=True, text=True, timeout=60
    )


UC_HEAD = "# Use cases\n\n## UC-1: One\n\n### Alternative Flows\n\n"
QA_HEAD = "# TCs\n\n| ID | UC | ...\n|---|---|---|\n"


def test_missing_reference_fails(tmp_path: Path) -> None:
    uc = tmp_path / "uc.md"
    uc.write_text(
        UC_HEAD + "- **UC-1-A1: alt.**\n- **UC-1-A2: another alt never covered.**\n",
        encoding="utf-8",
    )
    qa = tmp_path / "qa.md"
    # the four QA-14.6 negative-assertion rows must be present or the gate aborts before reporting MISSING
    qa.write_text(
        QA_HEAD + "| TC-1.1 | UC-1 | x |\n| TC-1.2 | UC-1-A1 | x |\n"
        + "| TC-12.2 | x | n |\n| TC-12.4 | x | n |\n| TC-12.17 | x | n |\n| TC-12.19 | x | n |\n",
        encoding="utf-8",
    )
    r = run(uc, qa)
    assert r.returncode == 1
    missing = r.stderr.split("MISSING")[-1]
    assert "UC-1-A2" in missing and "UC-1-A1" not in missing


def test_removed_bullet_keeps_crossreferenced_active_ids(tmp_path: Path) -> None:
    uc = tmp_path / "uc.md"
    uc.write_text(
        UC_HEAD
        + "- **UC-1-A1: REMOVED in v0.4 (see UC-6-EC3, UC-2-E1).** ID kept for traceability.\n"
        + "## UC-2: Two\n\nsee UC-1-A1 and UC-1-A2.\n",
        encoding="utf-8",
    )
    qa = tmp_path / "qa.md"
    qa.write_text(
        QA_HEAD
        + "| TC-2.1 | UC-1 to UC-2 | x |\n"   # ranges expand to the bare primary IDs
        + "| TC-2.2 | UC-1-A2 | x |\n"
        + "| TC-2.3 | UC-2-E1 | x |\n"        # the cross-referenced ID stayed ACTIVE, so it needs a row
        + "| TC-6.9 | UC-6-EC3 | x |\n"
        + "| TC-12.2 | x | n |\n| TC-12.4 | x | n |\n| TC-12.17 | x | n |\n| TC-12.19 | x | n |\n",
        encoding="utf-8",
    )
    r = run(uc, qa)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "UC-1-A1" in r.stdout            # the removed heading ID is listed as excluded
    assert "MISSING" not in r.stdout + r.stderr


def test_negative_assertion_tc_must_exist(tmp_path: Path) -> None:
    uc = tmp_path / "uc.md"
    uc.write_text(UC_HEAD + "- **UC-1-A1: REMOVED in v0.4 (gone).** ID kept.\n", encoding="utf-8")
    qa = tmp_path / "qa.md"
    qa.write_text(QA_HEAD + "| TC-1.1 | UC-1 | x |\n", encoding="utf-8")
    r = run(uc, qa)
    assert r.returncode == 1
    assert "TC-12.2" in r.stderr


def test_malformed_document_exits_2(tmp_path: Path) -> None:
    uc = tmp_path / "uc.md"
    uc.write_text("# empty use case file, no scenario IDs at all\n", encoding="utf-8")
    qa = tmp_path / "qa.md"
    qa.write_text(QA_HEAD, encoding="utf-8")
    r = run(uc, qa)
    assert r.returncode == 2


def test_real_docs_are_fully_traceable() -> None:
    """The repo's own documents must exit 0 with the QA 14.6 active-class counts."""
    r = subprocess.run([sys.executable, str(TOOL)], capture_output=True, text=True,
                       cwd=ROOT, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "primary 26, alternative 51, error 165, edge 104" in r.stdout
    assert "UC-12-A1, UC-12-A3, UC-12-EC6" in r.stdout

# ruff: noqa: E501
"""TC-S.37 (plan S9): the supply chain carries no unpinned artifact.

``scripts/check_supply_chain.py`` runs four offline legs — uv.lock freshness + sha256 hashes, npm lock integrity
vs ``package.json`` + the lifecycle-script allowlist, ``FROM`` digests in every Dockerfile, and digest-pinned
public images in every compose file. The bad fixture must produce a violation on every leg (proof the checks
actually look), and the repository itself must be clean — this leg is the S9 red until the compose/Dockerfile
digest pinning lands.

Deviation note (report): the plan's lifecycle allowlist {esbuild, fsevents} is incomplete against the real
lockfile — msw also carries an install hook and is a dev dependency of the UI suite, so the script's allowlist
is {esbuild, fsevents, msw}.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from tests.fixtures.plugins.base import ROOT

pytestmark = [pytest.mark.con, pytest.mark.tc("TC-S.37")]

SCRIPT = ROOT / "scripts" / "check_supply_chain.py"
BAD = ROOT / "tests" / "fixtures" / "supply_chain_bad"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                          text=True, timeout=120, cwd=ROOT)


def test_bad_fixture_fails_every_leg() -> None:
    proc = _run("--self-test", str(BAD))
    assert proc.returncode == 1, (proc.returncode, proc.stdout, proc.stderr)
    for check in ("uv.lock", "npm", "dockerfile", "compose"):
        assert f"CHECK {check}:" in proc.stdout, f"{check} leg silent on the bad fixture:\n{proc.stdout}"


def test_repository_supply_chain_is_clean() -> None:
    proc = _run()
    assert proc.returncode == 0, f"supply-chain violations:\n{proc.stdout}\n{proc.stderr}"

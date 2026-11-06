# ruff: noqa: E501
"""Named KILL barrier points (plan S7b; pairs with the fake provider's barrier hook in providers/fake.py).

A script step (or fault) carrying ``"barrier": "<name>"`` makes the scripted provider create
``$BP_ORCH_BARRIER_DIR/<name>.hit`` and park. This fixture-side object releases it (``<name>.go``) or hard-exits
the provider's process at that exact point (``<name>.exit`` -> ``os._exit`` inside the orchestrator: the crash
lands deterministically mid-run, which no SQL-poll barrier can promise — the SQL barriers in kill.py race the
dispatch commit, these do not).

Compose stacks reach the container through the bind mount added in docker-compose.test.yml
(``reports/barriers`` on the host, gitignored, wiped at session start); in-process loop tests point
``BP_ORCH_BARRIER_DIR`` at a session tmp directory instead. Barrier names must be unique per test (the TC id
is the convention).
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.fixtures.plugins.base import ROOT

_SUFFIXES = ("hit", "go", "exit")


class Barriers:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.touched: set[str] = set()

    def path(self, name: str, suffix: str) -> Path:
        self.touched.add(name)
        return self.root / f"{name}.{suffix}"

    def reset(self, name: str) -> None:
        """Drop every marker for a name (call before the run whose arrival you want to wait for)."""
        for suffix in _SUFFIXES:
            with contextlib.suppress(OSError):
                self.path(name, suffix).unlink()

    def wait(self, name: str, timeout: float = 120.0) -> None:
        deadline = time.monotonic() + timeout
        while not self.path(name, "hit").exists():
            if time.monotonic() >= deadline:
                raise AssertionError(f"barrier {name!r} never reached")
            time.sleep(0.05)

    def go(self, name: str) -> None:
        self.path(name, "go").touch()

    def kill_at(self, name: str) -> None:
        """The process hard-exits the next time it parks at this barrier."""
        self.path(name, "exit").touch()


@pytest.fixture
def barriers(request: pytest.FixtureRequest) -> Iterator[Barriers]:
    if os.environ.get("COMPOSE_PROJECT_NAME"):
        root = ROOT / "reports" / "barriers"
        root.mkdir(parents=True, exist_ok=True)
        # the bind is shared by host (pytest) and container (orchestrator) uids; reports/ is gitignored test state
        with contextlib.suppress(OSError):
            os.chmod(root, 0o777)  # noqa: S103
        for stale in root.glob("*.??*"):
            with contextlib.suppress(OSError):
                if stale.suffix.lstrip(".") in _SUFFIXES:
                    stale.unlink()
    else:
        root = request.getfixturevalue("tmp_path_factory").mktemp("barriers")
    os.environ["BP_ORCH_BARRIER_DIR"] = str(root)
    ctl = Barriers(root)
    yield ctl
    for name in ctl.touched:
        ctl.reset(name)

"""pytest plugin (plan S8): thin wrapper over ``tests/fixtures/ui_seed.py`` for pytest-driven specs.

Exposes the ``ui_seed`` fixture — an object with ``.state(name)``, ``.clock_shift(table, id, seconds,
column="created_at")``, ``.kill(service)`` and ``.restart(service)`` — so a Python test can put the
database into a named UI state and address rows by id without going through the CLI. All work happens
in-process against the same compose project (``COMPOSE_PROJECT_NAME``); the functions are the exact ones
``python -m tests.fixtures.ui_seed`` dispatches to.
"""

from __future__ import annotations

from typing import Any

import pytest


class UiSeed:
    def state(self, name: str) -> dict[str, Any]:
        from tests.fixtures import ui_seed as tool

        tool._pause_loops()
        try:
            tool._reset()
            ids = tool.STATES[name]()
        finally:
            tool._resume_loops()
        return {"state": name, "ids": ids}

    def clock_shift(self, table: str, row_id: str, seconds: float, column: str = "created_at") -> int:
        from tests.fixtures import ui_seed as tool
        from tests.fixtures.plugins.clock import Clock

        c = Clock(tool._stack())
        if table == "sessions":
            return c.shift_session(row_id, seconds)
        if table == "approvals":
            return c.shift_approval(row_id, seconds)
        return c.shift_task(row_id, seconds, columns=(column,))

    def kill(self, service: str) -> None:
        from tests.fixtures import ui_seed as tool

        tool._stack().run("kill", service)

    def restart(self, service: str) -> None:
        from tests.fixtures import ui_seed as tool
        from tests.fixtures.plugins.kill import Kill

        k = Kill(tool._stack())
        if k.running(service):
            k.restart(service)
        else:
            k.start(service)
        k.wait_running(service)


@pytest.fixture
def ui_seed() -> UiSeed:
    return UiSeed()

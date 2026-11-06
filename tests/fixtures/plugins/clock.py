"""CLK fixture (plan S4, QA 2.4 CLK, gap G-3): DB-clock shifts by the owner connection, backwards only.

Every helper moves timestamps INTO THE PAST by ``seconds`` (a non-positive shift is refused, so production-style rows
are never forward-dated) and keeps the row CHECKs valid: an approval's ``requested_at`` moves with ``expires_at``, and a
session's ``created_at`` moves with its expiries. ``tasks.verifying_started_at`` is guarded by ``tasks_guard``, so its
shift runs in one owner transaction that disables the guard triggers and re-enables them ``ENABLE ALWAYS`` before commit.
(Mock-app ``created_at`` has its own endpoint: ``MockApi.set_created_at``, gap G-4.)
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.plugins.base import Stack, _sqlx_run, _to_dollar

_TASK_GUARDED = ("tasks", "approvals")
_RESTORE = (
    "DO $do$ DECLARE r record; BEGIN FOR r IN SELECT c.relname, t.tgname FROM pg_trigger t "
    "JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal AND c.relname = ANY(ARRAY["
    + ",".join(f"'{t}'" for t in _TASK_GUARDED)
    + "]) LOOP EXECUTE format('ALTER TABLE %I ENABLE ALWAYS TRIGGER %I', r.relname, r.tgname); END LOOP; END $do$"
)


class Clock:
    def __init__(self, stack: Stack) -> None:
        self.stack = stack

    @staticmethod
    def _backwards(seconds: float) -> float:
        if seconds <= 0:
            raise ValueError("CLK shifts are backwards only: seconds must be positive")
        return float(seconds)

    def _owner(self, statements: list[tuple[str, list[Any]]]) -> list[dict[str, Any]]:
        return _sqlx_run(self.stack, "owner", statements)

    def _update(self, table: str, assignments: list[str], where: str, seconds: float, params: list[Any]) -> int:
        """UPDATE ``table`` setting each ``col = col - interval``; returns the number of rows changed."""
        sets = ", ".join(f"{col} = {col} - make_interval(secs => %s)" for col in assignments)
        sql = f"WITH u AS (UPDATE {table} SET {sets} WHERE {where} RETURNING 1) SELECT count(*) AS n FROM u"  # noqa: S608
        shifted = [seconds] * len(assignments)
        return int(self._owner([_to_dollar(sql, [*shifted, *params])])[0]["n"])

    def shift_session(self, session_id: str, seconds: float) -> int:
        """Age a BrowserPilot session: created_at moves with both expiries (keeps absolute_expires_at > created_at)."""
        s = self._backwards(seconds)
        return self._update("sessions", ["created_at", "last_seen_at", "idle_expires_at", "absolute_expires_at"],
                            "id = %s", s, [session_id])

    def shift_approval(self, approval_id: str, seconds: float) -> int:
        """Age an approval: requested_at moves with expires_at (keeps expires_at > requested_at)."""
        s = self._backwards(seconds)
        return self._update("approvals", ["requested_at", "expires_at"], "id = %s", s, [approval_id])

    def shift_heartbeat(self, service: str, seconds: float) -> int:
        return self._update("service_heartbeats", ["beat_at"], "service = %s", self._backwards(seconds), [service])

    def shift_orchestrator_status(self, seconds: float) -> int:
        return self._update("orchestrator_status", ["beat_at"], "id = 1", self._backwards(seconds), [])

    def shift_task(self, task_id: str, seconds: float, *, columns: tuple[str, ...] = ("created_at",)) -> int:
        """Shift task timestamps (``created_at``, ``verifying_started_at``, ...). Runs with the task guards disabled
        and re-enabled ``ENABLE ALWAYS`` in the same transaction."""
        s = self._backwards(seconds)
        allowed = {
            "created_at",
            "verifying_started_at",
            "verification_overdue_at",
            "started_at",
            "lease_expires_at",
            "intake_lease_expires_at",
        }
        if not set(columns) <= allowed:
            raise ValueError(f"unsupported task columns {sorted(set(columns) - allowed)}")
        sets = ", ".join(f"{c} = CASE WHEN {c} IS NULL THEN NULL ELSE {c} - make_interval(secs => %s) END"
                         for c in columns)
        sql = f"WITH u AS (UPDATE tasks SET {sets} WHERE id = %s RETURNING 1) SELECT count(*) AS n FROM u"  # noqa: S608
        stmts = [(f"ALTER TABLE {t} DISABLE TRIGGER USER", []) for t in _TASK_GUARDED]
        stmts.append(_to_dollar(sql, [*([s] * len(columns)), task_id]))
        stmts.append((_RESTORE, []))
        # the helper prints the rows of the LAST statement, so end with a plain existence probe
        stmts.append(_to_dollar("SELECT count(*) AS n FROM tasks WHERE id = %s", [task_id]))
        return int(self._owner(stmts)[0]["n"])


@pytest.fixture
def clock(stack: Stack, bp_base) -> Clock:
    return Clock(stack)

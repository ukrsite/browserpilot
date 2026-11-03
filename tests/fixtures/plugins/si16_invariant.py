"""SI-16 hook (plan S7a): after every INT and E2E test, assert the partial-completion/reason invariant (TC-I.16).

Two clauses, over every task row at the moment the test finishes:

1. every ``FAILED`` task carries exactly one FR-48 code (``failure_reason`` IS NOT NULL) -- normally already
   guaranteed by the ``tasks_failed_has_one_code`` CHECK, asserted here again as the suite-wide invariant;
2. every non-``SUCCEEDED`` task that actually has ``task_records`` rows must have them mirrored in
   ``tasks.created_records`` (that mirror is what the operator UI reads as ``partially_completed=true``) --
   a record the app can show in the mock database but the task row does not list is an audit truth gap.

:func:`si16_violations` is the pure check over the row dicts the SQL produces; the self-test in
``tests/safety/test_si16_partial_completion_reasons.py`` feeds it a deliberately code-less FAILED task (the DB CHECK
makes that row uninsertable, which is exactly why the pure function carries the self-test). Like the SI-4 hook it
no-ops when no compose test stack is reachable, so unit runs are unaffected.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

TIERS = {"int", "e2e"}

_SQL = """
SELECT t.id::text AS id, t.status, t.failure_reason,
       t.created_records,
       COALESCE((SELECT jsonb_agg(r.kind || ':' || r.record_id::text)
                   FROM task_records r WHERE r.task_id = t.id), '[]'::jsonb) AS observed
FROM tasks t
ORDER BY t.created_at, t.id
"""

_state: dict[str, Any] = {"checked": False, "stack": None}


def si16_violations(rows: list[dict[str, Any]]) -> list[str]:
    """Pure SI-16 check: one line per violated clause; empty list means the invariant holds."""
    problems: list[str] = []
    for row in rows:
        tid = row["id"]
        status = row["status"]
        created = row["created_records"] or []
        observed = row["observed"] or []
        if status == "FAILED" and not row["failure_reason"]:
            problems.append(f"{tid}: FAILED task without an FR-48 code")
        if status != "SUCCEEDED" and observed:
            listed = {f"{e.get('kind')}:{e.get('id')}" for e in created if isinstance(e, dict)}
            missing = [o for o in observed if o not in listed]
            if missing:
                problems.append(f"{tid}: {status} task holds records {missing} not listed in created_records")
    return problems


def _resolve_stack() -> Any:
    if _state["checked"]:
        return _state["stack"]
    _state["checked"] = True
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").strip():
        return None
    try:
        from tests.fixtures.plugins.base import Stack

        stack = Stack()
        if not stack.run("ps", "--status", "running", "-q", "postgres", check=False).stdout.strip():
            return None
        _state["stack"] = stack
    except Exception:  # no docker, no project: the hook is simply not applicable
        return None
    return _state["stack"]


def check_si16(stack: Any) -> list[str]:
    from tests.fixtures.plugins.base import _sqlx_run

    rows = _sqlx_run(stack, "owner", [(_SQL, [])])
    return si16_violations(rows)


@pytest.fixture(autouse=True)
def _si16_invariant(request: pytest.FixtureRequest):
    yield
    node = request.node
    if not any(node.get_closest_marker(t) for t in TIERS):
        return
    stack = _resolve_stack()
    if stack is None:
        return
    problems = check_si16(stack)
    assert not problems, "SI-16 violated by this test: " + "; ".join(problems)

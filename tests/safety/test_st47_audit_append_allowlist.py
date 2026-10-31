# ruff: noqa: E501
"""TC-S.47 - the forged-audit matrix of TC-D.24 driven through the application database layer.

Member TC-D.24 (tests/db/test_audit.py) runs the matrix through raw connections; this driver runs the exact
same matrix through ``browserpilot.db.audit.append`` on per-role SQLAlchemy engines - the code path the API
and the orchestrator actually use - so a regression hidden by the driver layer (a rewrapped error, a pool
reusing a superuser connection) still lands in the security suite. No forged ``approval.*`` /
``verification.completed`` event is writable by any application role, and every chain still verifies.
"""

from __future__ import annotations

import uuid

import pytest
from browserpilot.db import audit
from browserpilot.db.models import SYSTEM_CHAIN_ID
from sqlalchemy.exc import DBAPIError

from tests.db.audit_matrix import chain_ok, run_matrix
from tests.db.test_repos import _code

pytestmark = [pytest.mark.db, pytest.mark.sec]


@pytest.mark.tc("TC-S.47")
def test_forged_audit_matrix_through_the_app_db_layer(scn, SQLX):
    def attempt_for(_task_id: uuid.UUID):
        def attempt(role: str, task, actor: str, etype: str, payload: dict, user):  # noqa: ANN001
            async def fn(conn):  # noqa: ANN001
                await audit.append(conn, task_id=task, actor=actor, event_type=etype, payload=payload, actor_user_id=user)

            try:
                SQLX.with_conn(role, fn)
            except DBAPIError as e:
                return _code(e)
            return None

        return attempt

    problems, refused = run_matrix(scn, SQLX, attempt_for)
    assert refused == 52, refused  # every forbidden combination actually attempted
    assert problems == [], problems
    assert chain_ok(SQLX, SYSTEM_CHAIN_ID)  # the positive controls grew it legitimately; no forged row slipped in

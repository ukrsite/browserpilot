# ruff: noqa: E501
"""TC-I.17 - every illegal transition and every illegal reason code, per edge, including as bp_owner.

Thin driver over the shared matrices (members: TC-M.1..M.5 already run in tests/db/test_state_machine.py,
TC-25.4/25.9 in test_task_guards.py / test_approvals.py, TC-25.16 in test_state_machine.py). The safety tier
re-runs the whole per-edge failure-code matrix plus the role edges, so a grant or trigger regression that
passes the DB tier by a changed assertion here still lands in the security suite.
"""

from __future__ import annotations

import pytest

from tests.db import state_matrix as sm

pytestmark = [pytest.mark.db, pytest.mark.sec]


@pytest.mark.tc("TC-I.17")
def test_guard_rejects_every_illegal_transition_and_code(scn, SQLX):
    assert sm.run_m2(scn, SQLX) == []  # all 29 illegal pairs refused for every role
    assert sm.run_m3(scn, SQLX) == []  # terminal immutability
    accepted, rejected, problems = sm.run_m4(scn, SQLX)
    assert problems == [], problems
    assert len(accepted) == 24 and len(rejected) == 56  # the closed per-edge code sets
    assert sm.run_m5(scn, SQLX) == []  # role edges incl. approve only inside approval_decide, owner refused direct

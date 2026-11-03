# ruff: noqa: E501
"""TC-M.7 -- every legal task-state edge was exercised by this S7b run (plan S7b, D-11(8)).

Assertion-only, no synthesis: the ``edge_collector`` plugin (tests/fixtures/plugins/edge_collector.py) records
the ``(from, to)`` pairs of every ``task.state_changed`` audit row each test leaves behind, into
``reports/edges-s7b.json``; this test (forced last by the plugin's ``pytest_collection_modifyitems``) only
compares that set against ``domain.state_machine.LEGAL_EDGES``. Synthetic forging is structurally impossible
here anyway -- the tasks guards refuse a fabricated pre-state (INSERT must be a fresh PENDING row),
``verifying_started_at`` is auto-set by the RUNNING->VERIFYING edge, VERIFYING->terminal belongs to the
definer, and tasks rows cannot be deleted -- so the only honest matrix is the one the tests actually walked.

Edge attribution for this run: PENDING->RUNNING everywhere; PENDING->FAILED / RUNNING->FAILED in
test_task_edge_flows.py and the limit battery; the four ->CANCELLED edges in test_cancel_states.py;
RUNNING->AWAITING / AWAITING->RUNNING / VERIFYING->SUCCEEDED in any happy run; AWAITING->FAILED in the
rejection (st15) and expiry (st18) batteries; VERIFYING->FAILED in test_task_edge_flows.py.
"""

from __future__ import annotations

import json
import os

import pytest
from browserpilot.domain.state_machine import LEGAL_EDGES

from tests.fixtures.plugins.base import ROOT

pytestmark = pytest.mark.int

_REPORT = ROOT / "reports" / "edges-s7b.json"


@pytest.mark.tc("TC-M.7")
def test_every_legal_transition_edge_was_walked() -> None:
    assert os.environ.get("COMPOSE_PROJECT_NAME"), (
        "TC-M.7 must run inside a stack-scoped selection: without a compose project the collector records "
        "nothing and this test would be a rubber stamp"
    )
    assert _REPORT.exists(), f"edge report missing at {_REPORT}: the collector never ran against a stack"
    observed = {tuple(pair) for pair in json.loads(_REPORT.read_text())}
    missing = {tuple(edge) for edge in LEGAL_EDGES} - observed
    assert not missing, (
        "legal transitions this run never produced: "
        + ", ".join(sorted(f"{f}->{t}" for f, t in missing))
    )

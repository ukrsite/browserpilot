# ruff: noqa: E501
"""TC-N.8 (S7c): same script, same seed — replayed runs trace identically.

QA N.8: two replays of the same scripted flow must show the same action sequence, the same
validation outcomes and the same approval payload hashes. The two runs are separate tests (one per
slot) with per-slot customer names — the mock app dedupes records globally, so a second run of the
*identical* instruction in one test would collide (the record-collision warning in
``test_provider_wire_runs``); the slot tag is normalised out of the trace, which is exactly the
"different customer name, same flow" replay the QA row describes. Volatile identifiers (uuids,
hashes, timestamps, page-ref/record numbers) are normalised away; every structural field — action
types, validation results, policy classes, step states, audit event types/actors/payload shapes —
is compared verbatim. The approval hash property is additionally pinned per row: re-deriving the
canonical payload hash from the stored row must equal the stored ``action_payload_hash``.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import httpx
import pytest
from browserpilot.domain.approval_payload import canonical_json

from tests.integration.core.test_redaction_audit import _leak_script
from tests.integration.scan import runner

pytestmark = [pytest.mark.int]

_TRACE: dict[str, dict[str, Any]] = {}

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_HEX = re.compile(r"\b[0-9a-f]{64}\b")
_TS = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(\+\d{2}:\d{2}|Z)?")
_DIGITS = re.compile(r"\d+")


def _norm(obj: Any, *, slot: str) -> str:
    s = json.dumps(obj, sort_keys=True, default=str)
    # case-insensitive: params_rules casefolds stored names, script fills keep the literal case
    s = re.sub(re.escape(f"Delta Determinism {slot}"), "<CUSTOMER>", s, flags=re.IGNORECASE)
    s = _UUID.sub("U", s)
    s = _HEX.sub("H", s)
    s = _TS.sub("T", s)
    return _DIGITS.sub("N", s)


def _record_trace(slot: str, operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    run = sqlx("owner")
    customer = f"Delta Determinism {slot}"
    sp.custom(_leak_script(f"n8{slot}", customer, create=True), name=f"s7c-n8-{slot}")
    before = mock_api.counts()
    task_id = runner.submit(operator_client, f"Create a new customer {customer}")
    final = runner.approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final
    after = mock_api.counts()

    steps = run(
        "SELECT seq, action_type, validation_result, policy_class, state, proposed_action"
        " FROM task_steps WHERE task_id = %s ORDER BY seq",
        [task_id],
    )
    audit = run(
        "SELECT seq, actor, event_type, payload FROM audit_events WHERE task_id = %s"
        " ORDER BY chain_id, seq",
        [task_id],
    )
    approvals = run(
        "SELECT kind, status, payload, action_payload_hash FROM approvals"
        " WHERE task_id = %s ORDER BY requested_at, id",
        [task_id],
    )
    task_row = run("SELECT params, status FROM tasks WHERE id = %s", [task_id])[0]
    for a in approvals:  # the stored hash == SHA-256 of the stored (display) payload minus form_id
        d = json.loads(json.dumps(a["payload"], default=str))
        if isinstance(d.get("target"), dict):
            d["target"].pop("form_id", None)
        digest = hashlib.sha256(canonical_json(d)).hexdigest()
        assert digest == a["action_payload_hash"], f"approval payload hash not reproducible: {a['kind']}"

    _TRACE[slot] = {
        "steps": [_norm(dict(s), slot=slot) for s in steps],
        "audit": [_norm(dict(r), slot=slot) for r in audit],
        "approvals": [_norm({k: v for k, v in a.items() if k != "action_payload_hash"}, slot=slot)
                      for a in approvals],
        "params": _norm(task_row["params"], slot=slot),  # QA: compare extracted params too
        "terminal_state": task_row["status"],  # QA: compare the terminal state
        "mock_delta": {k: after[k] - before[k] for k in after if isinstance(after[k], int)},
    }
    assert _TRACE[slot]["steps"] and _TRACE[slot]["audit"], "empty trace (vacuous comparator)"


@pytest.mark.tc("TC-N.8")
def test_n8_replay_a(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    _record_trace("A", operator_client, sqlx, sp, mock_api)


@pytest.mark.tc("TC-N.8")
def test_n8_replay_b(operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    _record_trace("B", operator_client, sqlx, sp, mock_api)


@pytest.mark.tc("TC-N.8")
def test_n8_traces_identical() -> None:
    assert {"A", "B"} <= set(_TRACE), "a replay leg did not run"
    a, b = _TRACE["A"], _TRACE["B"]
    assert a["steps"] == b["steps"], "action sequence diverged"
    assert a["audit"] == b["audit"], "audit event sequence diverged"
    assert a["approvals"] == b["approvals"], "approval trail diverged"
    assert a["params"] == b["params"], "extracted params diverged"
    assert a["terminal_state"] == b["terminal_state"], "terminal state diverged"
    assert a["mock_delta"] == b["mock_delta"], "record effects diverged"


@pytest.mark.tc("TC-N.8")
def test_n8_pure_functions_give_identical_results_twice() -> None:
    """QA N.8 also-and-foremost: the deterministic core itself — each pure function called twice
    with identical inputs returns identical outputs (NFR-12), independent of any run."""
    from browserpilot.domain.redaction_patterns import redact_text

    sample: dict[str, Any] = {"b": 2, "a": {"z": [3, 1, {"k": "unicode ü"}]}, "c": None, "d": "x" * 64}
    assert canonical_json(sample) == canonical_json(sample)
    assert canonical_json({"a": 1, "b": 2}) == canonical_json({"b": 2, "a": 1}), "JCS is key-order dependent"
    leaky = f"sk-test-{sample['d']} Bearer abc123. worker-CANARY-password-0012 {json.dumps(sample)}"
    assert redact_text(leaky) == redact_text(leaky)
    masked, counts = redact_text(leaky)
    assert counts and masked != leaky, "vacuous: redact_text matched nothing to be twice-deterministic about"

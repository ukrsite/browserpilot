# ruff: noqa: E501
"""Self-tests of TAP, KILL, CLK and the operator fixtures (no `tc` tag), plus the S4 tracer-through-TAP check."""

from __future__ import annotations

import json
import time

import httpx
import pytest

from tests.e2e.test_tracer_customer_scope import (
    BETA,
    _csrf,
    _pending_approval,
    _submit,
    _wait_task,
)
from tests.fixtures.plugins.canaries import plant_row, unplant
from tests.fixtures.plugins.operators import login_status

pytestmark = pytest.mark.int


# ---------------------------------------------------------------------------------------------------- TAP
def test_tap_records_and_forwards_every_rpc(tap):
    r = httpx.get(tap.base + "/healthz", headers={"Authorization": "Bearer abc", "Cookie": "s=1"}, timeout=30)
    assert r.status_code == 200  # forwarded to the worker's health route
    # the orchestrator's periodic health probe also crosses the tap, so the check filters by path
    rec = [x for x in tap.records() if x["path"] == "/healthz"]
    assert len(rec) == 1 and rec[0]["status"] == 200 and rec[0]["action"] == "pass"
    headers = {k.lower(): v for k, v in rec[0]["request_headers"].items()}
    assert headers["authorization"] == "<redacted>" and headers["cookie"] == "<redacted>"
    assert "abc" not in json.dumps(rec)
    assert [x for x in tap.records(since=rec[0]["seq"]) if x["path"] == "/healthz"] == []
    tap.clear()
    assert tap.records() == []


def test_tap_control_api_requires_its_token(tap):
    assert httpx.get(tap.base + "/__tap__/records", timeout=30).status_code == 401
    assert httpx.get(tap.base + "/__tap__/records", headers={"X-Tap-Token": "wrong"}, timeout=30).status_code == 401
    assert httpx.get(tap.base + "/__tap__/health", timeout=30).status_code == 200
    assert httpx.post(tap.base + "/__tap__/rules", headers={"X-Tap-Token": tap.token},
                      json=[{"route": "/x", "action": "explode"}], timeout=30).status_code == 422


def test_tap_injects_delay_drop_and_reset_per_route_and_only_for_that_route(tap):
    tap.inject("/healthz", "delay", delay_ms=1500, times=1)
    t0 = time.monotonic()
    assert httpx.get(tap.base + "/healthz", timeout=30).status_code == 200
    assert time.monotonic() - t0 >= 1.4
    t0 = time.monotonic()
    assert httpx.get(tap.base + "/healthz", timeout=30).status_code == 200  # `times: 1` is spent
    assert time.monotonic() - t0 < 1.0

    tap.inject("/healthz", "drop", hold_s=4)
    with pytest.raises(httpx.TimeoutException):
        httpx.get(tap.base + "/healthz", timeout=1.5)
    assert httpx.get(tap.base + "/other-route-not-ruled", timeout=30).status_code in (200, 401, 404, 405)

    tap.inject("/healthz", "reset", times=1)
    with pytest.raises(httpx.TransportError):
        httpx.get(tap.base + "/healthz", timeout=10)
    assert httpx.get(tap.base + "/healthz", timeout=30).status_code == 200
    # the dropped request is recorded only after its hold_s sleep completes: poll within a bound
    deadline = time.monotonic() + 10
    actions: set[str] = set()
    while time.monotonic() < deadline:
        actions = {r["action"] for r in tap.records() if r["path"] == "/healthz"}
        if {"delay", "drop", "reset", "pass"} <= actions:
            break
        time.sleep(0.25)
    assert {"delay", "drop", "reset", "pass"} <= actions
    tap.clear_rules()
    assert httpx.get(tap.base + "/healthz", timeout=30).status_code == 200


def test_tracer_run_goes_through_the_tap(tap, operator_client, sqlx, mock_verify, load_script):
    """The orchestrator reaches the worker only through the TAP: a customer-scope run leaves >= 1 recorded RPC."""
    load_script("tracer_customer")
    assert mock_verify(BETA).json()["count"] == 0
    tap.clear()
    task_id = _submit(operator_client)
    _wait_task(operator_client, task_id, {"AWAITING_APPROVAL"})
    appr = _pending_approval(operator_client, task_id)
    d = operator_client.post(f"/api/approvals/{appr['id']}/decision",
                             json={"decision": "approve", "payload_hash": appr["payload_hash"]},
                             headers=_csrf(operator_client))
    assert d.status_code == 200, d.text
    assert _wait_task(operator_client, task_id, {"SUCCEEDED"}, timeout=120)["status"] == "SUCCEEDED"
    recs = tap.records()
    assert len(recs) >= 1, "the TAP recorded no orchestrator-to-worker RPC"
    # DELETE /v1/contexts/{id} legitimately answers 204 No Content; every other RPC is a 200
    assert all(r["status"] in (200, 204) for r in recs), [(r["path"], r["status"]) for r in recs if r["status"] not in (200, 204)]
    assert any(r["method"] == "POST" for r in recs)
    assert "worker-rpc-token" not in json.dumps(recs)


# ---------------------------------------------------------------------------------------------------- KILL
def test_kill_stops_and_restarts_a_service_and_the_fixture_restores_it(kill, mock_api, stack):
    assert kill.running("mock-app")
    kill.kill("mock-app")
    assert not kill.running("mock-app")
    kill.start("mock-app")
    kill.wait_running("mock-app")
    mock_api.refresh()  # the restarted container is published on a new host port
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if httpx.get(mock_api.base + "/healthz", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            mock_api.refresh()
            time.sleep(1)
    else:
        raise AssertionError("mock-app did not recover")
    with pytest.raises(ValueError):
        kill.kill("not-a-service")


def test_kill_when_a_database_barrier_is_reached(kill, mock_api, mock_owner, stack):
    mock_owner("INSERT INTO customers (name) VALUES ('Barrier Customer')")
    kill.when(mock_owner, "SELECT 1 FROM customers WHERE name = 'Barrier Customer'", "tap", action="stop")
    assert not kill.running("tap")
    # the fixture restarts `tap` at teardown (see test_kill_fixture_restarted_tap)


def test_kill_fixture_restarted_tap(kill):
    assert kill.running("tap")


# ---------------------------------------------------------------------------------------------------- CLK
def test_clock_shifts_are_backwards_only_and_keep_checks_valid(clock, operator_client, sqlx):
    owner = sqlx("owner")
    sess = owner("SELECT id, created_at, idle_expires_at, absolute_expires_at FROM sessions ORDER BY created_at DESC LIMIT 1")[0]
    assert clock.shift_session(sess["id"], 600) == 1
    after = owner("SELECT created_at, idle_expires_at, absolute_expires_at FROM sessions WHERE id = %s", [sess["id"]])[0]
    from datetime import datetime
    delta = lambda a, b: (datetime.fromisoformat(a) - datetime.fromisoformat(b)).total_seconds()  # noqa: E731
    assert round(delta(sess["idle_expires_at"], after["idle_expires_at"])) == 600
    assert round(delta(sess["created_at"], after["created_at"])) == 600
    assert after["absolute_expires_at"] > after["created_at"]
    with pytest.raises(ValueError):
        clock.shift_session(sess["id"], 0)
    with pytest.raises(ValueError):
        clock.shift_heartbeat("verifier", -5)


def test_clock_shifts_heartbeats_and_guarded_task_columns(clock, sqlx, stack, kill):
    owner = sqlx("owner")
    # S6/TC-26.2 made the heartbeat ride the verifier's claim transaction, so a live verifier rewrites this row on
    # every poll (~1s) -- a beat can land between the shift and the read. Stop the service for the measurement;
    # the kill fixture starts it again at teardown.
    kill.stop("verifier")
    owner("INSERT INTO service_heartbeats (service, instance) VALUES ('verifier', 'selftest') ON CONFLICT (service) DO UPDATE SET beat_at = now()")
    assert clock.shift_heartbeat("verifier", 45) == 1
    age = owner("SELECT extract(epoch FROM now() - beat_at)::float AS a FROM service_heartbeats WHERE service = 'verifier'")[0]["a"]
    assert 44 <= age <= 120
    owner("INSERT INTO orchestrator_status (id, instance) VALUES (1, 'selftest') ON CONFLICT (id) DO UPDATE SET beat_at = now()")
    assert clock.shift_orchestrator_status(31) == 1
    # a task row (planted CANCELLED) has verifying_started_at NULL: created_at shifts, the NULL column stays NULL; the
    # guards are back in ENABLE ALWAYS state afterwards
    unplant(stack)
    plant_row(stack, "snapshots", "clock-selftest")
    task = owner("SELECT id, extract(epoch FROM created_at)::float AS e FROM tasks ORDER BY created_at DESC LIMIT 1")[0]
    assert clock.shift_task(task["id"], 3600, columns=("created_at", "verifying_started_at")) == 1
    moved = owner("SELECT extract(epoch FROM created_at)::float AS e, verifying_started_at FROM tasks WHERE id = %s", [task["id"]])[0]
    assert round(task["e"] - moved["e"]) == 3600 and moved["verifying_started_at"] is None
    modes = owner("SELECT t.tgname, t.tgenabled::text AS tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal AND c.relname IN ('tasks','approvals')")
    assert modes and all(m["tgenabled"] == "A" for m in modes), modes
    with pytest.raises(ValueError):
        clock.shift_task(task["id"], 5, columns=("status",))
    unplant(stack)


# ---------------------------------------------------------------------------------------------------- operators
def test_second_operator_disabled_user_and_role_switch(second_operator_client, second_operator, disabled_user,
                                                       role_switch, edge_url, _origin, operator_client, auditor_client):
    assert second_operator_client.get("/api/auth/session").status_code == 200
    assert second_operator.username != "olivia"
    assert login_status(edge_url, _origin, disabled_user) == 401
    # independent sessions for both operators
    assert operator_client.get("/api/auth/session").status_code == 200
    role_switch("adam", "auditor")
    from tests.fixtures.plugins.base import _logged_in
    demoted = _logged_in(edge_url, _origin, "adam", second_operator.password)
    try:
        body = demoted.get("/api/auth/session").json()
        assert json.dumps(body).count("auditor") >= 1
    finally:
        demoted.close()
    with pytest.raises(ValueError):
        role_switch("adam", "root")

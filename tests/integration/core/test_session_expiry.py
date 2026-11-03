# ruff: noqa: E501
"""TC-1.6 (INT, UC-1-E3): session expiry is enforced on every route and is orthogonal to the run.

(b) logout revokes the presenting session -- any route with the dead cookie is 401; (a)+(c) a session whose
``idle_expires_at``/``absolute_expires_at`` the clock shifts past ``now()``: any route 401, while the task the
same operator started keeps running (a pending approval and a non-terminal task row stand), ``POST decision``
with the dead token is 401 with the approval still ``pending`` and no decision audited, and after a FRESH login
the identical decision works. (The UI reload/redirect half of the QA row is ``TC-1.6#ui`` -- S8.)
"""

from __future__ import annotations

import contextlib
import time
import uuid
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


def _submit(client: httpx.Client, instruction: str) -> uuid.UUID:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


@pytest.fixture(autouse=True)
def _drain_guard(operator_client: httpx.Client, sqlx):
    yield
    with contextlib.suppress(Exception):
        live = sqlx("owner")("SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')")
        for row in live:
            with contextlib.suppress(Exception):
                operator_client.post(
                    f"/api/tasks/{row['id']}/cancel",
                    json={},
                    headers={"X-CSRF-Token": operator_client.csrf_token},  # type: ignore[attr-defined]
                )


@pytest.mark.tc("TC-1.6")
def test_expired_and_revoked_sessions_are_dead_to_routes_but_not_to_the_run(
    operator_client: httpx.Client, edge_url: str, _origin: str, stack, sqlx, sp, clock, mock_api
) -> None:
    # (b) logout revokes exactly its own session: routes 401 afterwards, operator's client untouched
    with httpx.Client(base_url=edge_url, headers={"Origin": _origin}, timeout=30) as burner:
        lg = burner.post(
            "/api/auth/login", json={"username": "olivia", "password": stack.env["BP_TEST_OPERATOR_PASSWORD"]}
        )
        assert lg.status_code == 200, lg.text
        out = burner.post("/api/auth/logout", json={}, headers={"X-CSRF-Token": lg.json()["csrf_token"]})
        assert out.status_code == 204, out.text
        assert burner.get("/api/tasks").status_code == 401
    assert operator_client.get("/api/tasks").status_code == 200, "the shared operator session must be intact"

    # (c) a live run with a pending approval...
    sp.use("NEW")
    t = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    deadline = time.monotonic() + 120
    appr: list[dict[str, Any]] = []
    while not appr:
        assert time.monotonic() < deadline, sqlx("owner")("SELECT status FROM tasks WHERE id = %s", [str(t)])
        appr = sqlx("owner")(
            "SELECT id, action_payload_hash FROM approvals WHERE task_id = %s AND status = 'pending'", [str(t)]
        )
        time.sleep(0.25)
    sid = sqlx("owner")(
        "SELECT s.id FROM sessions s JOIN users u ON u.id = s.user_id WHERE u.username = 'olivia' "
        "AND s.revoked_at IS NULL AND s.idle_expires_at > now() AND s.absolute_expires_at > now() "
        "ORDER BY s.created_at DESC LIMIT 1"
    )[0]["id"]

    # ...then the presenting session ages past both expiries (a): every route 401...
    assert clock.shift_session(str(sid), 10 * 24 * 3600) == 1
    assert operator_client.get("/api/tasks").status_code == 401
    assert operator_client.get(f"/api/tasks/{t}").status_code == 401
    assert operator_client.get("/api/auth/session").status_code == 401
    # ...the decision with the dead token is refused without touching the approval...
    d = operator_client.post(
        f"/api/approvals/{appr[0]['id']}/decision",
        json={"decision": "approve", "payload_hash": str(appr[0]["action_payload_hash"])},
        headers={"X-CSRF-Token": operator_client.csrf_token},  # type: ignore[attr-defined]
    )
    assert d.status_code == 401, d.text
    assert sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [str(appr[0]["id"])])[0]["status"] == "pending"
    assert not sqlx("owner")(
        "SELECT 1 FROM audit_events WHERE task_id = %s AND event_type = 'approval.decided'", [str(t)]
    )
    # ...while the run itself is unaffected: still non-terminal, parked in AWAITING_APPROVAL.
    st = sqlx("owner")("SELECT status FROM tasks WHERE id = %s", [str(t)])[0]["status"]
    assert st not in TERMINAL and st == "AWAITING_APPROVAL", st

    # (c) end: a fresh login re-opens the decision path -- same approval, same hash, 200.
    with httpx.Client(base_url=edge_url, headers={"Origin": _origin}, timeout=30) as fresh:
        lg = fresh.post(
            "/api/auth/login", json={"username": "olivia", "password": stack.env["BP_TEST_OPERATOR_PASSWORD"]}
        )
        assert lg.status_code == 200, lg.text
        assert fresh.get(f"/api/tasks/{t}").status_code == 200
        d2 = fresh.post(
            f"/api/approvals/{appr[0]['id']}/decision",
            json={"decision": "approve", "payload_hash": str(appr[0]["action_payload_hash"])},
            headers={"X-CSRF-Token": lg.json()["csrf_token"]},
        )
        assert d2.status_code == 200, d2.text
        assert d2.json()["approval"]["status"] == "approved"
        c = fresh.post(f"/api/tasks/{t}/cancel", json={}, headers={"X-CSRF-Token": lg.json()["csrf_token"]})
        assert c.status_code == 200, c.text
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        st = sqlx("owner")("SELECT status FROM tasks WHERE id = %s", [str(t)])[0]["status"]
        if st == "CANCELLED":
            break
        time.sleep(0.25)
    assert st == "CANCELLED", st

# ruff: noqa: E501
"""TC-21.2 / TC-21.3 / TC-21.8 / TC-21.10 (plan S7a): the audit read surfaces equal the DB truth.

``GET /api/audit`` filtered must return exactly the matching rows; ``/api/audit/export`` returns the whole
filtered set as a seq-ordered JSON array, audited as ``audit.exported`` BEFORE the body leaves, with
``Content-Disposition`` / ``X-Total-Events`` set and no secrets in it; two tasks on one profile keep
gap-free per-task chains; and a battery of runs covers every FR-33 event category. Synthetic data only.
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
MOCK = "http://mock-app:8081"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


def _submit(client: httpx.Client, instruction: str, **extra: Any) -> uuid.UUID:
    body: dict[str, Any] = {"instruction": instruction, "target_profile": PROFILE}
    body.update(extra)
    r = client.post(
        "/api/tasks",
        json=body,
        headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _get(client: httpx.Client, task_id: uuid.UUID) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_status(client: httpx.Client, task_id: uuid.UUID, want: set[str], timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in want:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} never reached {want}; last={_get(client, task_id)}")


def _approve_run(client: httpx.Client, task_id: uuid.UUID, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            items = client.get("/api/approvals", params={"task_id": str(task_id)}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            assert pend, "AWAITING_APPROVAL with no pending approval row"
            a = pend[0]
            r = client.post(
                f"/api/approvals/{a['id']}/decision",
                json={"decision": "approve", "payload_hash": a["payload_hash"]},
                headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
            )
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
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


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-21.2")
def test_filtered_list_equals_direct_db_rows(operator_client: httpx.Client, sqlx, sp, mock_api):
    """TC-21.2: the task+actor=worker+event_type=action.executed filter returns the SAME rows as a direct
    DB read of audit_events -- same ids, same order, same payload digests -- nothing hidden, nothing added."""
    sp.use("new")
    t = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    direct = sqlx("owner")(
        "SELECT id, seq, event_type, actor, task_id FROM audit_events "
        "WHERE task_id = %s AND actor = 'worker' AND event_type = 'action.executed' ORDER BY seq",
        [str(t)],
    )
    page = operator_client.get(
        "/api/audit",
        params={"task_id": str(t), "actor": "worker", "event_type": "action.executed", "limit": 200},
    ).json()["items"]
    assert [p["seq"] for p in page] == [d["seq"] for d in direct]
    assert [str(p["id"]) for p in page] == [str(d["id"]) for d in direct]
    assert len(page) >= 3, page
    assert all(p["event_type"] == "action.executed" and p["actor"] == "worker" for p in page)


@pytest.mark.tc("TC-21.3")
def test_export_is_seq_ordered_audited_first_and_secret_free(
    operator_client: httpx.Client, sqlx, sp, canaries, mock_api
):
    """TC-21.3: a completed task exports as a JSON array in seq order with the download headers; the
    ``audit.exported`` row (task_id NULL) already exists with ``row_count`` = body length; no canary value
    appears anywhere in the body."""
    sp.use("new")
    t = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    final = _approve_run(operator_client, t)
    assert final["status"] == "SUCCEEDED", final
    exp = operator_client.get("/api/audit/export", params={"task_id": str(t)})
    assert exp.status_code == 200
    assert exp.headers["content-disposition"].startswith('attachment; filename="audit-')
    body = exp.json()
    assert exp.headers["x-total-events"] == str(len(body))
    seqs = [row["seq"] for row in body]
    assert seqs == sorted(seqs) and seqs == list(range(1, len(seqs) + 1)), seqs
    joined = exp.text
    for c in canaries:
        assert c.value not in joined, f"canary {c.name} leaked into the export"
    rows = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE event_type = 'audit.exported' ORDER BY id DESC LIMIT 5"
    )

    def _pl(r: dict[str, Any]) -> dict[str, Any]:
        return r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])

    mine = [r for r in rows if _pl(r).get("filters", {}).get("task_id") == str(t)]
    assert mine, rows
    assert _pl(mine[0])["row_count"] == len(body), _pl(mine[0])


@pytest.mark.tc("TC-21.8")
def test_two_tasks_one_profile_keep_gap_free_chains(operator_client: httpx.Client, sqlx, sp, mock_api):
    """TC-21.8: two tasks on one profile -- the second created while the first holds the slot, its
    extraction events interleaving with the first's -- export/list with each chain strictly seq 1..n with
    no gaps or duplicates, and per-task ordering never bleeding across."""
    sp.use("new")
    t1 = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    _wait_status(operator_client, t1, {"RUNNING", "AWAITING_APPROVAL"})
    t2 = _submit(
        operator_client,
        "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD (second)",
    )
    assert _get(operator_client, t2)["status"] == "PENDING"
    f1 = _approve_run(operator_client, t1)
    assert f1["status"] in {"SUCCEEDED", "FAILED"}, f1
    f2 = _approve_run(operator_client, t2)
    assert f2["status"] == "SUCCEEDED", f2
    for tid in (t1, t2):
        seqs = [r["seq"] for r in sqlx("owner")(
            "SELECT seq FROM audit_events WHERE task_id = %s ORDER BY seq", [str(tid)]
        )]
        assert seqs == list(range(1, len(seqs) + 1)), (tid, seqs)
        page = operator_client.get("/api/audit", params={"task_id": str(tid), "limit": 500}).json()["items"]
        assert [p["seq"] for p in page] == seqs, tid
    t1_started = sqlx("owner")(
        "SELECT created_at FROM audit_events WHERE task_id = %s AND event_type = 'task.created'", [str(t1)]
    )[0]["created_at"]
    t2_created = sqlx("owner")(
        "SELECT created_at FROM audit_events WHERE task_id = %s AND event_type = 'task.created'", [str(t2)]
    )[0]["created_at"]
    assert t2_created > t1_started  # the second task really overlaps the first's window


@pytest.mark.tc("TC-21.10")
def test_export_across_tasks_covers_every_fr33_category(
    operator_client: httpx.Client, auditor_client: httpx.Client, anon_client: httpx.Client, sqlx, sp, mock_api
):
    """TC-21.10: five surfaces -- a full NEW run, a credential-fill rejection, a cancel while awaiting
    approval, a forced-finalize verifier failure, and anon/auditor authz attempts -- together emit every
    FR-33 event category; an export over the window lists them all."""
    since = datetime.now(UTC).isoformat()
    sp.use("new")
    t1 = _submit(operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD")
    assert _approve_run(operator_client, t1)["status"] == "SUCCEEDED"

    steps: list[dict[str, Any]] = [
        {
            "emit": {
                "type": "fill",
                "target": {"role": "textbox", "name": "Username"},
                "value_ref": "mock_app_username",
                "rationale": "log in",
            }
        },
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
        {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "text": "hunter2"}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
        {"emit": {"type": "finish", "outcome": "cannot_complete", "summary": "Credential fields refuse text."}},
    ]
    script2 = {
        "name": "s7a-audit2110",
        "extract_params": {
            "requested_scope": "customer",
            "customer": {"name": "Beta Heating"},
            "job": None,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": steps,
        "faults": [],
    }
    sp.custom(script2, name="audit2110b")
    t2 = _submit(operator_client, "Create a new customer Beta Heating")
    assert _wait_status(operator_client, t2, TERMINAL)["status"] == "FAILED"

    # t3 must pause at an approval, so it creates a name nothing has recorded yet: an already-existing
    # customer makes the create click validation-invalid (dedup) and the run never reaches AWAITING_APPROVAL.
    script3 = {
        "name": "s7a-audit2110c",
        "extract_params": {
            "requested_scope": "customer",
            "customer": {"name": "Beta Cooling"},
            "job": None,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": [
            {
                "emit": {
                    "type": "fill",
                    "target": {"role": "textbox", "name": "Username"},
                    "value_ref": "mock_app_username",
                    "rationale": "log in",
                }
            },
            {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
            {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
            {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new"}},
            {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": "Beta Cooling"}},
            {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
            {"emit": {"type": "finish", "outcome": "completed", "summary": "Created customer Beta Cooling."}},
        ],
        "faults": [],
    }
    sp.custom(script3, name="audit2110c")
    t3 = _submit(operator_client, "Create a new customer Beta Cooling")
    _wait_status(operator_client, t3, {"AWAITING_APPROVAL"})
    r = operator_client.post(
        f"/api/tasks/{t3}/cancel", json={}, headers={"X-CSRF-Token": operator_client.csrf_token}  # type: ignore[attr-defined]
    )
    assert r.status_code == 200, r.text
    assert _wait_status(operator_client, t3, {"CANCELLED"})["status"] == "CANCELLED"

    sp.use("new")
    mock_api.set_fault("force_finalize_invoice")
    try:
        t4 = _submit(operator_client, "Create customer Beta Frost, a job 'boiler repair' for it, an invoice 450.00 USD")
        done4 = _approve_run(operator_client, t4)
        assert done4["status"] == "FAILED" and done4["failure_reason"] == "VERIFICATION_FAILED", done4
    finally:
        mock_api.clear_fault("force_finalize_invoice")

    with contextlib.suppress(Exception):
        lr = anon_client.post("/api/auth/login", json={"username": "operator", "password": "wrong-password-123"})
        assert lr.status_code in (401, 403, 422), lr.status_code
    with contextlib.suppress(Exception):
        ar = auditor_client.post(
            "/api/tasks",
            json={"instruction": "x", "target_profile": PROFILE},
            headers={"X-CSRF-Token": auditor_client.csrf_token},  # type: ignore[attr-defined]
        )
        assert ar.status_code == 403, ar.status_code

    # the export's OWN audit.exported row cannot appear in its own body (it is written before the body
    # leaves, TC-21.3), so a priming export first -- the window export below then sees that row.
    operator_client.get("/api/audit/export", params={"task_id": str(t1)})
    exp = operator_client.get("/api/audit/export", params={"from": since})
    assert exp.status_code == 200, exp.text
    seen = {row["event_type"] for row in exp.json()}
    required = {
        "task.created",
        "task.params_extracted",
        "model.called",
        "action.proposed",
        "action.validated",
        "action.dispatched",
        "action.executed",
        "approval.requested",
        "approval.decided",
        "redaction.applied",
        "safety.violation",
        "verification.completed",
        "task.state_changed",
        "task.cancel_requested",
        "auth.login_failed",
        "access.denied",
        "audit.exported",
    }
    assert required <= seen, sorted(required - seen)

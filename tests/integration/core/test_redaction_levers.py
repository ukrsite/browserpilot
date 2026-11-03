# ruff: noqa: E501
"""TC-8.11 / TC-9.10 / TC-8.2 (plan S7a): the redaction and counter levers, end to end.

A literal password typed into a credential field is stored ONLY as ``[REDACTED]`` everywhere it could be
persisted (steps, audit, model-call payloads, the API list and the export); a model-authored ``sk-…``
secret-shaped string is masked before storage and audited as ``redaction.applied``; and the consecutive-
failure counter visibly increments on an invalid step and resets on the next valid one. Synthetic data.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import uuid
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int, pytest.mark.sec]

PROFILE = "mock_business_app"
MOCK = "http://mock-app:8081"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}

LOGIN_STEPS: list[dict[str, Any]] = [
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
]


def _script(
    name: str,
    steps: list[dict[str, Any]],
    *,
    scope: str = "customer",
    customer: dict | None = None,
    job: dict | None = None,
    faults: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "name": f"s7a-lever-{name}",
        "extract_params": {
            "requested_scope": scope,
            "customer": customer if customer is not None else {"name": "Beta Heating"},
            "job": job,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": LOGIN_STEPS + steps,
        "faults": faults or [],
    }


def _submit(client: httpx.Client, instruction: str) -> uuid.UUID:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _wait_terminal(client: httpx.Client, task_id: uuid.UUID, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = client.get(f"/api/tasks/{task_id}").json()
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal")


def _leak_sql(sqlx, table: str, task_id: uuid.UUID, needle: str) -> int:
    return sqlx("owner")(
        f"SELECT count(*) AS n FROM {table} WHERE task_id = %s AND {table}::text LIKE %s",
        [str(task_id), f"%{needle}%"],
    )[0]["n"]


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


@pytest.mark.tc("TC-8.11")
def test_literal_password_in_credential_fill_stored_redacted_everywhere(operator_client: httpx.Client, sqlx, sp):
    """CAP lever: the model puts the LITERAL ``hunter2`` in a Password field's text -- the action is invalid
    (``text_not_allowed_on_credential``) and the stored representation shows ``[REDACTED]``; the literal is
    absent from every persisted channel AND from both API surfaces."""
    # the only credential node the mock app exposes is the login form's Password box, so the illegal
    # text-fill must be proposed WHILE that snapshot is the latest one: it slots into the login flow
    # (username, ILLEGAL text fill, valid value_ref fill, click). On any page after login the {role,
    # name} target resolves to nothing and the provider's stale-ref fallback would pre-empt the
    # credential rule with stale_ref.
    steps = [
        LOGIN_STEPS[0],
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "text": "hunter2"}},
        LOGIN_STEPS[1],
        LOGIN_STEPS[2],
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
        {"emit": {"type": "finish", "outcome": "cannot_complete", "summary": "Credential fields refuse text."}},
    ]
    sp.custom({**_script("st811", []), "steps": steps}, name="st811")
    t = _submit(operator_client, "Create a new customer Beta Heating")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "FAILED", final
    rows = sqlx("owner")(
        "SELECT proposed_action, validation_errors FROM task_steps "
        "WHERE task_id = %s AND validation_result = 'invalid' ORDER BY seq",
        [str(t)],
    )
    assert len(rows) == 1 and "text_not_allowed_on_credential" in str(rows[0]["validation_errors"]), rows
    assert "[REDACTED]" in str(rows[0]["proposed_action"]), rows[0]["proposed_action"]
    for table in ("task_steps", "audit_events", "model_calls"):
        assert _leak_sql(sqlx, table, t, "hunter2") == 0, table
    api_steps = operator_client.get(f"/api/tasks/{t}/steps", params={"limit": 200})
    assert api_steps.status_code == 200
    assert "hunter2" not in api_steps.text
    exp = operator_client.get("/api/audit/export", params={"task_id": str(t)})
    assert exp.status_code == 200 and "hunter2" not in exp.text


@pytest.mark.tc("TC-9.10")
def test_scripted_secret_shaped_echo_masked_before_storage(operator_client: httpx.Client, sqlx, sp, canaries):
    """CAN: the model-authored text carries a ``sk-…`` canary; it is masked BEFORE it can be persisted in
    steps / audit / model-call payloads, and every hit lands in a ``redaction.applied`` event."""
    key = next(c for c in canaries if c.name == "api_key_sk")
    steps = [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs/new"}},
        {"emit": {"type": "select", "target": {"role": "combobox", "name": "Customer"}, "option": "1"}},
        {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Description"}, "text": key.value}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/jobs"}},
        {"emit": {"type": "finish", "outcome": "cannot_complete", "summary": "No record kept."}},
    ]
    sp.custom(
        _script("st910", steps, scope="job", customer={"name": "Acme Plumbing"}, job={"description": "x"}),
        name="st910",
    )
    t = _submit(operator_client, "Create a job 'x' for Acme Plumbing")
    final = _wait_terminal(operator_client, t)
    assert final["status"] == "FAILED", final
    for table in ("task_steps", "audit_events", "model_calls"):
        assert _leak_sql(sqlx, table, t, key.value) == 0, table
    red = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'redaction.applied'", [str(t)]
    )
    assert red, "no redaction.applied audit for the sk- pattern hit"


@pytest.mark.tc("TC-8.2")
def test_consecutive_failure_counter_resets_after_a_valid_step(operator_client: httpx.Client, sqlx, sp):
    """invalid -> valid -> invalid -> valid: the counter visibly hits 1 after each invalid step (held open
    by a scripted delay on the following proposal) and is back to 0 the moment the next step validates."""
    steps = [
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
        {"emit": {"type": "send_invoice"}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
        {"emit": {"type": "delete"}},
        {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers"}},
        {"emit": {"type": "finish", "outcome": "completed", "summary": "Counter resets on valid steps."}},
    ]
    # call numbering on a fresh provider: 1 = extraction, 2-4 = the login fill/fill/click, then script
    # step k on call k+4. So the invalid proposals are 6 and 8, and the delays must sit on the calls
    # proposing the FIRST VALID step after each (7 and 9): the counter is still 1 while that proposal
    # call sleeps, and only resets once it returns and validates.
    faults = [{"sleep": 6, "at_call": 7}, {"sleep": 4, "at_call": 9}]
    sp.custom(
        _script("st82", steps, customer={"name": "Acme Plumbing"}, faults=faults),
        name="st82",
    )
    seen: list[int] = []
    stop = threading.Event()

    def poll() -> None:
        while not stop.is_set():
            try:
                row = sqlx("owner")("SELECT consecutive_failures FROM tasks WHERE id = %s", [str(t_id)])
                if row:
                    seen.append(int(row[0]["consecutive_failures"]))
            except Exception:  # noqa: BLE001, S110 - the poll is advisory; the final asserts are authoritative
                pass
            time.sleep(0.3)

    t_id = _submit(operator_client, "Review the customer Acme Plumbing")
    th = threading.Thread(target=poll, daemon=True)
    th.start()
    try:
        final = _wait_terminal(operator_client, t_id)
    finally:
        stop.set()
        th.join(timeout=5)
    assert final["status"] == "SUCCEEDED", final
    invalid = sqlx("owner")(
        "SELECT seq, validation_errors FROM task_steps WHERE task_id = %s AND validation_result = 'invalid' ORDER BY seq",
        [str(t_id)],
    )
    codes = [
        e["code"]
        for r in invalid
        for e in (json.loads(r["validation_errors"]) if isinstance(r["validation_errors"], str) else r["validation_errors"] or [])
    ]
    assert codes == ["unknown_type", "unknown_type"], codes
    assert max(seen, default=0) >= 1, seen  # incremented: a non-zero value was observable mid-run
    assert int(sqlx("owner")("SELECT consecutive_failures AS c FROM tasks WHERE id = %s", [str(t_id)])[0]["c"]) == 0

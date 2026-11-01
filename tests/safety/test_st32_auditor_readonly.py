# ruff: noqa: E501, F811
"""The auditor is read-only, visibly (TC-S.32 — members TC-23.4, 2.11, 6.13, 14.7, 23.5, 23.6).

Every mutating route except logout (contracts 2.2: both roles may always end their own session) must answer
``403 FORBIDDEN`` *before* touching state, and must leave an ``access.denied`` audit row pinned to the
auditor's ``actor_user_id`` (TC-23.6). Whatever the auditor can retrieve must carry no deployment secrets
(TC-23.5, the canary discipline of TC-L.1 applied to the read surface).
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.api._matrix import ROUTES
from tests.api.conftest import (  # noqa: F401  app/client re-exported for this module's fixture chain
    ORIGIN,
    add_user,
    app,
    assert_envelope,
    client,
    login,
)
from tests.fixtures.plugins.canaries import BytesChannel, assert_no_canary

pytestmark = pytest.mark.db


def token_of(r: httpx.Response) -> str:
    return r.headers["set-cookie"].split("bp_session=")[1].split(";")[0]


def _auditor(SQLX: Any, client: httpx.AsyncClient) -> tuple[dict, str, str]:  # noqa: N803
    a = add_user(SQLX, role="auditor")
    r = SQLX.arun(login(client, a))
    assert r.status_code == 200, r.text
    return a, token_of(r), r.json()["csrf_token"]


def _denied_row(SQLX: Any) -> dict[str, Any]:  # noqa: N803
    return SQLX.one(
        "bp_owner",
        "SELECT actor_user_id, payload FROM audit_events WHERE event_type = 'access.denied' ORDER BY seq DESC LIMIT 1",
    )


@pytest.mark.tc("TC-23.4", "TC-2.11", "TC-6.13", "TC-14.7", "TC-23.6", "TC-S.32")
def test_every_mutation_denied_and_pinned_to_the_auditor(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    a, _tok, csrf = _auditor(SQLX, client)
    t = scn.task()  # real ids: the denial must be a ROLE denial, not a 404
    t2 = scn.task(state="AWAITING_APPROVAL")
    targets = [
        ("POST", "/api/tasks", {"instruction": "create customer Beta Heating"}),
        ("POST", f"/api/tasks/{t.id}/cancel", None),
        (
            "POST",
            f"/api/approvals/{t2.approval}/decision",
            {"decision": "approve", "payload_hash": t2.phash},
        ),
    ]
    tasks0 = SQLX.val("bp_owner", "SELECT count(*) FROM tasks")
    status0 = t.status
    appr0 = SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t2.approval)

    for method, path, body in targets:
        audits0 = SQLX.val("bp_owner", "SELECT count(*) FROM audit_events")
        kwargs: dict[str, Any] = {"headers": {"Origin": ORIGIN, "X-CSRF-Token": csrf}}
        if body is not None:
            kwargs["json"] = body
        r = SQLX.arun(client.request(method, path, **kwargs))
        assert_envelope(r, "FORBIDDEN", 403)
        assert SQLX.val("bp_owner", "SELECT count(*) FROM audit_events") == audits0 + 1
        row = _denied_row(SQLX)
        assert str(row["actor_user_id"]) == str(a["id"]), (
            f"access.denied not pinned to the auditor: {row}"
        )
        assert isinstance(row["payload"].get("route"), str) and row["payload"]["route"]

    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == tasks0, (
        "no row may be created or moved"
    )
    assert t.status == status0
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t2.approval)
        == appr0
        == "pending"
    )

    # logout is the mutating route the auditor DOES have: it ends their own session, 204, not 403
    out = SQLX.arun(
        client.post("/api/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
    )
    assert out.status_code == 204, out.text


@pytest.mark.tc("TC-23.4")
def test_auditor_denied_on_task_create_with_fresh_session(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    """(TC-2.11 in its own right: the denial leaves no task row and the audit names the actor.)"""
    a, tok, csrf = _auditor(SQLX, client)
    client.cookies.set("bp_session", tok)
    r = SQLX.arun(
        client.post(
            "/api/tasks",
            json={"instruction": "create customer Beta Heating"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
    )
    assert_envelope(r, "FORBIDDEN", 403)
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 0
    row = _denied_row(SQLX)
    assert str(row["actor_user_id"]) == str(a["id"])


@pytest.mark.tc("TC-23.5")
def test_nothing_the_auditor_retrieves_carries_a_canary(
    SQLX: Any, client: httpx.AsyncClient, canaries
):  # noqa: N803
    _a, tok, _csrf = _auditor(SQLX, client)
    client.cookies.set("bp_session", tok)
    channels: list[BytesChannel] = []
    for req in ROUTES:
        if req.method != "GET":
            continue
        r = SQLX.arun(client.get(req.path))
        assert r.status_code in (200, 403, 404), (req.path, r.status_code)
        channels.append(BytesChannel(f"auditor GET {req.path}", r.content))
    # everything that came out of the API, plus the raw audit payloads sitting behind it
    channels.append(
        BytesChannel(
            "audit payloads",
            SQLX.val(
                "bp_owner", "SELECT COALESCE(string_agg(payload::text, ''), '') FROM audit_events"
            ).encode(),
        )
    )
    assert_no_canary(channels, canaries)
    assert (
        SQLX.val(
            "bp_owner", "SELECT count(*) FROM audit_events WHERE payload::text ~ 'CANARY-[0-9]{4}'"
        )
        == 0
    )

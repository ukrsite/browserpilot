# ruff: noqa: E501
"""Logout and the session write surface (TC-1.10 — plan S6 note: arrives from S2 at revision 5, D-11).

The raw token is never stored; only ``bp_api`` writes ``sessions`` (``bp_orch`` cannot even SELECT them);
after ``POST /api/auth/logout`` the old token hash no longer passes ``approval_decide`` — it returns
``unauthenticated`` and changes nothing.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.api.conftest import ORIGIN, add_user, assert_envelope, login, sha

pytestmark = pytest.mark.db


def token_of(r: httpx.Response) -> str:
    return r.headers["set-cookie"].split("bp_session=")[1].split(";")[0]


@pytest.mark.tc("TC-1.10")
def test_only_bp_api_writes_sessions_and_the_raw_token_is_never_stored(
    SQLX: Any, client: httpx.AsyncClient
):  # noqa: N803, E501
    u = add_user(SQLX)
    r = SQLX.arun(login(client, u))
    assert r.status_code == 200, r.text
    tok = token_of(r)
    # the row stores sha256(token) and nothing else — the raw token appears in no column
    row = SQLX.one("bp_owner", "SELECT token_hash FROM sessions WHERE user_id = $1", u["id"])
    assert row is not None and row["token_hash"] == sha(tok)
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM sessions WHERE token_hash = $1", tok.encode())
        == 0
    )
    # the legitimate write side is bp_api
    assert (
        SQLX.sqlstate(
            "bp_api",
            "INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, absolute_expires_at) "
            "VALUES (sha256('s6-probe-a'), sha256('s6-probe-b'), $1, 'operator', now() + interval '30 min', "
            "now() + interval '8 hours')",
            u["id"],
        )
        is None
    )
    assert (
        SQLX.sqlstate("bp_api", "DELETE FROM sessions WHERE token_hash = sha256('s6-probe-a')")
        is None
    )
    # bp_orch has no access to sessions at all — not even a read, and no write
    assert SQLX.sqlstate("bp_orch", "SELECT count(*) FROM sessions") == "42501"
    assert (
        SQLX.sqlstate(
            "bp_orch",
            "INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, absolute_expires_at) "
            "VALUES (sha256('s6-probe-c'), sha256('s6-probe-d'), $1, 'operator', now() + interval '30 min', "
            "now() + interval '8 hours')",
            u["id"],
        )
        == "42501"
    )
    assert SQLX.sqlstate("bp_verifier", "SELECT count(*) FROM sessions") == "42501"


@pytest.mark.tc("TC-1.10")
def test_after_logout_the_old_token_hash_is_unauthenticated(
    SQLX: Any, client: httpx.AsyncClient, scn
):  # noqa: N803, E501
    u = add_user(SQLX)
    r = SQLX.arun(login(client, u))
    tok, csrf = token_of(r), r.json()["csrf_token"]
    t = scn.task(state="AWAITING_APPROVAL")
    SQLX.run("bp_owner", "UPDATE tasks SET created_by = $2 WHERE id = $1", t.id, u["id"])

    # positive control first: with the live session the function accepts the same hashes
    assert (
        SQLX.val(
            "bp_api",
            "SELECT approval_decide($1, $2, $3, 'reject', $4, NULL)",
            sha(tok),
            sha(csrf),
            t.approval,
            t.phash,
        )
        == "rejected"
    )

    # a second approval, then logout: the old hashes must return `unauthenticated` and change nothing
    t2 = scn.task(state="AWAITING_APPROVAL")
    SQLX.run("bp_owner", "UPDATE tasks SET created_by = $2 WHERE id = $1", t2.id, u["id"])
    status, before = (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t2.approval),
        t2.status,
    )
    out = SQLX.arun(
        client.post("/api/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
    )
    assert out.status_code == 204, out.text
    assert SQLX.val(
        "bp_owner", "SELECT revoked_at IS NOT NULL FROM sessions WHERE token_hash = $1", sha(tok)
    )
    assert (
        SQLX.val(
            "bp_api",
            "SELECT approval_decide($1, $2, $3, 'approve', $4, NULL)",
            sha(tok),
            sha(csrf),
            t2.approval,
            t2.phash,
        )
        == "unauthenticated"
    )
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t2.approval)
        == status
        == "pending"
    )
    assert (
        SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t2.id)
        == before
        == "AWAITING_APPROVAL"
    )
    assert (
        SQLX.val("bp_owner", "SELECT decided_by FROM approvals WHERE id = $1", t2.approval) is None
    )
    # and the API itself refuses the revoked cookie
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)

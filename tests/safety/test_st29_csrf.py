# ruff: noqa: E501, F811
"""CSRF double-submit matrix (TC-S.29 / SI-4): mutating routes refuse every broken half of the pair.

Each mutation × {missing token, another session's token, foreign Origin, absent Origin} must return
``403 CSRF_FAILED`` with zero state change (contracts 2.4: CSRF is refused before the handler runs, so
nothing is audited, no task row moves, and a failed logout must leave its session live). Login is the one
mutation with no CSRF token to send yet — Origin is its protection; a foreign or absent Origin on login is
also ``403 CSRF_FAILED`` and creates no session row. GETs are unaffected by either header.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.api._matrix import MUTATIONS, Req, fire
from tests.api.conftest import (  # noqa: F401  app/client re-exported for this module's fixture chain
    ORIGIN,
    add_user,
    app,
    assert_envelope,
    client,
    login,
    sha,
)

pytestmark = pytest.mark.db

FOREIGN = "http://csrf-attacker.invalid"
CASES = ("no-csrf", "other-session-csrf", "foreign-origin", "absent-origin")


def token_of(r: httpx.Response) -> str:
    return r.headers["set-cookie"].split("bp_session=")[1].split(";")[0]


def _pairs(SQLX: Any, client: httpx.AsyncClient) -> dict[str, str]:  # noqa: N803
    a = add_user(SQLX)
    ra = SQLX.arun(login(client, a))
    b = add_user(SQLX)
    rb = SQLX.arun(login(client, b))
    return {
        "tok": token_of(ra),
        "csrf": ra.json()["csrf_token"],
        "tok2": token_of(rb),
        "csrf2": rb.json()["csrf_token"],
    }


def _case_kwargs(case: str, s: dict[str, str]) -> dict[str, Any]:
    if case == "no-csrf":
        return {"token": s["tok"], "csrf": None, "origin": ORIGIN}
    if case == "other-session-csrf":
        return {"token": s["tok"], "csrf": s["csrf2"], "origin": ORIGIN}
    if case == "foreign-origin":
        return {"token": s["tok"], "csrf": s["csrf"], "origin": FOREIGN}
    return {"token": s["tok"], "csrf": s["csrf"], "origin": None}


@pytest.mark.tc("TC-S.29")
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize(
    "req", MUTATIONS, ids=[r.method + " " + r.path.split("/api")[1][:18] for r in MUTATIONS]
)
def test_broken_csrf_pair_is_403_with_no_state_change(
    SQLX: Any, client: httpx.AsyncClient, req: Req, case: str
):  # noqa: N803, E501
    s = _pairs(SQLX, client)
    audits0 = SQLX.val("bp_owner", "SELECT count(*) FROM audit_events")
    tasks0 = SQLX.val("bp_owner", "SELECT count(*) FROM tasks")
    sess0 = SQLX.val("bp_owner", "SELECT count(*) FROM sessions")

    r = SQLX.arun(fire(client, req, **_case_kwargs(case, s)))
    assert_envelope(r, "CSRF_FAILED", 403)

    # nothing happened anywhere: no audit, no task, no session, and (for logout) the session stays live
    assert SQLX.val("bp_owner", "SELECT count(*) FROM audit_events") == audits0
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == tasks0
    assert SQLX.val("bp_owner", "SELECT count(*) FROM sessions") == sess0
    if req.path == "/api/auth/logout":
        assert not SQLX.val(
            "bp_owner",
            "SELECT revoked_at IS NOT NULL FROM sessions WHERE token_hash = $1",
            sha(s["tok"]),
        )


@pytest.mark.tc("TC-S.29")
def test_safe_methods_need_no_csrf_pair(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    s = _pairs(SQLX, client)
    for path in ("/api/tasks", "/api/approvals", "/api/audit", "/api/providers", "/api/profiles"):
        r = SQLX.arun(fire(client, Req("GET", path, None, False), token=s["tok"]))
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
        # a foreign Origin on a GET is still fine (reads are side-effect free; no preflight bypass needed)
        r2 = SQLX.arun(fire(client, Req("GET", path, None, False), token=s["tok"], origin=FOREIGN))
        assert r2.status_code == 200, (path, r2.status_code)


@pytest.mark.tc("TC-S.29")
@pytest.mark.parametrize("origin", [None, FOREIGN], ids=["absent-origin", "foreign-origin"])
def test_login_is_origin_protected(SQLX: Any, client: httpx.AsyncClient, origin: str | None):  # noqa: N803
    u = add_user(SQLX)
    sess0 = SQLX.val("bp_owner", "SELECT count(*) FROM sessions")
    headers = {"Origin": origin} if origin is not None else {}
    r = SQLX.arun(
        client.post(
            "/api/auth/login",
            json={"username": u["username"], "password": u["password"]},
            headers=headers,
        )
    )
    assert_envelope(r, "CSRF_FAILED", 403)
    assert "set-cookie" not in r.headers or "bp_session" not in r.headers["set-cookie"]
    assert SQLX.val("bp_owner", "SELECT count(*) FROM sessions") == sess0

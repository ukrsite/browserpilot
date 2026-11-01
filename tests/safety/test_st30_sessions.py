# ruff: noqa: E501, F811
"""Session lifetime and cookie hardening (TC-S.30 / UC-1-E5/E6, SI-4): what a ``bp_session`` cookie may do.

Attributes: ``HttpOnly; SameSite=Strict; Path=/`` always, ``Secure`` when ``BP_API_COOKIE_SECURE`` is on
(contracts 2.5). Lifetime: 30 min idle sliding + 8 h absolute, enforced by the clock, not by the app's
memory. A cookie forged before login must never validate, and login must mint a fresh session id (the
session-fixation defence). Revoked or expired tokens get ``401 UNAUTHENTICATED`` on every route.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

import httpx
import pytest
from browserpilot.api.app import create_app
from browserpilot.api.settings import ApiSettings

from tests.api.conftest import (  # noqa: F401  app/client re-exported for this module's fixture chain
    ORIGIN,
    PW,
    add_user,
    app,
    assert_envelope,
    client,
    login,
    seed_session,
    sha,
)

pytestmark = pytest.mark.db


def token_of(r: httpx.Response) -> str:
    return r.headers["set-cookie"].split("bp_session=")[1].split(";")[0]


@pytest.mark.tc("TC-S.30")
def test_cookie_carries_the_declared_attributes(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    r = SQLX.arun(login(client, u))
    sc = r.headers["set-cookie"].lower()
    assert "bp_session=" in sc
    assert "httponly" in sc, sc
    assert "samesite=strict" in sc, sc  # contracts 2.5 — the double-submit backstop
    assert "path=/" in sc, sc
    assert "secure" not in sc, "db world runs cookie_secure=False"
    # the Secure variant only needs the attribute string: an httpx jar would refuse to RESEND a Secure
    # cookie over http://api.test, so a functional round trip here would test the client, not the app
    secure_app = create_app(
        ApiSettings(
            database_url=f"postgresql+asyncpg://bp_api:{PW['bp_api']}@127.0.0.1:{SQLX.port}/browserpilot",
            public_origin=ORIGIN,
            cookie_secure=True,
        )
    )
    u2 = add_user(
        SQLX
    )  # seeded outside the probe: SQLX.run must not fire while arun drives the probe

    async def _secure_probe() -> str:
        async with secure_app.router.lifespan_context(secure_app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=secure_app),
                base_url="https://api.test",
                timeout=30.0,
            ) as sc_client:
                r2 = await login(sc_client, u2)
                return r2.headers["set-cookie"]

    assert "secure" in SQLX.arun(_secure_probe()).lower()


@pytest.mark.tc("TC-S.30")
def test_forged_prelogin_cookie_never_validates(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    forged = secrets.token_urlsafe(32)
    client.cookies.set("bp_session", forged)
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)

    r = SQLX.arun(login(client, u))
    minted = token_of(r)
    assert minted != forged, "login must mint a fresh session id (session fixation, contracts 2.5)"
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM sessions WHERE token_hash = $1", sha(forged))
        == 0
    )

    # clear first: the login response added a host-scoped (api.test) cookie to the jar, while set() above
    # stores a domain-less one — both would ship and the server sees the last one parsed, not the forged one
    client.cookies.clear()
    client.cookies.set("bp_session", forged)
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)
    client.cookies.clear()
    client.cookies.set("bp_session", minted)
    assert (SQLX.arun(client.get("/api/tasks"))).status_code == 200


@pytest.mark.tc("TC-S.30")
def test_idle_window_slides_and_its_exhaustion_is_401(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    tok, _csrf = seed_session(SQLX, u["id"])
    row0 = SQLX.one(
        "bp_owner", "SELECT idle_expires_at FROM sessions WHERE token_hash = $1", sha(tok)
    )
    # pull the deadline 25 min back: still inside the window, and the request must push it past its origin
    SQLX.shift("sessions", "idle_expires_at", "token_hash = $1", 1500, sha(tok))
    client.cookies.set("bp_session", tok)
    assert (SQLX.arun(client.get("/api/tasks"))).status_code == 200
    row1 = SQLX.one(
        "bp_owner", "SELECT idle_expires_at FROM sessions WHERE token_hash = $1", sha(tok)
    )
    assert row1["idle_expires_at"] > row0["idle_expires_at"], (
        "authenticated activity must slide the idle window"
    )

    SQLX.shift("sessions", "idle_expires_at", "token_hash = $1", 1801, sha(tok))
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)


@pytest.mark.tc("TC-S.30")
def test_absolute_cap_ends_a_still_idle_sliding_session(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    tok, _csrf = seed_session(SQLX, u["id"], idle=timedelta(hours=2), absolute=timedelta(hours=8))
    # shift created_at alongside absolute so sessions_check (absolute > created) still holds: the row
    # ends up 8h old with the cap 60s in the past, while the idle window (untouched) is still open
    SQLX.shift("sessions", "created_at", "token_hash = $1", 8 * 3600 + 60, sha(tok))
    SQLX.shift("sessions", "absolute_expires_at", "token_hash = $1", 8 * 3600 + 60, sha(tok))
    client.cookies.set("bp_session", tok)
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)
    assert_envelope(
        SQLX.arun(
            client.post("/api/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": _csrf})
        ),
        "UNAUTHENTICATED",
        401,
    )


@pytest.mark.tc("TC-S.30")
def test_revoked_and_expired_sessions_are_401_everywhere(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    tok, csrf = seed_session(SQLX, u["id"], revoked=True)
    client.cookies.set("bp_session", tok)
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)
    assert_envelope(
        SQLX.arun(
            client.post(
                "/api/tasks",
                json={"instruction": "x"},
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
        ),
        "UNAUTHENTICATED",
        401,
    )
    tok2, csrf2 = seed_session(SQLX, u["id"], idle=timedelta(seconds=-5))
    client.cookies.set("bp_session", tok2)
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)

    # fresh login, logout once (204), logout again -> 401, and the first token stays dead
    u2 = add_user(SQLX)
    r = SQLX.arun(login(client, u2))
    t2, c2 = token_of(r), r.json()["csrf_token"]
    client.cookies.set("bp_session", t2)
    out = SQLX.arun(client.post("/api/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": c2}))
    assert out.status_code == 204, out.text
    out2 = SQLX.arun(
        client.post("/api/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": c2})
    )
    assert_envelope(out2, "UNAUTHENTICATED", 401)
    assert_envelope(SQLX.arun(client.get("/api/tasks")), "UNAUTHENTICATED", 401)

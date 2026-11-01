# ruff: noqa: E501, F811
"""Login oracle discipline and the per-username throttle (TC-S.31 = TC-1.4 + TC-1.7 / UC-1-E1/E2, SI-4).

Wrong-password, unknown-user and disabled-account attempts are byte-identical ``401 INVALID_CREDENTIALS``
with no observable timing gap (argon2 verify against a dummy hash for the absent user), create no session,
and are audited with a digest of the username — never the username itself. Five failures lock the SIXTH
attempt out with ``429 LOGIN_THROTTLED`` + ``Retry-After`` — even with the correct password, and even for a
username that does not exist; a success resets the counter.
"""

from __future__ import annotations

import json
import statistics
import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import (  # noqa: F401  app/client re-exported for this module's fixture chain
    ORIGIN,
    add_user,
    app,
    assert_envelope,
    client,
    sha,
)

pytestmark = pytest.mark.db


def _clear(SQLX: Any) -> None:  # noqa: N803 - the sweep must not trip its own throttle
    SQLX.run("bp_owner", "DELETE FROM login_throttle")


async def _try(client: httpx.AsyncClient, username: str, password: str) -> httpx.Response:
    return await client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"Origin": ORIGIN},
    )


@pytest.mark.tc("TC-1.4")
def test_the_three_failure_kinds_are_indistinguishable(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    d = add_user(SQLX, disabled=True)
    ghost = f"ghost-{uuid.uuid4().hex[:10]}"
    attempts = {
        "wrong-password": (u["username"], "not-the-password"),
        "unknown-user": (ghost, "whatever-1234"),
        "disabled-user": (d["username"], d["password"]),
    }
    bodies: dict[str, str] = {}
    timings: dict[str, list[float]] = {k: [] for k in attempts}
    import time  # noqa: PLC0415

    for _ in range(20):
        for kind, (name, pw) in attempts.items():
            _clear(SQLX)
            t0 = time.perf_counter()
            r = SQLX.arun(_try(client, name, pw))
            timings[kind].append(time.perf_counter() - t0)
            err = assert_envelope(r, "INVALID_CREDENTIALS", 401)
            # the per-request correlation id legitimately differs; everything else must be byte-identical
            bodies[kind] = json.dumps({k: v for k, v in err.items() if k != "request_id"}, sort_keys=True)
    assert len(set(bodies.values())) == 1, "error bodies must be identical"
    medians = {k: statistics.median(v) for k, v in timings.items()}
    spread = max(medians.values()) - min(medians.values())
    assert spread < 0.050, (
        f"timing medians diverge by {spread * 1000:.1f} ms (QA TC-1.4: within 50 ms): {medians}"
    )
    assert SQLX.val("bp_owner", "SELECT count(*) FROM sessions") == 0
    # 60 failures, 60 audit rows, keyed by digest — no plaintext username anywhere in the trail
    assert (
        SQLX.val(
            "bp_owner", "SELECT count(*) FROM audit_events WHERE event_type = 'auth.login_failed'"
        )
        == 60
    )
    for name in (u["username"], d["username"], ghost):
        assert (
            SQLX.val(
                "bp_owner",
                "SELECT count(*) FROM audit_events WHERE event_type = 'auth.login_failed' AND payload::text LIKE $1",
                f"%{name}%",
            )
            == 0
        )
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE event_type = 'auth.login_failed' AND NOT payload ? 'username_digest'",
        )
        == 0
    )


@pytest.mark.tc("TC-1.7", "TC-S.31")
def test_fifth_failure_locks_the_sixth_attempt_even_correct(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    _clear(SQLX)
    for _ in range(5):
        assert_envelope(
            SQLX.arun(_try(client, u["username"], "bad-password")), "INVALID_CREDENTIALS", 401
        )
    r6 = SQLX.arun(_try(client, u["username"], u["password"]))
    assert_envelope(r6, "LOGIN_THROTTLED", 429)
    assert int(r6.headers["retry-after"]) >= 1

    # an unknown username throttles the same way — the oracle must not reveal existence even under load
    ghost = f"ghost-{uuid.uuid4().hex[:10]}"
    _clear(SQLX)
    for _ in range(5):
        assert_envelope(SQLX.arun(_try(client, ghost, "whatever-1234")), "INVALID_CREDENTIALS", 401)
    rg = SQLX.arun(_try(client, ghost, "whatever-1234"))
    assert_envelope(rg, "LOGIN_THROTTLED", 429)

    assert SQLX.val("bp_owner", "SELECT count(*) FROM sessions") == 0
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE event_type = 'auth.login_throttled'",
        )
        >= 2
    )

    # the lock ends with the clock, not with luck: shift locked_until back and the correct password works
    SQLX.shift(
        "login_throttle", "locked_until", "username_key = $1", 600, u["username"].strip().lower()
    )
    ok = SQLX.arun(_try(client, u["username"], u["password"]))
    assert ok.status_code == 200, ok.text

    # a success reset the counter: five fresh failures still each get 401, not an instant 429
    for _ in range(5):
        rr = SQLX.arun(_try(client, u["username"], "bad-again"))
        assert_envelope(rr, "INVALID_CREDENTIALS", 401)
    r6b = SQLX.arun(_try(client, u["username"], u["password"]))
    assert_envelope(r6b, "LOGIN_THROTTLED", 429)
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT failed_count >= 5 FROM login_throttle WHERE username_key = $1",
            u["username"].lower(),
        )
        is True
    )


@pytest.mark.tc("TC-S.31")
def test_throttle_counters_are_inert_in_the_other_roles_table(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803, ARG001
    """(Untagged privilege fact: only bp_api touches login_throttle — see schema grants.)"""
    stmt = "INSERT INTO login_throttle (username_key, failed_count, locked_until) VALUES ('probe', 1, now() + interval '5 min')"
    assert SQLX.sqlstate("bp_orch", stmt) == "42501"
    assert SQLX.sqlstate("bp_verifier", stmt) == "42501"
    assert SQLX.sqlstate("bp_orch", "SELECT count(*) FROM login_throttle") == "42501"
    assert SQLX.sqlstate("bp_verifier", "SELECT count(*) FROM login_throttle") == "42501"


@pytest.mark.tc("TC-1.4")
def test_a_successful_login_audits_with_the_user_actor(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    r = SQLX.arun(_try(client, u["username"], u["password"]))
    assert r.status_code == 200, r.text
    row = SQLX.one(
        "bp_owner",
        "SELECT actor_user_id FROM audit_events WHERE event_type = 'auth.login_succeeded'",
    )
    assert row is not None and str(row["actor_user_id"]) == str(u["id"])

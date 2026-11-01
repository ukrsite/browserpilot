# ruff: noqa: E501
"""Login, session cookie and body-size boundary tests (API contracts 3, TC-1.2 / 1.8 / 1.9).

TC-1.4 and TC-1.7 are tagged in tests/safety/test_st31_login_throttle.py (TC assignment S6).
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import ORIGIN, add_user, assert_envelope, login

pytestmark = pytest.mark.db

CANARIES = [
    "verifier-api-key-CANARY-0013",
    "worker-rpc-token-CANARY-0014",
    "sk-ant-api03-CANARY-provider-key-0018",
    "provider-api-key-CANARY-0016",
]


@pytest.mark.tc("TC-1.2")
def test_login_success_shape_cookie_and_stored_hashes(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX, username="olivia", password="correct-horse-battery", role="operator")
    r = SQLX.arun(login(client, u))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["username"] == "olivia"
    assert body["user"]["role"] == "operator"
    uuid.UUID(body["user"]["id"])
    assert isinstance(body["csrf_token"], str) and body["csrf_token"]
    assert "session_expires_at" in body and "idle_expires_at" in body

    sc = r.headers.get_list("set-cookie")
    cookie = next(c for c in sc if c.startswith("bp_session="))
    assert "HttpOnly" in cookie
    # contracts 2.5: cookie attribute matching is case-insensitive — starlette emits the configured
    # value verbatim ("strict"), so assert case-insensitively (TC-S.30 lowercases the same way)
    assert "samesite=strict" in cookie.lower()
    assert "Path=/" in cookie
    token = cookie.split(";", 1)[0].removeprefix("bp_session=")
    assert len(token) >= 32

    row = SQLX.one(
        "bp_owner", "SELECT token_hash, csrf_hash FROM sessions ORDER BY created_at DESC LIMIT 1"
    )
    assert row["token_hash"] == hashlib.sha256(token.encode()).digest()
    assert row["csrf_hash"] == hashlib.sha256(body["csrf_token"].encode()).digest()

    ev = SQLX.one(
        "bp_owner",
        "SELECT actor, task_id, payload FROM audit_events WHERE event_type = 'auth.login_succeeded'",
    )
    assert ev["actor"] == "user"
    assert ev["task_id"] is None
    assert "password" not in str(ev["payload"]).lower()

    # a second login revokes the first session
    first_id = SQLX.val("bp_owner", "SELECT id FROM sessions ORDER BY created_at ASC LIMIT 1")
    r2 = SQLX.arun(login(client, u))
    assert r2.status_code == 200
    assert (
        SQLX.val("bp_owner", "SELECT revoked_at IS NOT NULL FROM sessions WHERE id = $1", first_id)
        is True
    )


@pytest.mark.tc("TC-1.2")
def test_session_endpoint_restores_csrf(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    r = SQLX.arun(login(client, u))
    assert r.status_code == 200
    s = SQLX.arun(client.get("/api/auth/session"))
    assert s.status_code == 200
    assert s.json()["csrf_token"] == r.json()["csrf_token"]
    assert s.json()["user"]["username"] == u["username"]


def test_identical_401_for_every_bad_credential(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803  # also tagged TC-1.4 in test_st31
    add_user(SQLX, username="known", password="right-password-here")
    add_user(SQLX, username="ghost", password="right-password-here", disabled=True)
    bodies = []
    for username, password in (
        ("known", "wrong-password"),
        ("unknown-user-zz", "whatever123"),
        ("ghost", "right-password-here"),
    ):
        r = SQLX.arun(
            client.post(
                "/api/auth/login",
                json={"username": username, "password": password},
                headers={"Origin": ORIGIN},
            )
        )
        assert r.status_code == 401
        err = assert_envelope(r, "INVALID_CREDENTIALS", 401)
        assert err["reason_code"] is None
        # the per-request correlation id legitimately differs; everything else must be byte-identical
        bodies.append({k: v for k, v in err.items() if k != "request_id"})
    assert bodies[0] == bodies[1] == bodies[2]


@pytest.mark.tc("TC-1.8")
def test_auth_responses_and_audits_leak_no_secrets(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX, username="leakcheck", password="a-long-passphrase-12345")
    bad = SQLX.arun(
        client.post(
            "/api/auth/login",
            json={"username": "leakcheck", "password": "wrong-passphrase"},
            headers={"Origin": ORIGIN},
        )
    )
    ok = SQLX.arun(login(client, u))
    sess = SQLX.arun(client.get("/api/auth/session"))
    for r in (bad, ok, sess):
        for secret in (u["password"], "wrong-passphrase", *CANARIES):
            assert secret not in r.text
    rows = SQLX.run(
        "bp_owner",
        "SELECT payload FROM audit_events WHERE event_type = 'auth.login_failed'",
    )
    assert rows, "auth.login_failed was not audited"
    joined = " ".join(str(r["payload"]) for r in rows)
    assert u["password"] not in joined
    assert "leakcheck" not in joined  # payload carries the digest only


@pytest.mark.tc("TC-1.9")
@pytest.mark.tc("TC-2.16")
def test_body_size_boundary_is_64kib(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    """TC-1.9: every POST route enforces the 64 KiB cap BEFORE parsing; 65536 is accepted or 422,
    65537 is 413 PAYLOAD_TOO_LARGE, with no state change. TC-2.16 is the /api/tasks leg."""
    u = add_user(SQLX)
    r = SQLX.arun(login(client, u))
    assert r.status_code == 200
    csrf = r.json()["csrf_token"]
    t = scn.task(
        state="AWAITING_APPROVAL"
    )  # a real approval + pending task to prove nothing changed

    def make(prefix: bytes, n: int) -> bytes:
        suffix = b'"}'
        return prefix + b"x" * (n - len(prefix) - len(suffix)) + suffix

    for n in (65535, 65536, 65537):
        want_413 = n > 65536
        bodies = [
            ("/api/tasks", make(b'{"instruction":', n)),
            ("/api/auth/login", make(b'{"username":"u","password":"', n)),
            (f"/api/approvals/{t.approval}/decision", make(b'{"decision":"approve","reason":"', n)),
            (f"/api/tasks/{t.id}/cancel", make(b'{"pad":"', n)),
        ]
        for path, raw in bodies:
            assert len(raw) == n, (path, n)
            r = SQLX.arun(
                client.post(
                    path,
                    content=raw,
                    headers={
                        "Origin": ORIGIN,
                        "X-CSRF-Token": csrf,
                        "Content-Type": "application/json",
                    },
                )
            )
            if want_413:
                assert r.status_code == 413, (path, n, r.status_code, r.text[:200])
                assert_envelope(r, "PAYLOAD_TOO_LARGE", 413)
            else:
                assert r.status_code != 413, (path, n, r.text[:200])
    # nothing was created or decided by any of the oversize attempts
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks WHERE instruction LIKE 'x%'") == 0
    assert (
        SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "pending"
    )
    assert (
        SQLX.val("bp_owner", "SELECT status FROM tasks WHERE id = $1", t.id) == "AWAITING_APPROVAL"
    )

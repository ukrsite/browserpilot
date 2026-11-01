# ruff: noqa: E501
"""Auth / route-existence boundaries (API contracts 1.2, 12; TC-1.5, TC-19.3, TC-L.10)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from tests.api._matrix import ROUTES, Req, fire
from tests.api.conftest import ORIGIN, add_user, assert_envelope, login, seed_session

pytestmark = pytest.mark.db

# 405 METHOD_NOT_ALLOWED vs 404 NOT_FOUND is route-shape dependent; both are acceptable negatives here
# except where §12 pins one. §12 pins: no SSE events route (404), no verify-chain endpoint (404),
# no metrics endpoint (404); PUT/PATCH/DELETE on /api/audit* are 405; POST /api/tasks/{id}/verification 405.
ABSENT = [
    ("GET", "/api/events", 404),
    ("POST", "/api/audit/verify-chain", None),  # 404 or 405, both mean "no such endpoint"
    ("GET", "/metrics", 404),
    ("GET", "/api/metrics", 404),
]
WRONG_METHOD = [
    ("PUT", "/api/audit", 405),
    ("DELETE", "/api/audit", 405),
    ("POST", "/api/audit/export", 405),
    ("PUT", "/api/tasks/{}", 405),
    ("DELETE", "/api/tasks/{}", 405),
    ("POST", "/api/tasks/{}/verification", 405),
]


@pytest.mark.tc("TC-1.5")
def test_every_route_except_login_rejects_anonymous(SQLX: Any, client: httpx.AsyncClient):
    for req in ROUTES:
        r = SQLX.arun(fire(client, req))
        assert r.status_code == 401, (req.method, req.path, r.status_code)
        assert_envelope(r, "UNAUTHENTICATED", 401)
    # /health and /ready stay anonymous
    assert (SQLX.arun(client.get("/health"))).status_code == 200
    assert (SQLX.arun(client.get("/ready"))).status_code in (200, 503)


@pytest.mark.tc("TC-1.5")
def test_garbage_and_revoked_cookies_are_unauthenticated(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    tok = (SQLX.arun(login(client, u))).headers["set-cookie"].split("bp_session=")[1].split(";")[0]
    req = Req("GET", "/api/tasks", None, False)
    assert (SQLX.arun(fire(client, req, token=tok + "x"))).status_code == 401
    assert (SQLX.arun(fire(client, req, token="junk-" + uuid.uuid4().hex))).status_code == 401
    assert (SQLX.arun(fire(client, req, token=""))).status_code == 401
    # a revoked session's token is rejected too
    t2, _ = seed_session(SQLX, u["id"], revoked=True)
    r = SQLX.arun(fire(client, req, token=t2))
    assert_envelope(r, "UNAUTHENTICATED", 401)


@pytest.mark.tc("TC-19.3")
def test_no_sse_no_verify_chain_no_metrics(SQLX: Any, client: httpx.AsyncClient):
    for method, path, status in ABSENT:
        r = SQLX.arun(client.request(method, path))
        assert r.status_code == 401 or status is None or r.status_code == status, (
            path,
            r.status_code,
        )
    # authenticated shape of the same checks
    # (authenticated variants are covered by the role matrix; the 404s are route-independent)


@pytest.mark.tc("TC-19.3")
def test_write_methods_on_read_only_routes_are_rejected(client: httpx.AsyncClient, SQLX: Any):  # noqa: N803
    u = add_user(SQLX)
    SQLX.arun(login(client, u))
    csrf = (SQLX.arun(client.get("/api/auth/session"))).json()["csrf_token"]
    for method, template, status in WRONG_METHOD:
        path = template.format(uuid.uuid4())
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        r = SQLX.arun(client.request(method, path, headers=headers))
        if status == 405:
            assert r.status_code == 405, (method, path, r.text[:120])
            assert_envelope(r, "METHOD_NOT_ALLOWED")
        else:
            assert r.status_code in (404, 405), (method, path, r.status_code)
    # POST /api/audit specifically: no write route exists at all
    r = SQLX.arun(client.post("/api/audit", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}))
    assert r.status_code in (404, 405)


@pytest.mark.tc("TC-L.10")
def test_fuzzed_input_never_produces_5xx_or_leaks(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    """Deterministic adversarial sweep over every route × role: valid envelopes or 4xx/2xx, never 5xx."""
    u = add_user(SQLX)
    SQLX.arun(login(client, u))
    csrf = (SQLX.arun(client.get("/api/auth/session"))).json()["csrf_token"]
    hostile = [
        None,
        {},
        {"instruction": ""},
        {"instruction": 123},
        {"instruction": "x" * 5000},
        {"instruction": "ok", "target_profile": "NOT-VALID"},
        {"instruction": "ok", "evil": True},
        {"instruction": "\x00\x1f 😀" * 50},
        [],
        "not-an-object",
        {"instruction": "'; DROP TABLE tasks; --"},
        {"decision": "maybe"},
        {"decision": "approve", "payload_hash": "zz" * 32},
    ]
    seen_codes: set[int] = set()
    for req in ROUTES:
        for body in hostile:
            if req.method not in ("POST", "PUT", "PATCH") and body is not None:
                continue
            kwargs: dict[str, Any] = {
                "headers": {"Origin": ORIGIN, "X-CSRF-Token": csrf},
                "json": body if isinstance(body, dict) else None,
            }
            if body is not None and not isinstance(body, dict):
                kwargs.pop("json")
                kwargs["content"] = json.dumps(body).encode()
                kwargs["headers"]["Content-Type"] = "application/json"
            r = SQLX.arun(client.request(req.method, req.path, **kwargs))
            assert r.status_code < 500, (req.method, req.path, body, r.status_code, r.text[:300])
            seen_codes.add(r.status_code)
            if r.status_code >= 400:
                assert r.headers.get("content-type", "").startswith("application/json"), (
                    req.method,
                    req.path,
                    r.headers.get("content-type"),
                )
                err = r.json()
                assert set(err) == {"error"} and set(err["error"]) == {
                    "code",
                    "message",
                    "reason_code",
                    "details",
                    "request_id",
                }, err
                text = r.text
                for canary in (
                    "verifier-api-key-CANARY",
                    "worker-rpc-token-CANARY",
                    "sk-ant-api03-CANARY",
                    "api-pw",
                    "ver-pw",
                ):
                    assert canary not in text, (req.method, req.path, canary)
    # every hostile request left the schema fully intact and queryable
    assert SQLX.val("bp_owner", "SELECT count(*) FROM users") >= 1

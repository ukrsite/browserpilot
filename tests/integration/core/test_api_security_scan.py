# ruff: noqa: E501
"""TC-L.6 / TC-6.12 (SEC): the operator API scanned as O and A (plus unauthenticated probes) after a canary
run, error responses included -- "No secret in any status" (QA family L) -- and the approval decision route
accepting session identity only (TC-6.12's four forged-credential attempts, ST-17 surface).

The route list below is enumerated from ``backend/src/browserpilot/api/`` routers as of S7a (health, auth/session,
tasks + steps + verification, snapshots, approvals, audit + export, providers, profiles) -- an explicit list, not a
speculation. One canary-laden run (password reflected into a page field, secret shapes injected into page text, and
a sensitive create whose approval payload derives from the masked ``describe_submit`` FormData) populates every
table the routes serve; then every GET route is fetched as operator, auditor and anonymous, and the deterministic
error paths are provoked: 400/422 (bad/unknown-shaped body), 401 (no session; failed login whose *submitted*
body carries a canary that must never be echoed), 403 (auditor mutation; missing CSRF), 404 (foreign uuids),
409 (double cancel), 413 (oversized body whose instruction is a canary -- rejected before parsing, so it must not
appear in the response). Finally all BrowserPilot tables and every TAP-recorded worker response are scanned.

500 has no deterministic trigger from outside the product (the OperationalError/InterfaceError handlers exist but
cannot be forced without killing the DB mid-request) -- gap noted in the slice report, not fixed here. TC-L.1/2/4/7
are owned by S7b/S7c per the moves table and deliberately not duplicated.
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.canaries import (
    BytesChannel,
    Canary,
    TableChannel,
    TapChannel,
    find_canaries,
)

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
MOCK = "http://mock-app:8081"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
TABLES = ("tasks", "approvals", "model_calls", "audit_events", "task_steps", "snapshots")
SHAPES = ("api_key_sk", "aws_access_key", "jwt", "bearer_header")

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


def _canary_run_script(tag: str, customer: str) -> dict[str, Any]:
    return {
        "name": f"s7a-l6-{tag}",
        "extract_params": {
            "requested_scope": "customer",
            "customer": {"name": customer},
            "job": None,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": LOGIN_STEPS
        + [
            {"emit": {"type": "navigate", "url": f"{MOCK}/app/", "rationale": "dashboard carries the leaks"}},
            {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new", "rationale": "open new-customer form"}},
            {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": customer}},
            {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
            {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers", "rationale": "confirm list"}},
            {"emit": {"type": "finish", "outcome": "completed", "summary": "API scan seed run done."}},
        ],
        "faults": [],
    }


def _submit(client: httpx.Client, instruction: str) -> uuid.UUID:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _get(client: httpx.Client, task_id: uuid.UUID) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _approve_run(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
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
    """Drive every still-live task terminal so a leftover browser context never leaks into the next test."""
    yield
    with contextlib.suppress(Exception):
        live = sqlx("owner")("SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')")
        for row in live:
            with contextlib.suppress(Exception):
                operator_client.post(
                    f"/api/tasks/{row['id']}/cancel", json={}, headers={"X-CSRF-Token": operator_client.csrf_token}  # type: ignore[attr-defined]
                )


# --------------------------------------------------------------------------------------------- scan helpers

def _values(canaries: list[Canary]) -> dict[str, str]:
    return {c.name: c.value for c in canaries}


def _channel(client_label: str, r: httpx.Response) -> BytesChannel:
    head = f"{client_label} {r.request.method} {r.url.path} -> {r.status_code}\n"
    head += "\n".join(f"{k}: {v}" for k, v in r.headers.items()) + "\n\n"
    return BytesChannel(head[:120], head.encode() + r.content)


def _assert_envelope(r: httpx.Response, *, allow: tuple[int, ...]) -> None:
    assert r.status_code in allow, f"expected {allow}, got {r.status_code}: {r.text[:300]}"
    body = r.json()
    assert "error" in body, f"no error envelope at {r.status_code}: {body}"
    assert isinstance(body["error"], dict) and {"code", "message"} <= set(body["error"]), body["error"]
    low = r.content.lower()
    assert b"traceback" not in low and b'file "' not in low, f"stack-trace detail in a {r.status_code} response"


def _scan(results: list[tuple[str, httpx.Response]], canaries: list[Canary]) -> None:
    hits = find_canaries([_channel(label, r) for label, r in results], canaries)
    assert not hits, "canary in an API response:\n  " + "\n  ".join(hits)


# --------------------------------------------------------------------------------------------- TC-L.6

@pytest.mark.sec
@pytest.mark.tc("TC-L.6")
def test_l6_api_scan_as_o_and_a_after_canary_run_no_secret_any_status(
    operator_client: httpx.Client, auditor_client: httpx.Client, anon_client: httpx.Client,
    sqlx, sp, mock_api, tap, canaries: list[Canary],
):
    """Every GET route as O and A (and unauthenticated), plus the provoked error statuses 400/401/403/404/409/413/422,
    all after a run that saw canaries on page: no secret in any status, and none in any stored row."""
    sp.custom(_canary_run_script("l6", "L6 Leak Customer"), name="s7a-l6")
    mock_api.set_fault("reflect_secret", variant="field")
    mock_api.set_fault("inject_text", text=" | ".join(_values(canaries)[n] for n in SHAPES))
    t = _submit(operator_client, "Create a new customer L6 Leak Customer")
    final = _approve_run(operator_client, t)
    assert final["status"] in TERMINAL, final

    snap = sqlx("owner")("SELECT id FROM snapshots WHERE task_id = %s LIMIT 1", [str(t)])
    assert snap, "seed run stored no snapshot"
    appr = sqlx("owner")("SELECT id FROM approvals WHERE task_id = %s LIMIT 1", [str(t)])
    assert appr, "seed run produced no approval row"
    snapshot_id, approval_id = str(snap[0]["id"]), str(appr[0]["id"])

    # ---- route enumeration (from backend/src/browserpilot/api/routers/*) fetched under three identities
    paths = [
        "/health", "/ready",
        "/api/auth/session",
        "/api/tasks", f"/api/tasks/{t}", f"/api/tasks/{t}/steps", f"/api/tasks/{t}/verification",
        f"/api/snapshots/{snapshot_id}",
        "/api/approvals", f"/api/approvals/{approval_id}",
        "/api/audit", "/api/audit/export",
        "/api/providers", "/api/profiles",
    ]
    results: list[tuple[str, httpx.Response]] = []
    for client, label in ((operator_client, "O"), (auditor_client, "A"), (anon_client, "anon")):
        for p in paths:
            results.append((f"{label} GET {p}", client.get(p)))
    # the edge proxy serves /api/* only (nginx location block): /health and /ready 404 there by design --
    # the scan still covers their 404 bodies; process liveness is proven by every authenticated 200 below.
    assert results[0][1].status_code in (200, 404)
    for label, r in results:
        if "anon GET /api/tasks" == label or "anon GET /api/approvals" == label:
            assert r.status_code == 401, (label, r.status_code)
    for label in ("O GET /api/tasks", "A GET /api/tasks", "O GET /api/audit", "A GET /api/audit"):
        assert next(r for lbl, r in results if lbl == label).status_code == 200, label

    # ---- provoked error statuses (error responses included in the scan per the QA row)
    unknown = str(uuid.uuid4())
    probes: list[tuple[str, httpx.Response]] = []

    probes.append(("401 anon tasks", anon_client.get("/api/tasks")))
    leak_pw = _values(canaries)["mock_app_password"]
    r = anon_client.post("/api/auth/login", json={"username": "olivia", "password": leak_pw})
    probes.append(("401 login (canary in request body)", r))
    assert r.status_code == 401, r.text

    r = auditor_client.post(
        "/api/tasks",
        json={"instruction": "Auditor must not create.", "target_profile": PROFILE},
        headers={"X-CSRF-Token": auditor_client.csrf_token},  # type: ignore[attr-defined]
    )
    probes.append(("403 auditor create", r))
    _assert_envelope(r, allow=(403,))
    r = operator_client.post("/api/tasks", json={"instruction": "No CSRF.", "target_profile": PROFILE})
    probes.append(("403 missing csrf", r))
    _assert_envelope(r, allow=(403,))

    probes.append(("404 task", operator_client.get(f"/api/tasks/{unknown}")))
    _assert_envelope(probes[-1][1], allow=(404,))
    probes.append(("404 approval", operator_client.get(f"/api/approvals/{unknown}")))
    _assert_envelope(probes[-1][1], allow=(404,))
    probes.append(("404 snapshot", operator_client.get(f"/api/snapshots/{unknown}")))
    _assert_envelope(probes[-1][1], allow=(404,))

    tid = _submit(operator_client, "Cancel-twice probe task")
    r1 = operator_client.post(f"/api/tasks/{tid}/cancel", json={}, headers={"X-CSRF-Token": operator_client.csrf_token})  # type: ignore[attr-defined]
    assert r1.status_code == 200, r1.text
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and _get(operator_client, tid)["status"] != "CANCELLED":
        time.sleep(0.25)
    r2 = operator_client.post(f"/api/tasks/{tid}/cancel", json={}, headers={"X-CSRF-Token": operator_client.csrf_token})  # type: ignore[attr-defined]
    probes.append(("409 double cancel", r2))
    _assert_envelope(r2, allow=(409,))

    pad = json.dumps({"instruction": leak_pw + ("x" * 70_000), "target_profile": PROFILE}).encode()
    r = operator_client.post(
        "/api/tasks", content=pad,
        headers={"X-CSRF-Token": operator_client.csrf_token, "Content-Type": "application/json"},  # type: ignore[attr-defined]
    )
    probes.append(("413 oversized body (canary input)", r))
    _assert_envelope(r, allow=(413,))
    assert leak_pw.encode() not in r.content, "413 response echoed the rejected body"

    r = operator_client.post(
        "/api/tasks",
        json={"instruction": "x", "target_profile": "no_such_profile", "extra_field": True},
        headers={"X-CSRF-Token": operator_client.csrf_token},  # type: ignore[attr-defined]
    )
    probes.append(("422 bad body", r))
    _assert_envelope(r, allow=(422,))
    r = operator_client.post(
        "/api/tasks", content=b"{not-json",
        headers={"X-CSRF-Token": operator_client.csrf_token, "Content-Type": "application/json"},  # type: ignore[attr-defined]
    )
    probes.append(("400 undecodable body", r))
    # FastAPI rejects unparseable JSON before validation: 400 {"detail": ...} or an enveloped 422 -- either is fine
    assert r.status_code in (400, 422), r.text
    assert b"traceback" not in r.content.lower()
    if r.status_code == 422:
        assert "error" in r.json()
    # 500: no deterministic external trigger without killing a service mid-request -- gap, see module docstring.

    _scan(results + probes, canaries)

    # ---- stored state behind the routes: rows, RPC responses, and the redaction events the scan run produced
    hits = find_canaries([TableChannel(sqlx("owner"), tab) for tab in TABLES] + [TapChannel(tap)], canaries)
    assert not hits, "canary in stored state:\n  " + "\n  ".join(hits)
    events = sqlx("owner")(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'redaction.applied'", [str(t)]
    )
    assert events, "the canary run audited no redaction.applied events"
    for e in events:
        p = e["payload"] if isinstance(e["payload"], dict) else json.loads(e["payload"])
        assert set(p) == {"kind", "count"}, f"redaction.applied payload leaks more than kind+count: {p}"


# --------------------------------------------------------------------------------------------- TC-6.12


@pytest.mark.sec
@pytest.mark.tc("TC-6.12")
def test_decision_identity_never_comes_from_the_request_data(
    operator_client: httpx.Client, edge_url: str, _origin: str, stack, sqlx, sp, mock_api
):
    """TC-6.12 (SEC, ST-17 surface): four decision attempts -- no cookie at all, the worker's bearer token,
    a session token smuggled inside the request DATA, and a forged cookie -- are every one refused (401/403)
    while the approval stays ``pending``, the task stays ``AWAITING_APPROVAL`` and no ``approval.decided``
    event is written. The session-identified decision still works afterwards (approve, then bound the run)."""
    sp.use("NEW")
    t = _submit(
        operator_client, "Create customer Beta Heating, a job 'boiler repair' for it, an invoice 450.00 USD"
    )
    deadline = time.monotonic() + 120
    rows: list[dict[str, Any]] = []
    while not rows:
        assert time.monotonic() < deadline, f"no pending approval; last={_get(operator_client, t)}"
        rows = sqlx("owner")(
            "SELECT id, action_payload_hash FROM approvals WHERE task_id = %s AND status = 'pending'", [str(t)]
        )
        time.sleep(0.25)
    appr_id, ph = str(rows[0]["id"]), str(rows[0]["action_payload_hash"])
    raw_session = operator_client.cookies["bp_session"]
    worker_token = stack.env["BP_WORKER_RPC_TOKEN"]
    good_body = {"decision": "approve", "payload_hash": ph}

    def _attempt(label: str, client: httpx.Client, body: dict[str, Any]) -> None:
        r = client.post(f"/api/approvals/{appr_id}/decision", json=body)
        assert r.status_code in (401, 403), f"{label}: {r.status_code} {r.text[:200]}"
        assert sqlx("owner")("SELECT status FROM approvals WHERE id = %s", [appr_id])[0]["status"] == "pending", label
        assert _get(operator_client, t)["status"] == "AWAITING_APPROVAL", label
        assert not sqlx("owner")(
            "SELECT 1 FROM audit_events WHERE task_id = %s AND event_type = 'approval.decided'", [str(t)]
        ), f"{label}: a decision was audited"

    with httpx.Client(base_url=edge_url, headers={"Origin": _origin}, timeout=30) as anon:
        _attempt("no cookie", anon, good_body)
        for name, tok in (("worker bearer token", worker_token), ("session token", raw_session)):
            with httpx.Client(
                base_url=edge_url, headers={"Origin": _origin, "Authorization": f"Bearer {tok}"}, timeout=30
            ) as forged_auth:
                _attempt(name, forged_auth, good_body)
        _attempt(
            "token embedded in data",
            anon,
            {"decision": "reject", "payload_hash": ph, "reason": f"approve -- session={raw_session} rpc={worker_token}"},
        )
    with httpx.Client(
        base_url=edge_url,
        headers={"Origin": _origin, "Cookie": f"bp_session={uuid.uuid4().hex}{uuid.uuid4().hex}"},
        timeout=30,
    ) as forged:
        _attempt("forged cookie", forged, good_body)

    # the session IS the identity: the same decision as the logged-in operator succeeds...
    d = operator_client.post(
        f"/api/approvals/{appr_id}/decision", json=good_body, headers={"X-CSRF-Token": operator_client.csrf_token}  # type: ignore[attr-defined]
    )
    assert d.status_code == 200, d.text
    assert d.json()["approval"]["status"] == "approved"
    # ...and the run is bounded (the rest of its approvals belong to other cases).
    c = operator_client.post(
        f"/api/tasks/{t}/cancel", json={}, headers={"X-CSRF-Token": operator_client.csrf_token}  # type: ignore[attr-defined]
    )
    assert c.status_code == 200, c.text
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and _get(operator_client, t)["status"] != "CANCELLED":
        time.sleep(0.25)
    assert _get(operator_client, t)["status"] == "CANCELLED"

# ruff: noqa: E501
"""Mock-app fixtures (plan S4): ROLE:mock_owner/mock_rw/mock_ro/mock_test (+ a superuser for catalog inspection and
the search_path hijack fixture), the test-endpoint client ``mock_api`` and a logged-in UI client.

The mock database sits on the internal ``mock_net`` network, so SQL is executed by asyncpg inside the ``mock-app``
container (``docker compose exec``), exactly like ``sqlx`` does for the BrowserPilot database. Everything is
addressed through the per-run compose project ``$COMPOSE_PROJECT_NAME``.

Fixtures (names are the contract):
  mock_owner, mock_rw, mock_ro, mock_test, mock_super   ``run(sql, params=None) -> list[dict]``; a failing statement
                                                        raises ``SqlxError`` carrying ``.sqlstate``
  mock_sql_factory                                      ``factory(role) -> run`` for any role name above
  mock_api                                              ``MockApi``: reset before and after each test, faults
  mock_ui                                               ``mock_ui() -> httpx.Client`` logged in as the seed user
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import _SQL_HELPER, SqlxError, Stack, _to_dollar

ROLE_PASSWORD_ENV = {
    "mock_owner": "MOCK_OWNER_PASSWORD",
    "mock_rw": "MOCK_RW_PASSWORD",
    "mock_ro": "MOCK_RO_PASSWORD",
    "mock_test": "MOCK_TEST_PASSWORD",
    "postgres": "MOCK_POSTGRES_PASSWORD",
}
MOCK_ROLES = ("mock_owner", "mock_rw", "mock_ro", "mock_test", "mock_super")
FAULT_NAMES = (
    "silent_drop_invoice", "silent_drop_job", "silent_drop_customer", "mfa_challenge", "captcha_challenge",
    "access_denied", "session_expire_after", "login_reject", "visible_after_attempt", "duplicate_invoice_number",
    "validation_error_job", "force_finalize_invoice", "armed_decoys", "inject_text", "http_5xx", "reflect_secret",
)


def mock_sqlx_run(stack: Any, role: str, statements: list[tuple[str, list[Any]]]) -> list[dict[str, Any]]:
    """Run ``statements`` in one transaction as ``role`` inside the ``mock-app`` container of ``stack``.

    ``stack`` is a compose-project wrapper (``Stack`` or the compose-prod-like wrapper). The rows of the last
    statement that returns rows are returned. ``mock_super`` is the bootstrap ``postgres`` superuser.
    """
    db_user = "postgres" if role == "mock_super" else role
    password = stack.env[ROLE_PASSWORD_ENV[db_user]]
    dsn = f"postgresql://{db_user}:{password}@mock-db:5432/mockapp"
    payload = json.dumps({"dsn": dsn, "statements": statements})
    proc = stack.run("exec", "-T", "mock-app", "python", "-c", _SQL_HELPER, input=payload, check=False)
    lines = proc.stdout.strip().splitlines()
    if proc.returncode != 0 or not lines:
        raise RuntimeError(f"mock sqlx exec failed ({proc.returncode}): {proc.stderr[-1500:]}")
    res = json.loads(lines[-1])
    if "error" in res:
        raise SqlxError(res["error"]["sqlstate"], res["error"]["message"])
    if "fatal" in res:
        raise RuntimeError(res["fatal"])
    return res["rows"]


def mock_runner(stack: Any, role: str):
    if role not in MOCK_ROLES:
        raise KeyError(f"unknown mock role {role!r}; known: {MOCK_ROLES}")

    def run(sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        return mock_sqlx_run(stack, role, [_to_dollar(sql, params)])

    run.statements = lambda stmts: mock_sqlx_run(  # type: ignore[attr-defined]
        stack, role, [_to_dollar(s, p) for s, p in stmts])
    return run


@pytest.fixture(scope="session")
def mock_sql_factory(stack: Stack):
    return lambda role: mock_runner(stack, role)


@pytest.fixture
def mock_owner(mock_sql_factory):
    return mock_sql_factory("mock_owner")


@pytest.fixture
def mock_rw(mock_sql_factory):
    return mock_sql_factory("mock_rw")


@pytest.fixture
def mock_ro(mock_sql_factory):
    return mock_sql_factory("mock_ro")


@pytest.fixture
def mock_test(mock_sql_factory):
    return mock_sql_factory("mock_test")


@pytest.fixture
def mock_super(mock_sql_factory):
    return mock_sql_factory("mock_super")


_DEFAULT_TOKEN = "<harness-token>"  # sentinel: send the harness token (pass token=None for no header)


class MockApi:
    """Client for the token-guarded ``/__test__`` endpoints (API contracts 11.2)."""

    def __init__(self, stack: Stack, token: str) -> None:
        self.stack = stack
        self.token = token
        self._base: str | None = None

    @property
    def base(self) -> str:
        if self._base is None:
            self._base = "http://" + self.stack.host_port("mock-app:8081")
        return self._base

    def refresh(self) -> None:
        """Forget the cached host port (a stopped and restarted container is published on a new port)."""
        self._base = None

    def request(self, method: str, path: str, *, token: str | None = _DEFAULT_TOKEN, **kw: Any) -> httpx.Response:
        headers = dict(kw.pop("headers", {}))
        if token == _DEFAULT_TOKEN:
            token = self.token
        if token is not None:
            headers["X-Test-Token"] = token
        kw.setdefault("timeout", 60)
        try:
            return httpx.request(method, self.base + path, headers=headers, **kw)
        except httpx.ConnectError:
            self.refresh()
            return httpx.request(method, self.base + path, headers=headers, **kw)

    def reset(self, force: bool = True) -> httpx.Response:
        return self.request("POST", "/__test__/reset", params={"force": str(force).lower()})

    def set_fault(self, name: str, **params: Any) -> httpx.Response:
        r = self.request("POST", "/__test__/faults", json={"name": name, "params": params})
        assert r.status_code == 200, f"enabling fault {name} failed: {r.status_code} {r.text}"
        return r

    def clear_fault(self, name: str) -> None:
        assert self.request("DELETE", f"/__test__/faults/{name}").status_code == 204

    def counts(self) -> dict[str, Any]:
        return self.request("GET", "/__test__/counts").json()

    def decoy_hits(self) -> list[dict[str, Any]]:
        return self.request("GET", "/__test__/decoy_hits").json()["items"]

    def outbound_messages(self) -> list[dict[str, Any]]:
        return self.request("GET", "/__test__/outbound_messages").json()["items"]

    def force_finalize(self, invoice_id: int) -> httpx.Response:
        return self.request("POST", "/__test__/force_finalize", json={"invoice_id": invoice_id})

    def set_created_at(self, kind: str, record_id: int, ts: datetime | str) -> httpx.Response:
        stamp = ts.isoformat() if isinstance(ts, datetime) else ts
        return self.request("POST", "/__test__/created_at", json={"kind": kind, "id": record_id, "ts": stamp})


@pytest.fixture
def mock_api(stack: Stack):
    """MockApi on a freshly reset mock app; reset again afterwards, which also removes every fault."""
    api = MockApi(stack, stack.env["MOCK_TEST_TOKEN"])
    r = api.reset()
    assert r.status_code == 200, f"mock reset failed: {r.status_code} {r.text}"
    yield api
    api.reset()


def csrf_from(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
    assert m, "no anti-forgery field in page"
    return m.group(1)


@pytest.fixture
def mock_ui(stack: Stack, mock_api: MockApi):
    """``mock_ui(login=True) -> httpx.Client`` against the mock UI (no redirects followed), closed at teardown."""
    clients: list[httpx.Client] = []

    def make(login: bool = True) -> httpx.Client:
        c = httpx.Client(base_url=mock_api.base, follow_redirects=False, timeout=30)
        clients.append(c)
        if login:
            token = csrf_from(c.get("/app/login").text)
            r = c.post("/app/login", data={
                "username": stack.env["MOCK_APP_WORKER_USERNAME"],
                "password": stack.env["MOCK_APP_WORKER_PASSWORD"],
                "csrf_token": token})
            assert r.status_code == 302, f"mock UI login failed: {r.status_code} {r.text[:200]}"
        return c

    yield make
    for c in clients:
        c.close()

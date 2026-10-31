"""S1 smoke for the mock app: real Postgres 16 (throwaway docker container), migrations as mock_owner,
uvicorn UI + verify services, exercised over HTTP. Not TC-tagged (S1 owns no TCs)."""

from __future__ import annotations

import asyncio
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import asyncpg
import httpx
import pytest

pytestmark = pytest.mark.int

ROOT = Path(__file__).resolve().parents[2]
MOCK_APP = ROOT / "mock_app"
PW = {"owner": "owner-pw", "rw": "rw-pw", "ro": "ro-pw", "test": "test-pw"}
SEED_USER, SEED_PASSWORD = "worker", "worker-secret-pw"
TEST_TOKEN = "test-token-xyz"
VERIFY_KEY = "verify-key-abc"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _fetch(dsn: str, sql: str) -> list[tuple]:
    """Run one query over asyncpg (fresh connection) and return rows as tuples."""

    async def run() -> list[tuple]:
        conn = await asyncpg.connect(dsn, timeout=2)
        try:
            return [tuple(r) for r in await conn.fetch(sql)]
        finally:
            await conn.close()

    return asyncio.run(run())


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


class Stack:
    """One postgres container migrated in a given mode, plus UI/verify uvicorn processes."""

    def __init__(self, mode: str):
        self.mode = mode
        self.procs: list[subprocess.Popen] = []
        self.name = f"bp-mockapp-smoke-{mode}-{uuid.uuid4().hex[:8]}"
        _docker(
            "run", "-d", "--rm", "--name", self.name, "-p", "127.0.0.1::5432",
            "-e", "POSTGRES_PASSWORD=pgsuper", "-e", "POSTGRES_DB=mockapp",
            "-e", f"MOCK_OWNER_PASSWORD={PW['owner']}", "-e", f"MOCK_RW_PASSWORD={PW['rw']}",
            "-e", f"MOCK_RO_PASSWORD={PW['ro']}",
            "-v", f"{ROOT / 'infra/mock-db/init'}:/docker-entrypoint-initdb.d:ro",
            "postgres:16-alpine",
        )
        port_line = _docker("port", self.name, "5432/tcp").splitlines()[0]
        self.pg_port = int(port_line.rsplit(":", 1)[1])
        self._wait_pg()
        self.env = {
            **os.environ,
            "PYTHONPATH": str(MOCK_APP / "src"),
            "MOCK_APP_MODE": mode,
            "MOCK_APP_SEED_USERNAME": SEED_USER,
            "MOCK_APP_SEED_PASSWORD": SEED_PASSWORD,
            "MOCK_TEST_PASSWORD": PW["test"],
            "MOCK_OWNER_DATABASE_URL": self.url("mock_owner", "owner"),
            "MOCK_RW_DATABASE_URL": self.url("mock_rw", "rw"),
            "MOCK_RO_DATABASE_URL": self.url("mock_ro", "ro"),
            "MOCK_TEST_DATABASE_URL": self.url("mock_test", "test"),
            "MOCK_TEST_TOKEN": TEST_TOKEN,
            "MOCK_VERIFY_API_KEY": VERIFY_KEY,
        }
        r = subprocess.run([sys.executable, "-m", "alembic", "-c", str(MOCK_APP / "alembic.ini"), "upgrade", "head"],
                           env=self.env, capture_output=True, text=True, cwd=MOCK_APP)
        assert r.returncode == 0, r.stderr
        self.ui_port, self.verify_port = _free_port(), _free_port()
        self._spawn("mock_app.ui.app", "main", {"MOCK_UI_PORT": str(self.ui_port), "MOCK_UI_HOST": "127.0.0.1"})
        self._spawn("mock_app.verify.app", "main", {"MOCK_VERIFY_PORT": str(self.verify_port), "MOCK_VERIFY_HOST": "127.0.0.1"})
        self.ui = f"http://127.0.0.1:{self.ui_port}"
        self.verify = f"http://127.0.0.1:{self.verify_port}"
        for base in (self.ui, self.verify):
            self._wait_http(base + "/healthz")

    def url(self, role: str, key: str) -> str:
        return f"postgresql+asyncpg://{role}:{PW[key]}@127.0.0.1:{self.pg_port}/mockapp"

    def dsn(self, role: str, key: str) -> str:
        return f"postgresql://{role}:{PW[key]}@127.0.0.1:{self.pg_port}/mockapp"

    def _wait_pg(self) -> None:
        deadline = time.time() + 60
        while time.time() < deadline:
            # The init scripts restart postgres once; require the final server to accept the mock_owner login.
            try:
                if _fetch(self.su_dsn(), "SELECT 1 FROM pg_roles WHERE rolname='mock_owner'"):
                    return
            except (TimeoutError, OSError, asyncpg.PostgresError):
                pass
            time.sleep(0.5)
        raise RuntimeError("postgres did not become ready")

    def su_dsn(self) -> str:
        return f"postgresql://postgres:pgsuper@127.0.0.1:{self.pg_port}/mockapp"

    def _spawn(self, module: str, fn: str, extra: dict[str, str]) -> None:
        p = subprocess.Popen([sys.executable, "-c", f"from {module} import {fn}; {fn}()"],
                             env={**self.env, **extra}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.procs.append(p)

    def _wait_http(self, url: str) -> None:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                if httpx.get(url, timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.3)
        raise RuntimeError(f"{url} not ready")

    def close(self) -> None:
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)


@pytest.fixture(scope="module")
def stack():
    s = Stack("test")
    try:
        yield s
    finally:
        s.close()


def _csrf(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([0-9a-f]+)"', html)
    assert m, html
    return m.group(1)


def _login(stack: Stack) -> httpx.Client:
    c = httpx.Client(base_url=stack.ui, follow_redirects=False)
    tok = _csrf(c.get("/app/login").text)
    r = c.post("/app/login", data={"username": SEED_USER, "password": SEED_PASSWORD, "csrf_token": tok})
    assert r.status_code == 302 and r.headers["location"] == "/app/", r.text
    return c


def _login_set_cookie(stack: Stack) -> str:
    c = httpx.Client(base_url=stack.ui)
    tok = _csrf(c.get("/app/login").text)
    r = c.post("/app/login", data={"username": SEED_USER, "password": SEED_PASSWORD, "csrf_token": tok},
               follow_redirects=False)
    return r.headers["set-cookie"]


def _reset(stack: Stack) -> httpx.Response:
    return httpx.post(stack.ui + "/__test__/reset?force=true", headers={"X-Test-Token": TEST_TOKEN})


def _verify(stack: Stack, path: str, key: str | None = VERIFY_KEY) -> httpx.Response:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return httpx.get(stack.verify + path, headers=headers)


BETA = "/verify/v1/customers?name=Beta%20Heating"


def test_migrated_roles_and_grants(stack: Stack):
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        _fetch(stack.dsn("mock_rw", "rw"), "UPDATE invoices SET status='sent' RETURNING 1")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        _fetch(stack.dsn("mock_rw", "rw"), "SELECT public.test_reset()")
    assert _fetch(stack.dsn("mock_ro", "ro"), "SELECT count(*) FROM verify.customers")[0][0] == 37
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        _fetch(stack.dsn("mock_ro", "ro"), "SELECT * FROM public.customers")
    assert _fetch(stack.su_dsn(), "SELECT rolname FROM pg_roles WHERE rolname LIKE 'mock\\_%' ORDER BY 1") == [
        ("mock_owner",), ("mock_ro",), ("mock_rw",), ("mock_test",)]
    cfg = _fetch(stack.su_dsn(), "SELECT proconfig FROM pg_proc WHERE proname='test_reset'")[0][0]
    assert "search_path=pg_catalog, pg_temp" in cfg


def test_login_create_search_verify_reset(stack: Stack):
    assert _reset(stack).json() == {"reset": True, "seed_version": "1"}
    assert _verify(stack, BETA).json() == {"count": 0, "matches": []}

    anon = httpx.Client(base_url=stack.ui, follow_redirects=False)
    assert anon.get("/app/customers").status_code == 302  # login required
    bad = anon.post("/app/login", data={"username": SEED_USER, "password": "nope",
                                        "csrf_token": _csrf(anon.get("/app/login").text)})
    assert bad.status_code == 200 and "Invalid username or password" in bad.text
    assert "mock_session" not in bad.cookies

    c = _login(stack)
    assert "httponly" in _login_set_cookie(stack).lower() and "samesite=lax" in _login_set_cookie(stack).lower()
    page = c.get("/app/customers?q=acme").text
    assert "Acme Plumbing" in page and "Beta Heating" not in page

    form = c.get("/app/customers/new").text
    tok = _csrf(form)
    assert c.post("/app/customers/new", data={"name": "Beta Heating", "email": ""}).status_code == 403  # no csrf
    r = c.post("/app/customers/new", data={"name": "  Beta   Heating ", "email": "", "csrf_token": tok})
    assert r.status_code == 302
    m = re.fullmatch(r"/app/customers/(\d+)", r.headers["location"])
    assert m
    new_id = m.group(1)
    assert "Beta   Heating" in c.get(r.headers["location"]).text  # stored as typed (trimmed); FR-54 normalizes on read

    listing = c.get("/app/customers?q=beta+heating").text  # search is whitespace/case-insensitive
    assert "Beta   Heating" in listing and "Acme Plumbing" not in listing

    dup_ok = c.post("/app/customers/new", data={"name": "X", "email": "a@b.example", "csrf_token": tok})
    assert dup_ok.status_code == 302
    dup = c.post("/app/customers/new", data={"name": "Y", "email": "A@B.example", "csrf_token": tok})
    assert dup.status_code == 200 and "already exists" in dup.text

    v = _verify(stack, BETA).json()
    assert v["count"] == 1
    assert v["matches"][0]["id"] == new_id and v["matches"][0]["name"].startswith("Beta")
    assert set(v["matches"][0]) == {"id", "name", "email", "created_at"}
    assert _verify(stack, f"/verify/v1/customers/{new_id}").json()["id"] == new_id
    assert _verify(stack, "/verify/v1/customers/99999").status_code == 404

    # pagination: page_size clamped to 200, deterministic order
    assert "page 1 of 1" in c.get("/app/customers?page_size=100000").text

    # reset restores the seed
    assert _reset(stack).status_code == 200
    assert _verify(stack, BETA).json()["count"] == 0
    assert _verify(stack, "/verify/v1/customers?name=acme%20%20plumbing").json()["count"] == 1
    assert httpx.get(stack.ui + "/__test__/counts", headers={"X-Test-Token": TEST_TOKEN}).json()["customers"] == 37


def test_verify_auth_and_isolation(stack: Stack):
    assert _verify(stack, BETA, key=None).status_code == 401
    r = _verify(stack, BETA, key="wrong")
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_api_key"
    assert _verify(stack, "/verify/v1/customers").status_code == 422
    assert httpx.post(stack.verify + "/verify/v1/customers", headers={"Authorization": f"Bearer {VERIFY_KEY}"}).status_code == 405
    assert httpx.get(stack.verify + "/verify/v1/healthz").json() == {"status": "ok"}
    # the verify key opens nothing under /app; a UI session grants nothing under /verify
    assert httpx.get(stack.ui + "/app/customers", headers={"Authorization": f"Bearer {VERIFY_KEY}"},
                     follow_redirects=False).status_code == 302
    c = _login(stack)
    assert httpx.get(stack.verify + BETA, cookies=dict(c.cookies)).status_code == 401


def test_test_endpoint_guards(stack: Stack):
    assert httpx.post(stack.ui + "/__test__/reset").status_code == 401
    assert httpx.post(stack.ui + "/__test__/reset", headers={"X-Test-Token": "bad"}).status_code == 401
    c = _login(stack)  # fresh session => active within 30 s
    r = httpx.post(stack.ui + "/__test__/reset", headers={"X-Test-Token": TEST_TOKEN})
    assert r.status_code == 409 and r.json()["error"]["code"] == "active_sessions"
    c.close()


def test_prod_mode_hides_test_mode():
    s = Stack("prod")
    try:
        assert httpx.post(s.ui + "/__test__/reset", headers={"X-Test-Token": TEST_TOKEN}).status_code == 404
        assert httpx.get(s.ui + "/__test__/counts").status_code == 404
        assert httpx.get(s.ui + "/app/login").status_code == 200
        assert _fetch(s.su_dsn(), "SELECT 1 FROM pg_roles WHERE rolname='mock_test'") == []
        assert _fetch(s.su_dsn(), "SELECT 1 FROM pg_proc WHERE proname='test_reset'") == []
    finally:
        s.close()

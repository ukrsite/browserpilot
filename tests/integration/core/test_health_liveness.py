# ruff: noqa: E501
"""TC-24.3 / TC-24.6 / TC-24.7 (plan S7a): what the liveness endpoints expose and conceal.

Healthy stack (24.3): `/health` 200, `/ready` 200 with the six design-X-8 checks all `ok`, the
`orchestrator_status` row younger than 15 s, `/api/providers` a pure projection of that row -- and the API
container itself env-free of `BP_ORCH_*` and network-blind to the worker and the mock app (NFR-15).
One dependency down at a time (24.6: postgres, browser-worker, mock-app, a provider config the registry
refuses): `/ready` answers 503 and the set of failing checks is exactly the failed dependency (with the whole
DB down nothing else can be computed either, so there all six go red together); the body
carries check names and `ok`/`fail` only -- no hosts, no exception text, no canary. Every case restarts
what it stopped and waits for all-green so no later test inherits a degraded stack. 24.7 ages the DB
clock instead of killing anything: a stale `service_heartbeats` row fails only `verifier`, and a stale
`orchestrator_status` beat fails `provider_config`, `browser_worker` and `mock_app` together -- a row that
stopped beating proves nothing -- with `/api/providers` naming `orchestrator_status_stale`.

`/ready` and `/health` are root-level endpoints the frontend edge does not proxy, so they are probed from
inside the api container (``api_probe``).
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int]

CHECKS = {"postgres", "migrations", "provider_config", "browser_worker", "mock_app", "verifier"}


# --------------------------------------------------------------------------------------------- helpers


def _ready(api_probe: Any) -> tuple[int, dict[str, Any]]:
    code, body = api_probe("/ready")
    assert isinstance(body, dict), body
    return code, body


def _failed(body: dict[str, Any]) -> set[str]:
    assert set(body["checks"]) == CHECKS, body
    return {k for k, v in body["checks"].items() if v != "ok"}


def _assert_clean(body: dict[str, Any], canaries: Any) -> None:
    """503/203 envelopes carry status + checks only; no host, error text or secret shape leaks in."""
    assert set(body) == {"status", "checks"}, body
    assert set(body["checks"].values()) <= {"ok", "fail"}, body
    blob = json.dumps(body, default=str)
    for probe in ("://", "Traceback", "asyncpg", "psycopg", "sqlalchemy", "127.0.0.1", "/var/", "SELECT"):
        assert probe not in blob, (probe, blob)
    for c in canaries:
        assert c.value not in blob, c.name


def _wait_failed(api_probe: Any, want: set[str], timeout: float = 75) -> dict[str, Any]:
    """Poll /ready until exactly ``want`` fails -- a stopped dependency only surfaces on the next status beat."""
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        code, last = _ready(api_probe)
        if code == 503 and _failed(last) == want:
            return last
        time.sleep(1.0)
    raise AssertionError(f"/ready never reported exactly {want}; last={last}")


def _wait_all_green(api_probe: Any, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        code, last = _ready(api_probe)
        if code == 200 and _failed(last) == set():
            return
        time.sleep(1.0)
    raise AssertionError(f"stack never returned to all-green; last={last}")


def _problems(sqlx: Any) -> list[str]:
    row = sqlx("owner")("SELECT problems FROM orchestrator_status WHERE id = 1")[0]
    problems = row["problems"]
    return json.loads(problems) if isinstance(problems, str) else list(problems or [])


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-24.3")
def test_healthy_stack_six_checks_and_blind_api(operator_client: httpx.Client, api_probe, sqlx, net, stack):
    """/health ok, /ready all-green, status row young; /api/providers mirrors the row; api: no BP_ORCH_* env, no route to worker/mock."""
    code, health = api_probe("/health")
    assert code == 200 and health == {"status": "ok"}, (code, health)
    code, ready = _ready(api_probe)
    assert code == 200 and _failed(ready) == set(), ready
    age = sqlx("owner")(
        "SELECT EXTRACT(EPOCH FROM (now() - beat_at)) AS a FROM orchestrator_status WHERE id = 1"
    )[0]["a"]
    assert age is not None and float(age) <= 15, age

    r = operator_client.get("/api/providers")
    assert r.status_code == 200, r.text
    body = r.json()
    row = sqlx("owner")(
        "SELECT provider, model, key_configured, worker_ok, mock_app_ok FROM orchestrator_status WHERE id = 1"
    )[0]
    assert body["active"]["provider"] == row["provider"], (body, row)
    assert body["active"]["key_configured"] is True and body["ready"] is True and body["problems"] == [], body
    assert set(body["supported"]) == {"anthropic", "openai_compatible", "scripted"}, body

    env_out = stack.run("exec", "-T", "api", "env").stdout
    orch_vars = [ln for ln in env_out.splitlines() if ln.startswith("BP_ORCH_")]
    assert orch_vars == [], orch_vars
    assert not net.tcp_connect("api", "browser-worker", 9000), "api can reach the browser worker"
    assert not net.tcp_connect("api", "mock-app", 8081), "api can reach the mock app"


@pytest.mark.tc("TC-24.6")
@pytest.mark.flt
def test_stopped_worker_names_browser_worker(operator_client: httpx.Client, api_probe, sqlx, kill, canaries):
    kill.stop("browser-worker")
    try:
        body = _wait_failed(api_probe, {"browser_worker"})
        assert body["status"] == "not_ready", body
        _assert_clean(body, canaries)
        assert "worker_unreachable" in _problems(sqlx), _problems(sqlx)
        r = operator_client.get("/api/providers")
        assert r.json()["ready"] is False and "worker_unreachable" in r.json()["problems"], r.json()
    finally:
        kill.start("browser-worker")
        kill.wait_running("browser-worker")
        _wait_all_green(api_probe)


@pytest.mark.tc("TC-24.6")
@pytest.mark.flt
def test_stopped_mock_app_names_mock_app(api_probe, sqlx, kill, canaries):
    kill.stop("mock-app")
    try:
        body = _wait_failed(api_probe, {"mock_app"})
        _assert_clean(body, canaries)
        assert "mock_app_unreachable" in _problems(sqlx), _problems(sqlx)
    finally:
        kill.start("mock-app")
        kill.wait_running("mock-app")
        _wait_all_green(api_probe)


@pytest.mark.tc("TC-24.6")
@pytest.mark.flt
def test_broken_provider_config_names_provider_config(api_probe, sqlx, kill, sp, canaries):
    """The registry refuses the config at orchestrator start: only provider_config can fail -- the same beat
    still probes worker and mock-app, and every loop stays alive (intake/scheduler are the only parts off)."""
    sp.use("NEW", PROVIDER="totally_bogus")
    try:
        body = _wait_failed(api_probe, {"provider_config"})
        _assert_clean(body, canaries)
        assert "provider_config_invalid" in _problems(sqlx), _problems(sqlx)
    finally:
        sp.use("NEW")  # stock scripted env back (force-recreate), then wait for the healthy beat
        _wait_all_green(api_probe)


@pytest.mark.tc("TC-24.6")
@pytest.mark.flt
def test_stopped_postgres_fails_readiness_without_leaking(api_probe, kill, canaries):
    """With the database itself down nothing else can be computed: postgres is `fail`, the envelope stays clean."""
    kill.stop("postgres")
    try:
        body = _wait_failed(api_probe, CHECKS, timeout=30)  # _wait_failed already returned on a 503
        assert body["status"] == "not_ready", body
        _assert_clean(body, canaries)
    finally:
        kill.start("postgres")
        kill.wait_running("postgres")
        _wait_all_green(api_probe)


@pytest.mark.tc("TC-24.7")
def test_stale_verifier_heartbeat_names_verifier(api_probe, sqlx, kill, canaries):
    """CLK, not KILL: with the verifier parked, aging its last beat past 30 s flips only the `verifier` check."""
    kill.stop("verifier")
    try:
        sqlx("owner")(
            "UPDATE service_heartbeats SET beat_at = now() - interval '31 seconds' WHERE service = 'verifier'"
        )
        body = _ready(api_probe)[1]
        assert _failed(body) == {"verifier"}, body
        _assert_clean(body, canaries)
    finally:
        kill.start("verifier")
        kill.wait_running("verifier")
        _wait_all_green(api_probe)


@pytest.mark.tc("TC-24.7")
def test_stale_orchestrator_status_fails_three_checks(operator_client: httpx.Client, api_probe, sqlx, kill, canaries):
    """An orchestrator that stopped beating vouches for nothing: all three DB-side signals go fail at once and
    /api/providers says so explicitly with orchestrator_status_stale."""
    kill.stop("orchestrator")
    try:
        sqlx("owner")("UPDATE orchestrator_status SET beat_at = now() - interval '31 seconds' WHERE id = 1")
        body = _ready(api_probe)[1]
        assert _failed(body) == {"provider_config", "browser_worker", "mock_app"}, body
        _assert_clean(body, canaries)
        r = operator_client.get("/api/providers")
        assert r.status_code == 200, r.text
        assert r.json()["ready"] is False and "orchestrator_status_stale" in r.json()["problems"], r.json()
    finally:
        kill.start("orchestrator")
        kill.wait_running("orchestrator")
        _wait_all_green(api_probe)

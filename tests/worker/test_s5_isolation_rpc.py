"""S5: process isolation, context lifecycle and the RPC surface (TC-16.9).

Browser launch is hardened (scrubbed environment, no trace/video/HAR, host-resolver pinning),
worker logging is masked, and the context store behaves to contract: idempotent create/delete,
a typed 404 for unknown ids, one context per profile (a 10s wait, then 409 ``context_busy``),
keepalive resetting the reaper, and no session-replay surface at all.
"""

from __future__ import annotations

import inspect
import logging
import time
from typing import Any

import pytest
from browserpilot.worker import main as worker_main
from browserpilot.worker.contexts import build_launch_options, scrub_environment
from browserpilot.worker.main import RPC_ROUTES
from browserpilot.worker.secrets import SecretStore, UnknownSecretError

from tests.fixtures.plugins.worker_harness import RPC_TOKEN

pytest.importorskip("playwright")

# --- launch hardening (TC-16.9, unit) ---------------------------------------------------------


@pytest.mark.unit
@pytest.mark.tc("TC-16.9")
def test_environment_scrub_drops_debug_and_playwright_flags() -> None:
    out = scrub_environment(
        {
            "PATH": "/usr/bin",
            "HOME": "/home/worker",
            "PLAYWRIGHT_BROWSERS_PATH": "/ms-playwright",
            "DEBUG": "pw:install",
            "PWDEBUG": "1",
            "PW_TEST_CONNECT_WS_ENDPOINT": "ws://evil",
            "PLAYWRIGHT_SKIP_BROWSER_GC": "1",
            "PYTHONUNBUFFERED": "1",
        }
    )
    assert out["PATH"] == "/usr/bin"
    assert out["HOME"] == "/home/worker"
    assert out["PYTHONUNBUFFERED"] == "1"
    assert out["PLAYWRIGHT_BROWSERS_PATH"] == "/ms-playwright", "browser discovery must survive"
    for gone in (
        "DEBUG", "PWDEBUG", "PW_TEST_CONNECT_WS_ENDPOINT", "PLAYWRIGHT_SKIP_BROWSER_GC",
    ):
        assert gone not in out, f"{gone} must be scrubbed before launch"


@pytest.mark.unit
@pytest.mark.tc("TC-16.9")
def test_launch_options_disable_tracing_artifacts() -> None:
    opts = build_launch_options({"localhost", "mock-app"}, headless=True, no_sandbox=False)
    assert opts["traces_dir"] is None
    assert opts["downloads_path"] is None
    for key in ("record_video", "record_har"):
        assert not any(key in str(v) for v in opts.values()) or opts.get(key) is None
    joined = " ".join(opts["args"])
    assert "--host-resolver-rules=" in joined and "MAP * ~NOTFOUND" in joined
    assert "EXCLUDE localhost" in joined and "EXCLUDE mock-app" in joined
    assert "--disable-background-networking" in joined
    assert opts["headless"] is True


@pytest.mark.unit
@pytest.mark.tc("TC-16.9")
def test_worker_entry_configures_masked_logging_and_hmac_auth() -> None:
    assert "configure_logging" in inspect.getsource(worker_main.main), (
        "worker main() must route its own logging through observability.configure_logging"
    )
    assert "compare_digest" in inspect.getsource(worker_main), (
        "bearer token comparison must be constant-time"
    )


# --- secret store (unit) -----------------------------------------------------------------------


@pytest.mark.unit
def test_secret_store_is_ref_only() -> None:
    store = SecretStore({"mock_app_username": "u1", "empty": ""})
    assert store.names() == frozenset({"mock_app_username"})
    assert store.has("mock_app_username") and not store.has("empty")
    assert store.resolve("mock_app_username") == "u1"
    with pytest.raises(UnknownSecretError):
        store.resolve("nope")
    assert store.exact_values() == ["u1"]
    assert "u1" not in repr(store), "repr must not print secret values"


# --- RPC bearer auth + no replay surface (unit shape, int live) --------------------------------


@pytest.mark.unit
def test_no_replay_or_reconcile_routes_exist() -> None:
    assert all("replay" not in p and "reconcile" not in p for _, p in RPC_ROUTES)


@pytest.mark.int
def test_replay_route_is_404(wfx_rpc, wfx_task: str) -> None:
    r = wfx_rpc.call("POST", f"/v1/contexts/{wfx_task}/replay", {})
    assert r.status_code == 404


# --- logging mask (int) -------------------------------------------------------------------------


@pytest.mark.int
@pytest.mark.tc("TC-16.9")
def test_worker_logs_mask_the_rpc_token(wfx_worker: Any, caplog: pytest.LogCaptureFixture) -> None:
    # the session worker registered its bearer token with the shared masker
    assert wfx_worker.app.state.masker.mask(RPC_TOKEN).text == "[REDACTED]"
    with caplog.at_level(logging.WARNING, logger="browserpilot.s5.probe"):
        logging.getLogger("browserpilot.s5.probe").warning(
            "login attempt with token %s", RPC_TOKEN
        )
    assert RPC_TOKEN not in caplog.text
    assert "[REDACTED]" in caplog.text


# --- context lifecycle (int, assertion coverage of the S2-built manager) ----------------------


@pytest.mark.int
def test_create_is_idempotent_and_delete_twice_204(wfx_rpc) -> None:
    tid = "t5-lifecycle-a"
    r1 = wfx_rpc.call("POST", "/v1/contexts", {"task_id": tid, "profile_id": "wfx"})
    assert r1.status_code == 200 and r1.json()["context_id"] == tid
    r2 = wfx_rpc.call("POST", "/v1/contexts", {"task_id": tid, "profile_id": "wfx"})
    assert r2.status_code == 200 and r2.json()["context_id"] == tid
    assert wfx_rpc.call("DELETE", f"/v1/contexts/{tid}").status_code == 204
    assert wfx_rpc.call("DELETE", f"/v1/contexts/{tid}").status_code == 204, (
        "DELETE of a gone context stays 204"
    )


@pytest.mark.int
def test_second_same_profile_create_waits_then_409_busy(wfx_rpc) -> None:
    tid = "t5-busy-holder"
    assert (
        wfx_rpc.call("POST", "/v1/contexts", {"task_id": tid, "profile_id": "wfx"}).status_code
        == 200
    )
    try:
        t0 = time.monotonic()
        r = wfx_rpc.call("POST", "/v1/contexts", {"task_id": "t5-busy-racer", "profile_id": "wfx"})
        waited = time.monotonic() - t0
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "context_busy"
        assert 9.0 <= waited <= 30.0, f"busy path waited {waited:.1f}s (spec: ~10s)"
    finally:
        assert wfx_rpc.call("DELETE", f"/v1/contexts/{tid}").status_code == 204


@pytest.mark.int
def test_unknown_context_is_typed_404_on_every_route(wfx_rpc) -> None:
    u = "t5-no-such-ctx"
    routes: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", "/snapshot", {}),
        ("POST", "/login", {}),
        ("POST", "/keepalive", None),
        ("POST", "/describe_submit", {"ref": "s1e1"}),
        ("POST", "/find_records", {"kind": "customer", "name_normalized": "x"}),
        (
            "POST", "/execute",
            {"step_id": "s1", "action": {"type": "navigate", "url": "http://localhost:1/app/x"}},
        ),
    ]
    for method, suffix, body in routes:
        r = wfx_rpc.call(method, f"/v1/contexts/{u}{suffix}", body)
        assert r.status_code == 404, f"{method} {suffix}: {r.status_code}"
        assert r.json()["error"]["code"] == "unknown_context"
    assert wfx_rpc.call("DELETE", f"/v1/contexts/{u}").status_code == 204


@pytest.mark.int
def test_listing_shows_created_context(wfx_rpc, wfx_task: str) -> None:
    listing = wfx_rpc.call("GET", "/v1/contexts").json()
    rows = [c for c in listing if c["task_id"] == wfx_task]
    assert len(rows) == 1
    assert set(rows[0]) == {"task_id", "created_at", "locked"}


@pytest.mark.int
def test_reaper_idle_times_out_but_keepalive_and_lock_defer(
    wfx_rpc, wfx_task: str, wfx_worker: Any
) -> None:
    stale = time.monotonic() - 1_000_000

    async def _reap() -> list[str]:
        wfx_worker.manager.get(wfx_task).last_activity = stale
        return await wfx_worker.manager.reap_once()

    assert wfx_task in wfx_worker.call(_reap)
    # a re-created context + keepalive resets the clock: the next sweep leaves it alone
    assert wfx_rpc.call("POST", "/v1/contexts", {"task_id": wfx_task, "profile_id": "wfx"}).status_code == 200  # noqa: E501
    async def _keepalive_then_reap() -> list[str]:
        ctx = wfx_worker.manager.get(wfx_task)
        assert ctx is not None
        ctx.last_activity = stale
        wfx_worker.manager.keepalive(wfx_task)  # resets last_activity
        return await wfx_worker.manager.reap_once()

    assert wfx_worker.call(_keepalive_then_reap) == []

    async def _locked_then_reap() -> list[str]:
        ctx = wfx_worker.manager.get(wfx_task)
        assert ctx is not None
        await ctx.lock.acquire()
        try:
            ctx.last_activity = stale
            return await wfx_worker.manager.reap_once()
        finally:
            ctx.lock.release()

    assert wfx_worker.call(_locked_then_reap) == [], "a busy context must never be reaped"


@pytest.mark.int
def test_fill_with_unknown_value_ref_blocks_without_touching_secrets(
    wfx_rpc, wfx_task: str, wfx
) -> None:
    wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/form"})
    snap = wfx_rpc.snapshot(wfx_task)
    ref = next(n["ref"] for n in snap["nodes"] if n["kind"] == "input")
    r = wfx_rpc.execute(
        wfx_task, {"type": "fill", "target": ref, "value_ref": "no_such_secret_ref"}
    )
    assert r["status"] == "blocked", r
    assert r["error_class"] == "unknown"

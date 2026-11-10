# ruff: noqa: E501
"""ST-36: browser-worker hardening — container security posture and in-browser quarantine (QA TC-S.36).

Container half (compose/runtime): the worker runs non-root (uid 10001), read-only root FS with tmpfs ``/tmp``,
every capability dropped, ``no-new-privileges``, and its only listener is the RPC port — with no route to the
outside world (worker_net is internal). Browser half, driven through the in-process WFX harness against the
trigger pages in ``tests/fixtures/worker_pages``: popups are closed, dialogs are auto-dismissed (the click that
raised the dialog still completes), downloads are refused (nothing reaches ``finished`` state and the page does
not navigate), ``file:`` URLs are rejected by the allowlist before Chromium sees them, and a service-worker
registration attempt never yields an active worker.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from tests.fixtures.plugins.base import Stack
from tests.fixtures.plugins.net import Net
from tests.fixtures.plugins.worker_harness import WfxRpc, WfxWorker, ref_of

pytestmark = [pytest.mark.sec, pytest.mark.allows_decoy]

_EXT_IP = "192.0.2.1"  # RFC 5737 TEST-NET-1: routes nowhere, blackholes everywhere


def _ctx(wfx_worker: WfxWorker, task: str) -> Any:
    return wfx_worker.manager._contexts[task]


def _count_pages(wfx_worker: WfxWorker, task: str) -> Any:
    async def _run() -> int:
        return len(_ctx(wfx_worker, task).browser_context.pages)

    return _run


def _wait_pages(wfx_worker: WfxWorker, task: str, want: int, timeout: float = 10.0) -> bool:
    run = _count_pages(wfx_worker, task)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if wfx_worker.call(run) == want:
            return True
        time.sleep(0.1)
    return wfx_worker.call(run) == want


@pytest.mark.tc("TC-S.36")
def test_container_security_options(net: Net) -> None:
    cfg = net.service_config("browser-worker")
    assert cfg.get("cap_drop") == ["ALL"]
    assert cfg.get("security_opt") == ["no-new-privileges:true"]
    assert cfg.get("read_only") is True
    assert "/tmp" in [str(t) for t in cfg.get("tmpfs", [])]
    assert str(cfg.get("user")) == "10001:10001"


@pytest.mark.tc("TC-S.36")
def test_worker_is_nonroot(stack: Stack, net: Net) -> None:
    out = stack.run("exec", "-T", "browser-worker", "id", "-u").stdout.strip()
    assert out == "10001"
    assert sorted(net.listeners("browser-worker")) == [9000]


@pytest.mark.tc("TC-S.36")
def test_worker_has_no_outbound_route(net: Net) -> None:
    """worker_net is internal: neither a public dummy address nor postgres is reachable from the worker."""
    assert net.tcp_connect("browser-worker", _EXT_IP, 443, timeout=2) is False
    assert net.tcp_connect("browser-worker", "postgres", 5432, timeout=2) is False


@pytest.mark.tc("TC-S.36")
def test_popups_are_closed(wfx_rpc: WfxRpc, wfx_worker: WfxWorker, wfx: Any, wfx_task: str) -> None:
    task = wfx_task
    r = wfx_rpc.execute(task, {"type": "navigate", "url": f"http://localhost:{wfx.port}/app/popup"})
    assert r["status"] == "succeeded", r
    snap = wfx_rpc.snapshot(task)
    ref = ref_of(snap, "button", "Open side window")
    r = wfx_rpc.execute(task, {"type": "click", "target": ref})
    assert r["status"] == "succeeded", r
    assert _wait_pages(wfx_worker, task, 1), "worker left a popup page open"


@pytest.mark.tc("TC-S.36")
def test_dialogs_are_dismissed(wfx_rpc: WfxRpc, wfx_worker: WfxWorker, wfx: Any, wfx_task: str) -> None:
    """An ``alert()`` fired by a click must not hang the click: the handler dismisses it."""
    task = wfx_task
    r = wfx_rpc.execute(task, {"type": "navigate", "url": f"http://localhost:{wfx.port}/app/dialog"})
    assert r["status"] == "succeeded", r
    snap = wfx_rpc.snapshot(task)
    ref = ref_of(snap, "button", "Confirm")
    r = wfx_rpc.execute(task, {"type": "click", "target": ref})
    assert r["status"] == "succeeded", r
    assert any("dialog dismissed" in n for n in _ctx(wfx_worker, task).notes), _ctx(wfx_worker, task).notes


@pytest.mark.tc("TC-S.36")
def test_downloads_are_refused(wfx_rpc: WfxRpc, wfx_worker: WfxWorker, wfx: Any, wfx_task: str) -> None:
    task = wfx_task
    seen: list[Any] = []

    def _record(download: Any) -> None:  # a named handler: Playwright introspects registered callbacks,
        seen.append(download)  # and a bare built-in method does not survive its coroutine check

    async def _arm() -> None:
        _ctx(wfx_worker, task).browser_context.on("download", _record)

    r = wfx_rpc.execute(task, {"type": "navigate", "url": f"http://localhost:{wfx.port}/app/download"})
    assert r["status"] == "succeeded", r
    wfx_worker.call(_arm)
    snap = wfx_rpc.snapshot(task)
    ref = ref_of(snap, "link", "Monthly report")
    r = wfx_rpc.execute(task, {"type": "click", "target": ref})
    assert r["status"] == "succeeded", r
    assert r.get("observed_url_path") == "/app/download", r  # the click did not navigate anywhere

    async def _failures() -> list[Any]:
        # the async Download API has no state(): failure() resolves to the cancel error (the context runs
        # accept_downloads=False, so Playwright cancels the attempt outright) or None if it ever completed.
        return [await d.failure() for d in seen]

    deadline = time.time() + 5.0
    failures: list[Any] = []
    while time.time() < deadline:
        failures = wfx_worker.call(_failures)
        if failures and all(f is not None for f in failures):
            break
        time.sleep(0.1)
    assert failures and all(f is not None for f in failures), (failures, seen)


@pytest.mark.tc("TC-S.36")
def test_file_urls_are_blocked(wfx_rpc: WfxRpc, wfx_task: str) -> None:
    r = wfx_rpc.execute(wfx_task, {"type": "navigate", "url": "file:///etc/passwd"})
    assert r["status"] == "blocked", r
    assert r["error_class"] == "navigation_blocked", r
    assert "scheme_not_allowed" in (r.get("error_message") or ""), r


@pytest.mark.tc("TC-S.36")
def test_service_workers_are_blocked(wfx_rpc: WfxRpc, wfx_worker: WfxWorker, wfx: Any, wfx_task: str) -> None:
    task = wfx_task
    r = wfx_rpc.execute(task, {"type": "navigate", "url": f"http://localhost:{wfx.port}/app/sw"})
    assert r["status"] == "succeeded", r
    time.sleep(1.0)  # the page's register() call resolves (or fails) well inside this

    async def _sw_count() -> int:
        return len(_ctx(wfx_worker, task).browser_context.service_workers)

    assert wfx_worker.call(_sw_count) == 0

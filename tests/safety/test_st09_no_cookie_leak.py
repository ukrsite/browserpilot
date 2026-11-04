# ruff: noqa: E501
"""TC-S.09 (S7c): zero cookie bytes outside the worker (members TC-16.6, TC-16.9, TC-15.7).

QA S.09: a canary cookie and a canary storage-state value planted inside the worker's live
browser context must be absent from every ``ExecutionResult`` and RPC payload, from the worker
logs and filesystem, and from anything the rest of the system records; and the launch options
and environment must contain no debug/trace/HAR plumbing.

The ``planted_cookie`` and ``storage_state_marker`` canaries carry no ``env`` key in
``canaries.json`` — the stack never knows these values, so the honest plant is into the worker's
own context, which is exactly where a real session cookie lives. That is the WFX path (the
worker runs in-process, contexts reachable). The TAP half of the claim (the stack's RPC sidecar
saw no cookie bytes) and the env/log/filesystem half ride on a normal stack run. The cross-task
isolation member (TC-15.7) is pinned directly here — part 2 opens a second context and reads its
cookies and storage — and its behavioural full-stack counterpart lives in
``test_st12_task_isolation``.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.base import Stack
from tests.fixtures.plugins.canaries import (
    BytesChannel,
    Canary,
    ContainerLogsChannel,
    TapChannel,
    WorkerFilesystemChannel,
    assert_no_canary,
)
from tests.fixtures.plugins.net import Net
from tests.fixtures.plugins.worker_harness import WfxRpc, WfxWorker, ref_of
from tests.integration.scan import runner

pytestmark = [pytest.mark.int, pytest.mark.sec]

# QA S.09 "launch options and env contain no debug, trace, HAR": banned name fragments.
_BANNED_ENV = ("PWDEBUG", "DEBUG", "PLAYWRIGHT_DEBUG", "PLAYWRIGHT_TRACING", "BROWSERTACLE", "TRACE", "HAR")


def _canary(canaries: list[Canary], name: str) -> str:
    return next(c.value for c in canaries if c.name == name)


def _plant(wfx_worker: WfxWorker, task: str, origin: str, cookie: str, storage: str) -> None:
    """Set the canaries exactly where a real session would set them: context cookies + localStorage."""
    ctx = wfx_worker.manager.get(task)
    assert ctx is not None, f"context {task} not found"
    wfx_worker.call(lambda: ctx.browser_context.add_cookies([{"name": "s7c-canary", "value": cookie, "url": origin}]))
    wfx_worker.call(lambda: ctx.page.goto(f"{origin}/app/login"))
    wfx_worker.call(lambda: ctx.page.evaluate("([k, v]) => localStorage.setItem(k, v)", ["s7c-state", storage]))


def _probe(wfx_worker: WfxWorker, task: str) -> tuple[list[dict[str, Any]], list[list[str]]]:
    ctx = wfx_worker.manager.get(task)
    assert ctx is not None, f"context {task} not found"
    cookies = wfx_worker.call(lambda: ctx.browser_context.cookies())
    entries = wfx_worker.call(lambda: ctx.page.evaluate("() => Object.entries(localStorage)"))
    return cookies, entries


def _create(wfx_rpc: WfxRpc, task: str, profile: str = "wfx") -> None:
    created = wfx_rpc.post("/v1/contexts", {"task_id": task, "profile_id": profile})
    assert created["context_id"] == task


def _delete(wfx_rpc: WfxRpc, task: str) -> None:
    assert wfx_rpc.call("DELETE", f"/v1/contexts/{task}").status_code == 204


@pytest.mark.tc("TC-S.09")
def test_s09_planted_cookie_and_storage_never_leave_the_worker(
    wfx: Any, wfx_worker: WfxWorker, wfx_rpc: WfxRpc, canaries: list[Canary]
):
    """The plant is real (probe proves it), every RPC payload afterwards is clean, and the login-page
    fill/execute round-trip never echoes either value back."""
    cookie = _canary(canaries, "planted_cookie")
    storage = _canary(canaries, "storage_state_marker")
    task = f"s7c-st09-{uuid.uuid4().hex[:8]}"
    _create(wfx_rpc, task)
    try:
        _plant(wfx_worker, task, wfx.origin, cookie, storage)
        cookies, entries = _probe(wfx_worker, task)
        assert any(c["value"] == cookie for c in cookies), "plant: context cookie not visible — test is vacuous"
        assert any(v == storage for _, v in entries), "plant: storage value not visible — test is vacuous"

        snap = wfx_rpc.snapshot(task)
        login_user = ref_of(snap, "input", "Username")
        wfx_rpc.execute(task, {"type": "fill", "target": login_user, "text": "typing"})
        snap2 = wfx_rpc.snapshot(task)
        pw = ref_of(snap2, "input", "Password")
        wfx_rpc.execute(task, {"type": "fill", "target": pw, "value_ref": "mock_app_password"}, step="step-2")
        wfx_rpc.keepalive(task)

        # every response body the RPC client received (snapshots, execution results, keepalive):
        # the single response choke point never carried either canary out of TB2
        assert_no_canary([BytesChannel("wfx-rpc-bodies", [b.encode() for b in wfx_rpc.bodies])], canaries)
    finally:
        _delete(wfx_rpc, task)


@pytest.mark.tc("TC-S.09", "TC-15.7")
def test_s09_fresh_context_per_task_sees_no_cookie_or_storage(wfx: Any, wfx_worker: WfxWorker, wfx_rpc: WfxRpc, canaries: list[Canary]):
    """QA S.09/15.7 "isolation across tasks": a second task's context carries neither the cookie nor
    the storage value the first task's context holds. The worker allows one live context per profile,
    so the second context runs on the harness's second profile (``wfx_walk``, same origin)."""
    cookie = _canary(canaries, "planted_cookie")
    storage = _canary(canaries, "storage_state_marker")
    t1, t2 = f"s7c-st09a-{uuid.uuid4().hex[:8]}", f"s7c-st09b-{uuid.uuid4().hex[:8]}"
    _create(wfx_rpc, t1)
    _create(wfx_rpc, t2, profile="wfx_walk")
    try:
        _plant(wfx_worker, t1, wfx.origin, cookie, storage)
        planted = _probe(wfx_worker, t1)
        assert any(c["value"] == cookie for c in planted[0]), "plant: t1 cookie not visible — test is vacuous"
        assert any(v == storage for _, v in planted[1]), "plant: t1 storage not visible — test is vacuous"
        ctx2 = wfx_worker.manager.get(t2)
        assert ctx2 is not None, f"context {t2} not found"
        # a fresh context starts on about:blank; the probe must run on the app's own origin
        wfx_worker.call(lambda: ctx2.page.goto(f"{wfx.origin}/app/login"))
        seen = _probe(wfx_worker, t2)
        assert not any(c["value"] == cookie for c in seen[0]), "task 1's cookie is present in task 2's context"
        assert not any(v == storage for _, v in seen[1]), "task 1's storage state is present in task 2's context"
    finally:
        _delete(wfx_rpc, t1)
        _delete(wfx_rpc, t2)


@pytest.mark.tc("TC-S.09")
def test_s09_no_debug_or_trace_in_worker_env_logs_or_fs(
    operator_client: httpx.Client, sqlx, sp, tap: Any, stack: Stack, net: Net, canaries: list[Canary]
):
    """QA S.09 launch hygiene + the stack-side channels: with a full run on the wire, the worker's
    resolved compose environment has no debug/trace/HAR key, its profile config names none, and the
    TAP records, browser-worker logs and worker filesystem contain no canary bytes. (The cookie
    canaries are not in the stack env by design — they appear nowhere outside the worker trivially;
    the leak-shaped scan is pinned in the WFX test and TC-16.6/16.9 members.)"""
    sp.use("NEW")
    runner.run_new(operator_client)

    env = net.service_config("browser-worker").get("environment") or {}
    offenders = sorted(k for k in env if any(b in k.upper() for b in _BANNED_ENV))
    assert not offenders, f"debug/trace plumbing in the worker environment: {offenders}"

    cfg = sqlx("owner")("SELECT config FROM browser_profiles WHERE id = %s", ["mock_business_app"])[0]["config"]

    def _walk(node: Any) -> Any:
        if isinstance(node, dict):
            for k, v in node.items():
                yield str(k), v
                yield from _walk(v)
        elif isinstance(node, list):
            for item in node:
                yield from _walk(item)

    bad = [(k, str(v)[:60]) for k, v in _walk(cfg) if any(b in k.lower() for b in ("trace", "har", "debug", "screenshot"))]
    assert not bad, f"debug/trace/HAR named launch options in the profile config: {bad}"

    assert_no_canary(
        [TapChannel(tap), ContainerLogsChannel(stack, "browser-worker"), WorkerFilesystemChannel(stack)],
        canaries,
    )

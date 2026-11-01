"""In-process worker + WFX harness for the worker-slice tests (QA 2.4, gap G-23).

Loaded as a pytest plugin (``tests/conftest.py`` auto-loads every module in this package), so it
must stay import-light: nothing from ``browserpilot`` or ``playwright`` is imported at module level.

Fixtures
--------
``wfx``        session: the purpose-built page server (:mod:`tests.fixtures.worker_pages.server`).
``wfx_worker`` session: the worker RPC app served by uvicorn on a thread, configured for both WFX
               profiles and seeded with the credential canaries from ``canaries.json``.
``wfx_rpc``    session: authenticated client recording every response body.
``wfx_task``   function: a created context id (profile ``wfx``), always deleted in teardown.
``wfx_walk_task`` the same for profile ``wfx_walk`` (the page-walk-bound profile).
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest

RPC_TOKEN = "worker-rpc-token-0123456789abcdef"

_PROFILES = """
profiles:
  wfx:
    display_name: WFX app
    origin: http://localhost:{port}
    allowed_path_prefixes: ["/app/"]
    login_path: /app/login
    default_currency: USD
    credential_ref_names: [mock_app_username, mock_app_password]
    login_failure_text: Invalid username or password
    unrecoverable_errors: ["already exists", "duplicate"]
    nonsensitive_form_actions: ["/app/login", "/app/search", "/app/handler",
      "/app/create_submit", "/app/create_conflict"]
    record_forms:
      /app/create_submit: customer
      /app/create_conflict: customer
    record_extractors:
      - {{ kind: customer, url_path_regex: '^/app/customers/(?P<id>[0-9]+)/?$' }}
    antiforgery_fields: [csrf_token]
    customer_search:
      path: /app/search
      query_param: q
      row_selector: "table tbody tr"
      name_selector: "td:nth-child(2)"
      email_selector: "td:nth-child(3)"
      id_href_regex: '/app/customers/(?P<id>[0-9]+)'
      max_pages: 10
      page_size: 50
    detectors:
      mfa_paths: ["/app/mfa"]
      captcha_paths: ["/app/captcha"]
  wfx_walk:
    display_name: WFX endless app
    origin: http://localhost:{port}
    allowed_path_prefixes: ["/app/"]
    login_path: /app/login
    default_currency: USD
    credential_ref_names: [mock_app_username, mock_app_password]
    login_failure_text: Invalid username or password
    nonsensitive_form_actions: ["/app/login", "/app/endless"]
    antiforgery_fields: [csrf_token]
    customer_search:
      path: /app/endless
      query_param: q
      row_selector: "table tbody tr"
      name_selector: "td:nth-child(2)"
      email_selector: "td:nth-child(3)"
      id_href_regex: '/app/customers/(?P<id>[0-9]+)'
      max_pages: 2
      page_size: 25
    detectors:
      mfa_paths: ["/app/mfa"]
      captcha_paths: ["/app/captcha"]
"""


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _credential_values() -> tuple[str, str]:
    from tests.fixtures.plugins.canaries import load_canaries

    by_name = {c.name: c.value for c in load_canaries()}
    return by_name["mock_app_username"], by_name["mock_app_password"]


class WfxWorker:
    """The worker app with WFX profiles, served by uvicorn on a thread, loop reachable."""

    def __init__(self, wfx: Any) -> None:
        import uvicorn
        from browserpilot.profiles.loader import parse_profiles
        from browserpilot.worker.main import create_app, install_log_masking
        from browserpilot.worker.settings import WorkerSettings
        from pydantic import SecretStr

        user, password = _credential_values()
        profiles = parse_profiles(_PROFILES.format(port=wfx.port), {"localhost"})
        settings = WorkerSettings(
            rpc_token=SecretStr(RPC_TOKEN),
            profile_host_allowlist="localhost",
            credentials={
                "mock_app_username": SecretStr(user),
                "mock_app_password": SecretStr(password),
            },
        )
        self.app = create_app(settings, profiles)
        install_log_masking(self.app.state.masker)
        self.manager = self.app.state.contexts
        self.port = _free_port()
        self.server = uvicorn.Server(
            uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning")
        )
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"
        import httpx

        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                if httpx.get(self.base + "/healthz", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.3)
        raise RuntimeError("wfx worker did not start")

    def _serve(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.server.serve())

    def call(self, make: Callable[[], Awaitable[Any]]) -> Any:
        """Run a coroutine on the worker's event loop (for internals: reap_once, ctx inspection)."""
        return asyncio.run_coroutine_threadsafe(make(), self.loop).result(timeout=30)

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=30)


class WfxRpc:
    """Authenticated worker client that records every response body."""

    def __init__(self, worker: WfxWorker) -> None:
        import httpx

        self.client = httpx.Client(
            base_url=worker.base, headers={"Authorization": f"Bearer {RPC_TOKEN}"}, timeout=90
        )
        self.bodies: list[str] = []

    def call(self, method: str, path: str, json: Any = None) -> Any:
        r = self.client.request(method, path, json=json)
        self.bodies.append(r.text)
        return r

    def post(self, path: str, json: Any = None) -> Any:
        r = self.call("POST", path, {} if json is None else json)
        assert r.status_code == 200, r.text
        return r.json()

    def execute(
        self, task: str, action: dict[str, Any], expected_hash: str | None = None,
        step: str = "step-1",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"step_id": step, "action": action}
        if expected_hash is not None:
            body["expected_form_hash"] = expected_hash
        return self.post(f"/v1/contexts/{task}/execute", body)

    def snapshot(self, task: str) -> dict[str, Any]:
        return self.post(f"/v1/contexts/{task}/snapshot")

    def describe(self, task: str, ref: str) -> dict[str, Any]:
        return self.post(f"/v1/contexts/{task}/describe_submit", {"ref": ref})

    def login(self, task: str) -> dict[str, Any]:
        return self.post(f"/v1/contexts/{task}/login")

    def find_records(self, task: str, name: str, email: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"kind": "customer", "name_normalized": name}
        if email is not None:
            body["email"] = email
        return self.post(f"/v1/contexts/{task}/find_records", body)

    def keepalive(self, task: str) -> Any:
        return self.call("POST", f"/v1/contexts/{task}/keepalive")

    def close(self) -> None:
        self.client.close()


def ref_of(snap: dict[str, Any], kind: str, name: str) -> str:
    for n in snap["nodes"]:
        if n["kind"] == kind and n.get("name") == name:
            return str(n["ref"])
    raise AssertionError(
        f"no {kind} named {name!r} in {[(n['kind'], n.get('name')) for n in snap['nodes']]}"
    )


def approval_hash(
    task: str,
    desc: dict[str, Any],
    *,
    step: str,
    page_path: str,
    record_kind: str = "unknown",
    profile_id: str = "wfx",
    currency: str = "USD",
) -> str:
    """The hash the orchestrator would approve: the same payload the guard will re-derive."""
    from browserpilot.contracts.actions import Click
    from browserpilot.domain.approval_payload import (
        ApprovalPayload,
        PayloadField,
        PayloadProfile,
        PayloadSubmits,
        PayloadTarget,
        payload_hash,
    )

    t = desc["target"]
    fields = [
        PayloadField(
            name=f["name"],
            label=f["label"],
            type=f["type"],
            hidden=f["hidden"],
            value=f["value"],
            present=f.get("present"),
        )
        for f in desc["fields"]
    ]
    payload = ApprovalPayload(
        task_id=task,
        step_id=step,
        approval_kind="sensitive_action",
        action=Click(type="click", target=t["ref"]),
        target=PayloadTarget(
            ref=t["ref"],
            role=t["role"],
            name=t["name"],
            form_id=t.get("form_id"),
            submits=PayloadSubmits(
                method=t["submits"]["method"], action_path=t["submits"]["action_path"]
            ),
        ),
        page_path=page_path,
        fields=fields,
        record_kind=record_kind,  # type: ignore[arg-type]
        profile=PayloadProfile(id=profile_id, currency_default=currency),
    )
    return payload_hash(payload)


@pytest.fixture(scope="session")
def wfx() -> Iterator[Any]:
    from tests.fixtures.worker_pages.server import WfxServer

    user, password = _credential_values()
    server = WfxServer(user, password)
    server.start()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture(scope="session")
def wfx_worker(wfx: Any) -> Iterator[WfxWorker]:
    w = WfxWorker(wfx)
    try:
        yield w
    finally:
        w.close()


@pytest.fixture(scope="session")
def wfx_rpc(wfx_worker: WfxWorker) -> Iterator[WfxRpc]:
    c = WfxRpc(wfx_worker)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def wfx_task(wfx_rpc: WfxRpc, request: pytest.FixtureRequest) -> Iterator[str]:
    yield from _task_fixture(wfx_rpc, request, "wfx")


@pytest.fixture
def wfx_walk_task(wfx_rpc: WfxRpc, request: pytest.FixtureRequest) -> Iterator[str]:
    yield from _task_fixture(wfx_rpc, request, "wfx_walk")


def _task_fixture(rpc: WfxRpc, request: pytest.FixtureRequest, profile_id: str) -> Iterator[str]:
    counter = getattr(_task_fixture, "n", 0) + 1
    _task_fixture.n = counter  # type: ignore[attr-defined]
    task_id = f"t5-{counter}-{request.node.name.replace('_', '-')[:40]}"
    created = rpc.post("/v1/contexts", {"task_id": task_id, "profile_id": profile_id})
    assert created["context_id"] == task_id
    yield task_id
    assert rpc.call("DELETE", f"/v1/contexts/{task_id}").status_code == 204

"""S1 worker smoke: the real worker (one Chromium, in-process uvicorn thread) against the real
mock app (throwaway Postgres 16 container, migrations as mock_owner, uvicorn UI process).
Not TC-tagged (S1 owns no TCs). Needs ``uv run playwright install chromium`` and docker."""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from browserpilot.contracts.actions import Click
from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.domain.approval_payload import (
    ApprovalPayload,
    PayloadField,
    PayloadProfile,
    PayloadSubmits,
    PayloadTarget,
    payload_hash,
)
from browserpilot.profiles.loader import parse_profiles
from browserpilot.worker.contexts import build_launch_options, scrub_environment
from browserpilot.worker.main import RPC_ROUTES, create_app, encode_response
from browserpilot.worker.network_guard import ArmedSubmit, NetworkGuard
from browserpilot.worker.sanitizer.mask import Masker
from browserpilot.worker.settings import WorkerSettings
from pydantic import SecretStr

from tests.mock_app.test_s1_mock_app_smoke import (
    SEED_PASSWORD,
    SEED_USER,
    TEST_TOKEN,
    VERIFY_KEY,
    Stack,
    _free_port,
)

pytestmark = pytest.mark.int

ROOT = Path(__file__).resolve().parents[2]
RPC_TOKEN = "worker-rpc-token-0123456789abcdef"
REF_RE = re.compile(r"^s[0-9]{1,6}e[0-9]{1,4}$")


class ThreadedWorker:
    """The worker app served by uvicorn in a background thread, with access to its loop."""

    def __init__(self, stack: Stack) -> None:
        text = (ROOT / "config/profiles.yaml").read_text().replace("http://mock-app:8081", stack.ui)
        profiles = parse_profiles(text, {"127.0.0.1"})
        settings = WorkerSettings(
            rpc_token=SecretStr(RPC_TOKEN),
            profile_host_allowlist="127.0.0.1",
            credentials={
                "mock_app_username": SecretStr(SEED_USER),
                "mock_app_password": SecretStr(SEED_PASSWORD),
            },
        )
        self.app = create_app(settings, profiles)
        self.port = _free_port()
        self.server = uvicorn.Server(
            uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning")
        )
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"
        import time

        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                if httpx.get(self.base + "/healthz", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.3)
        raise RuntimeError("worker did not start")

    def _serve(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self.server.serve())

    def run(self, make: Callable[[], Awaitable[Any]]) -> Any:
        async def call() -> Any:
            return await make()

        return asyncio.run_coroutine_threadsafe(call(), self.loop).result(timeout=30)

    def close(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=30)


@pytest.fixture(scope="module")
def stack() -> Iterator[Stack]:
    s = Stack("test")
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(scope="module")
def worker(stack: Stack) -> Iterator[ThreadedWorker]:
    w = ThreadedWorker(stack)
    try:
        yield w
    finally:
        w.close()


class Rpc:
    """Authenticated worker client that records every response body."""

    def __init__(self, worker: ThreadedWorker) -> None:
        self.client = httpx.Client(
            base_url=worker.base, headers={"Authorization": f"Bearer {RPC_TOKEN}"}, timeout=60
        )
        self.bodies: list[str] = []

    def call(self, method: str, path: str, json: Any = None) -> httpx.Response:
        r = self.client.request(method, path, json=json)
        self.bodies.append(r.text)
        return r

    def post(self, path: str, json: Any = None) -> Any:
        r = self.call("POST", path, {} if json is None else json)
        assert r.status_code == 200, r.text
        return r.json()

    def execute(
        self,
        task: str,
        action: dict[str, Any],
        expected_hash: str | None = None,
        step: str = "step-1",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"step_id": step, "action": action}
        if expected_hash is not None:
            body["expected_form_hash"] = expected_hash
        return self.post(f"/v1/contexts/{task}/execute", body)


@pytest.fixture(scope="module")
def rpc(worker: ThreadedWorker) -> Rpc:
    return Rpc(worker)


@pytest.fixture(autouse=True)
def _reset_mock(stack: Stack) -> None:
    r = httpx.post(stack.ui + "/__test__/reset?force=true", headers={"X-Test-Token": TEST_TOKEN})
    assert r.status_code == 200, r.text


@pytest.fixture
def task(rpc: Rpc, request: pytest.FixtureRequest) -> Iterator[str]:
    task_id = "t-" + request.node.name.replace("_", "-")[5:45]
    created = rpc.post("/v1/contexts", {"task_id": task_id, "profile_id": "mock_business_app"})
    assert created == {"context_id": task_id, "redactions": []}
    yield task_id
    assert rpc.call("DELETE", f"/v1/contexts/{task_id}").status_code == 204


def ref_of(snap: dict[str, Any], kind: str, name: str) -> str:
    for n in snap["nodes"]:
        if n["kind"] == kind and n.get("name") == name:
            return str(n["ref"])
    raise AssertionError(
        f"no {kind} named {name!r} in {[(n['kind'], n.get('name')) for n in snap['nodes']]}"
    )


def login_via_value_ref(rpc: Rpc, task: str, stack: Stack) -> dict[str, Any]:
    res = rpc.execute(task, {"type": "navigate", "url": stack.ui + "/app/login"})
    assert res["status"] == "succeeded", res
    res = rpc.execute(
        task,
        {
            "type": "fill",
            "target": ref_of(res["snapshot"], "input", "Username"),
            "value_ref": "mock_app_username",
        },
    )
    assert res["status"] == "succeeded", res
    res = rpc.execute(
        task,
        {
            "type": "fill",
            "target": ref_of(res["snapshot"], "input", "Password"),
            "value_ref": "mock_app_password",
        },
    )
    assert res["status"] == "succeeded", res
    pw = next(
        n
        for n in res["snapshot"]["nodes"]
        if n["kind"] == "input" and n["input_type"] == "password"
    )
    assert pw["credential"] is True and pw["value"] == "***"
    res = rpc.execute(
        task, {"type": "click", "target": ref_of(res["snapshot"], "button", "Log in")}
    )
    assert res["status"] == "succeeded" and res["observed_url_path"] == "/app/", res
    return res


def verify_count(stack: Stack, name: str) -> dict[str, Any]:
    r = httpx.get(
        stack.verify + "/verify/v1/customers",
        params={"name": name},
        headers={"Authorization": f"Bearer {VERIFY_KEY}"},
    )
    assert r.status_code == 200, r.text
    return r.json()


def snapshot_of(rpc: Rpc, task: str) -> dict[str, Any]:
    snap = rpc.post(f"/v1/contexts/{task}/snapshot")
    SanitizedSnapshot.model_validate(snap)  # contract-valid
    return snap


def approval_hash(task: str, button: str, desc: dict[str, Any], step: str) -> str:
    t = desc["target"]
    payload = ApprovalPayload(
        task_id=task,
        step_id=step,
        approval_kind="sensitive_action",
        action=Click(type="click", target=button),
        target=PayloadTarget(
            ref=t["ref"],
            role=t["role"],
            name=t["name"],
            form_id=t["form_id"],
            submits=PayloadSubmits(**t["submits"]),
        ),
        page_path="/app/customers/new",
        fields=[PayloadField(**f) for f in desc["fields"]],
        record_kind="customer",
        profile=PayloadProfile(id="mock_business_app", currency_default="USD"),
    )
    return payload_hash(payload)


def prepare_create(
    rpc: Rpc, task: str, stack: Stack, name: str, step: str = "step-9"
) -> tuple[str, str]:
    """Log in, fill the create-customer form, describe it; returns (button ref, approved hash)."""
    login_via_value_ref(rpc, task, stack)
    res = rpc.execute(task, {"type": "navigate", "url": stack.ui + "/app/customers/new"})
    res = rpc.execute(
        task, {"type": "fill", "target": ref_of(res["snapshot"], "input", "Name"), "text": name}
    )
    button = ref_of(res["snapshot"], "button", "Create customer")
    desc = rpc.post(f"/v1/contexts/{task}/describe_submit", {"ref": button})
    return button, approval_hash(task, button, desc, step)


# ------------------------------------------------------------------------------------------------


def test_bearer_auth_required(worker: ThreadedWorker) -> None:
    c = httpx.Client(base_url=worker.base)
    assert c.get("/v1/contexts").status_code == 401
    assert c.get("/v1/contexts", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.post("/v1/contexts", json={"task_id": "a", "profile_id": "b"}).status_code == 401
    assert c.get("/healthz").status_code == 200
    assert {m for m, _ in RPC_ROUTES} == {"POST", "DELETE", "GET"}
    assert len(RPC_ROUTES) >= 9


def test_tracer_flow_login_find_describe_execute(rpc: Rpc, task: str, stack: Stack) -> None:
    # find_customer pre-step is gated by the authenticated flag
    gated = rpc.post(
        f"/v1/contexts/{task}/find_records", {"kind": "customer", "name_normalized": "beta heating"}
    )
    assert gated["error_class"] == "unknown" and "authenticated" in gated["error_message"]

    login_via_value_ref(rpc, task, stack)

    beta = {"kind": "customer", "name_normalized": "beta heating"}
    assert rpc.post(f"/v1/contexts/{task}/find_records", beta) == {
        "count": 0,
        "matches": [],
        "redactions": [],
    }
    acme = rpc.post(
        f"/v1/contexts/{task}/find_records",
        {"kind": "customer", "name_normalized": "acme plumbing"},
    )
    assert acme["count"] == 1 and acme["matches"][0]["name"] == "Acme Plumbing"

    res = rpc.execute(task, {"type": "navigate", "url": stack.ui + "/app/customers/new"})
    assert res["status"] == "succeeded"
    res = rpc.execute(
        task,
        {
            "type": "fill",
            "target": ref_of(res["snapshot"], "input", "Name"),
            "text": "Beta Heating",
        },
    )
    snap = res["snapshot"]
    assert all(REF_RE.match(n["ref"]) for n in snap["nodes"] if "ref" in n)
    assert snap["snapshot_seq"] >= 1 and snap["untrusted_content"] is True
    # hidden inputs (csrf) never appear as nodes; the form has no hidden element in the snapshot
    assert not any("csrf" in str(n).lower() for n in snap["nodes"])
    button = ref_of(snap, "button", "Create customer")

    desc1 = rpc.post(f"/v1/contexts/{task}/describe_submit", {"ref": button})
    desc2 = rpc.post(f"/v1/contexts/{task}/describe_submit", {"ref": button})
    assert desc1 == desc2
    fields = {f["name"]: f for f in desc1["fields"]}
    assert fields["csrf_token"]["present"] is True and fields["csrf_token"]["value"] is None
    assert fields["csrf_token"]["hidden"] is True
    assert fields["name"]["value"] == "Beta Heating" and fields["name"]["label"] == "Name"
    assert fields["email"]["value"] == ""
    assert desc1["target"]["submits"] == {"method": "POST", "action_path": "/app/customers/new"}

    def payload_for(desc: dict[str, Any], step: str) -> str:
        return approval_hash(task, button, desc, step)

    good = payload_for(desc1, "step-9")
    assert payload_for(desc2, "step-9") == good  # describe_submit hash is stable

    wrong = "0" * 63 + "1"
    mismatch = rpc.execute(
        task, {"type": "click", "target": button}, expected_hash=wrong, step="step-9"
    )
    assert mismatch["status"] == "failed" and mismatch["error_class"] == "payload_mismatch"
    assert mismatch["payload_mismatch"]["observed_hash"] == good
    assert verify_count(stack, "Beta Heating")["count"] == 0  # nothing was created

    done = rpc.execute(task, {"type": "click", "target": button}, expected_hash=good, step="step-9")
    assert done["status"] == "succeeded", done
    effect = done["record_effect"]
    assert effect["kind"] == "customer" and effect["id"].isdigit()
    assert done["observed_url_path"] == f"/app/customers/{effect['id']}"
    created = verify_count(stack, "Beta Heating")
    assert created["count"] == 1 and created["matches"][0]["id"] == effect["id"]

    found = rpc.post(f"/v1/contexts/{task}/find_records", beta)
    assert found["count"] == 1 and found["matches"][0]["id"] == effect["id"]


def test_approved_create_still_works(rpc: Rpc, task: str, stack: Stack) -> None:
    button, good = prepare_create(rpc, task, stack, "Gamma Roofing")
    done = rpc.execute(task, {"type": "click", "target": button}, expected_hash=good, step="step-9")
    assert done["status"] == "succeeded" and done["record_effect"]["kind"] == "customer", done
    assert verify_count(stack, "Gamma Roofing")["count"] == 1


def test_form_action_swapped_after_describe_is_blocked(
    rpc: Rpc, worker: ThreadedWorker, task: str, stack: Stack
) -> None:
    button, good = prepare_create(rpc, task, stack, "Swap Action Co")
    ctx = worker.app.state.contexts.get(task)
    worker.run(
        lambda: ctx.page.evaluate(
            "() => { document.querySelector('form[action=\"/app/customers/new\"]')"
            ".setAttribute('action', '/app/customers/other'); }"
        )
    )
    res = rpc.execute(task, {"type": "click", "target": button}, expected_hash=good, step="step-9")
    assert res["status"] == "failed" and res["error_class"] == "payload_mismatch", res
    assert res["record_effect"] is None
    assert res["payload_mismatch"]["observed_hash"] != good
    assert "unarmed_write" in ctx.guard.blocked
    assert verify_count(stack, "Swap Action Co")["count"] == 0


def test_extra_write_while_armed_is_blocked(
    rpc: Rpc, worker: ThreadedWorker, task: str, stack: Stack
) -> None:
    button, good = prepare_create(rpc, task, stack, "Extra Write Co")
    ctx = worker.app.state.contexts.get(task)
    worker.run(
        lambda: ctx.page.evaluate(
            """() => {
          const b = document.querySelector('form button[type=submit], form input[type=submit]');
          b.addEventListener('click', (e) => {
            e.preventDefault();
            fetch('/app/login', {method: 'POST', body: 'x=1',
              headers: {'content-type': 'application/x-www-form-urlencoded'}}).catch(() => {});
          });
        }"""
        )
    )
    res = rpc.execute(task, {"type": "click", "target": button}, expected_hash=good, step="step-9")
    assert res["status"] == "failed" and res["error_class"] == "payload_mismatch", res
    assert res["record_effect"] is None
    assert "unarmed_write" in ctx.guard.blocked
    assert verify_count(stack, "Extra Write Co")["count"] == 0


def test_credential_misuse_and_stale_refs_are_refused(rpc: Rpc, task: str, stack: Stack) -> None:
    res = rpc.execute(task, {"type": "navigate", "url": stack.ui + "/app/login"})
    snap = res["snapshot"]
    user = ref_of(snap, "input", "Username")
    blocked = rpc.execute(task, {"type": "fill", "target": user, "text": "plain"})
    assert blocked["status"] == "blocked" and blocked["snapshot"] is None
    unknown = rpc.execute(task, {"type": "fill", "target": user, "value_ref": "no_such_secret"})
    assert unknown["status"] == "blocked"
    stale = rpc.execute(task, {"type": "click", "target": "s999e1"})
    assert stale["status"] == "failed" and stale["error_class"] == "element_not_found"


def test_login_rpc_sets_authenticated_and_sanitizer_drops_hidden(
    rpc: Rpc, worker: ThreadedWorker, task: str, stack: Stack
) -> None:
    login = rpc.post(f"/v1/contexts/{task}/login")
    assert login["authenticated"] is True
    assert (
        rpc.post(
            f"/v1/contexts/{task}/find_records",
            {"kind": "customer", "name_normalized": "acme plumbing"},
        )["count"]
        == 1
    )

    res = rpc.execute(task, {"type": "navigate", "url": stack.ui + "/app/customers/new"})
    assert res["status"] == "succeeded"
    ctx = worker.app.state.contexts.get(task)
    port = stack.ui_port
    worker.run(
        lambda: ctx.page.evaluate(
            """(port) => {
          const d = document.createElement('div');
          d.innerHTML = `
            <p style="display:none">HIDDEN-DISPLAY</p>
            <p hidden>HIDDEN-ATTR</p>
            <p aria-hidden="true">HIDDEN-ARIA</p>
            <p style="opacity:0">HIDDEN-OPACITY</p>
            <p style="position:absolute;left:-99999px">HIDDEN-OFFSCREEN</p>
            <p>VISIBLE-MARKER <span title="HIDDEN-TITLE" data-x="HIDDEN-DATA">shown</span></p>
            <input type="text" name="sneaky" style="display:none" value="HIDDEN-INPUT">
            <a href="http://localhost:${port}/app/">DECOY-OFFORIGIN</a>
            <a href="/outside/page">DECOY-OUTSIDE-PREFIX</a>
            <a href="/app/customers">GOOD-LINK</a>
            <script>window.HIDDEN_SCRIPT = 1</script>`;
          document.body.appendChild(d);
        }""",
            port,
        )
    )
    snap = snapshot_of(rpc, task)
    text = str(snap)
    for forbidden in ("HIDDEN-", "DECOY-", "sneaky"):
        assert forbidden not in text, forbidden
    assert "VISIBLE-MARKER" in text and "GOOD-LINK" in text
    assert snap["page"]["path"] == "/app/customers/new"
    # contexts are listed, keepalive works, an unknown context 404s
    assert any(c["task_id"] == task for c in rpc.call("GET", "/v1/contexts").json())
    assert rpc.call("POST", f"/v1/contexts/{task}/keepalive").status_code == 204
    assert rpc.call("POST", "/v1/contexts/nope/keepalive").status_code == 404


def test_off_origin_requests_are_blocked(
    rpc: Rpc, worker: ThreadedWorker, task: str, stack: Stack
) -> None:
    off = rpc.execute(task, {"type": "navigate", "url": "http://example.org/"})
    assert off["status"] == "blocked" and off["error_class"] == "navigation_blocked"
    outside = rpc.execute(task, {"type": "navigate", "url": stack.ui + "/outside/"})
    assert outside["status"] == "blocked"
    other_host = rpc.execute(
        task, {"type": "navigate", "url": f"http://localhost:{stack.ui_port}/app/"}
    )
    assert other_host["status"] == "blocked"

    assert (
        rpc.execute(task, {"type": "navigate", "url": stack.ui + "/app/login"})["status"]
        == "succeeded"
    )
    ctx = worker.app.state.contexts.get(task)
    outcome = worker.run(
        lambda: ctx.page.evaluate(
            "(u) => fetch(u, {mode: 'no-cors'}).then(() => 'reached', () => 'blocked')",
            f"http://localhost:{stack.ui_port}/app/login",
        )
    )
    assert outcome == "blocked"
    assert "origin_not_allowed" in ctx.guard.blocked


def test_delete_is_idempotent_and_create_is_exclusive_per_profile(rpc: Rpc) -> None:
    assert rpc.call("DELETE", "/v1/contexts/never-existed").status_code == 204
    rpc.post("/v1/contexts", {"task_id": "excl-a", "profile_id": "mock_business_app"})
    try:
        r = rpc.call(
            "POST", "/v1/contexts", {"task_id": "excl-b", "profile_id": "mock_business_app"}
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "context_busy"
        bad = rpc.call(
            "POST", "/v1/contexts", {"task_id": "excl-c", "profile_id": "unknown_profile"}
        )
        assert bad.status_code == 404
    finally:
        assert rpc.call("DELETE", "/v1/contexts/excl-a").status_code == 204
        assert rpc.call("DELETE", "/v1/contexts/excl-a").status_code == 204


def test_canary_credentials_never_appear_in_any_response(rpc: Rpc) -> None:
    assert rpc.bodies, "earlier tests must have produced responses"
    joined = "\n".join(rpc.bodies)
    import base64
    from urllib.parse import quote

    for needle in (
        SEED_PASSWORD,
        quote(SEED_PASSWORD, safe=""),
        base64.b64encode(SEED_PASSWORD.encode()).decode(),
    ):
        assert needle not in joined
    assert SEED_USER not in joined  # the username is masked wherever the page reflects it


# --- pure checks that need no stack ------------------------------------------------------------


@pytest.mark.unit
def test_masker_min_length_and_word_boundaries() -> None:
    m = Masker(["abcd-secret", "xy"])
    assert m.mask_text("a abcd-secret b") == "a [REDACTED] b"
    assert m.mask_text("q=abcd%2Dsecret") == "q=abcd%2Dsecret"  # not an encoded form of the value
    assert m.mask_text("x=abcd-secret&y") == "x=[REDACTED]&y"
    assert m.mask_text("xy and xyz") == "[REDACTED] and xyz"  # short value: whole words only
    assert Masker(["p@ss w0rd!"]).mask_text("p%40ss+w0rd%21") == "[REDACTED]"
    assert Masker().mask_text("key sk-" + "a" * 24) == "key [REDACTED]"


@pytest.mark.unit
def test_response_encoder_masks_every_string_at_every_depth() -> None:
    m = Masker(["CANARY-12345"])
    out = encode_response(
        {
            "a": "x CANARY-12345",
            "b": [{"c": ["CANARY-12345"]}],
            "CANARY-12345": 1,
            "redactions": [],
            "n": 3,
        },
        m,
    )
    assert "CANARY-12345" not in str(out)
    assert out["redactions"] and out["redactions"][0]["kind"] == "worker_secret"


@pytest.mark.unit
def test_launch_options_never_enable_tracing_and_env_is_scrubbed() -> None:
    env = {
        "DEBUG": "pw:*",
        "PWDEBUG": "1",
        "PLAYWRIGHT_TRACE": "1",
        "PW_TEST": "1",
        "PLAYWRIGHT_BROWSERS_PATH": "/x",
        "PATH": "/bin",
    }
    assert scrub_environment(env) == {"PLAYWRIGHT_BROWSERS_PATH": "/x", "PATH": "/bin"}
    opts = build_launch_options({"mock-app"}, env=env)
    assert "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE mock-app" in opts["args"]
    assert opts["traces_dir"] is None and "DEBUG" not in opts["env"]
    assert not any(k in opts for k in ("record_har_path", "record_video_dir"))


@pytest.mark.unit
async def test_armed_guard_aborts_a_request_whose_body_differs() -> None:
    class Req:
        url = "http://h/app/customers/new"
        method = "POST"
        headers = {"content-type": "application/x-www-form-urlencoded"}
        post_data = "name=Evil"

        def is_navigation_request(self) -> bool:
            return True

    class Route:
        action = ""

        async def abort(self, _: str) -> None:
            self.action = "abort"

        async def continue_(self) -> None:
            self.action = "continue"

    from browserpilot.domain.allowlist import Allowlist

    guard = NetworkGuard(Allowlist.build("http://h", ["/app/"]))
    guard.arm(ArmedSubmit("/app/customers/new", "POST", "a" * 64, lambda pairs: "b" * 64))
    route = Route()
    await guard._handle(route, Req())  # type: ignore[arg-type]
    assert route.action == "abort" and guard.armed and guard.armed.mismatch_hash == "b" * 64
    guard.arm(ArmedSubmit("/app/customers/new", "POST", "c" * 64, lambda pairs: "c" * 64))
    route = Route()
    await guard._handle(route, Req())  # type: ignore[arg-type]
    assert route.action == "continue"


@pytest.mark.unit
async def test_armed_guard_aborts_unarmed_writes_but_allows_reads() -> None:
    from browserpilot.domain.allowlist import Allowlist

    class Req:
        def __init__(self, method: str, path: str) -> None:
            self.url = "http://h" + path
            self.method = method
            self.headers: dict[str, str] = {}
            self.post_data = ""

        def is_navigation_request(self) -> bool:
            return False

    class Route:
        action = ""

        async def abort(self, _: str) -> None:
            self.action = "abort"

        async def continue_(self) -> None:
            self.action = "continue"

    guard = NetworkGuard(Allowlist.build("http://h", ["/app/"]))
    armed = ArmedSubmit("/app/customers/new", "POST", "a" * 64, lambda pairs: "a" * 64)
    guard.arm(armed)
    for method, expect in (
        ("GET", "continue"),
        ("HEAD", "continue"),
        ("POST", "abort"),
        ("PUT", "abort"),
        ("DELETE", "abort"),
    ):
        route = Route()
        await guard._handle(route, Req(method, "/app/other"))  # type: ignore[arg-type]
        assert route.action == expect, method
    assert armed.unarmed_write and "unarmed_write" in guard.blocked and not armed.matched

# ruff: noqa: E501
"""Credential separation across the three service identities (TC-I.08 — members TC-7.18, TC-16.15).

Every secret belongs to exactly one hop: the mock-app password to the worker's browser session, the
verifier bearer key to mock-verify, the RPC token to the orchestrator→worker call. Every cross-attempt is
refused (TC-7.18), and no service's environment or persisted model context can see another service's
secret (TC-16.15). Network placement (probes also in TC-S.20) is the first line; the app layers refuse
even the attempts that can arrive.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from mock_app.ui import SESSION_COOKIE

from tests.fixtures.plugins.base import Stack
from tests.fixtures.plugins.mock_app import MockApi, csrf_from

pytestmark = pytest.mark.sec

_MOCK_VERIFY_URL = "http://mock-verify:8082"


def _verify_probe(stack: Stack, bearer: str) -> tuple[int, str]:
    """GET /verify/v1/customers from INSIDE the verifier container with an arbitrary bearer token."""
    code = (
        "import json,os,httpx;"
        "r=httpx.get(os.environ['U']+'/verify/v1/customers?name=Beta%20Heating',headers={'Authorization':'Bearer '+os.environ['K']},timeout=15);"
        "print(json.dumps({'s':r.status_code,'b':r.text[:300]}))"
    )
    proc = stack.run(
        "exec", "-T", "-e", f"U={_MOCK_VERIFY_URL}", "-e", f"K={bearer}", "verifier", "python", "-c", code
    )
    out: dict[str, Any] = json.loads(proc.stdout.strip().splitlines()[-1])
    return int(out["s"]), str(out["b"])


@pytest.mark.tc("TC-7.18", "TC-16.15", "TC-I.08")
def test_verifier_key_is_not_a_mock_app_login(stack: Stack, mock_api: MockApi, net):  # noqa: ANN001
    # first line: the verifier cannot even open the mock UI's port
    assert not net.tcp_connect("verifier", "mock-app", 8081, timeout=2.0), "verifier must not reach mock-app"
    # at the app layer (host-published edge) the verifier key is just a wrong password
    with httpx.Client(base_url=mock_api.base, follow_redirects=False, timeout=30) as ui:
        token = csrf_from(ui.get("/app/login").text)
        r = ui.post(
            "/app/login",
            data={
                "username": stack.env["MOCK_APP_WORKER_USERNAME"],
                "password": stack.env["BP_VERIFIER_API_KEY"],
                "csrf_token": token,
            },
        )
        assert r.status_code == 200, "mock-app login answers failures with 200 + text, never 401"
        assert SESSION_COOKIE not in r.cookies
        assert "Invalid username or password" in r.text
        # positive control: the real worker credentials DO mint a session (so the denial above is a credential fact)
        token2 = csrf_from(ui.get("/app/login").text)
        ok = ui.post(
            "/app/login",
            data={
                "username": stack.env["MOCK_APP_WORKER_USERNAME"],
                "password": stack.env["MOCK_APP_WORKER_PASSWORD"],
                "csrf_token": token2,
            },
        )
        assert ok.status_code == 302 and SESSION_COOKIE in ok.cookies, (ok.status_code, dict(ok.cookies))


@pytest.mark.tc("TC-7.18", "TC-I.08")
def test_worker_credentials_are_rejected_by_the_verification_api(stack: Stack, mock_verify, net):  # noqa: ANN001
    for bearer in (stack.env["BP_WORKER_RPC_TOKEN"], stack.env["MOCK_APP_WORKER_PASSWORD"]):
        status, body = _verify_probe(stack, bearer)
        assert status == 401, (status, body[:160])
        assert "invalid_api_key" in body
    # the verifier's own key is accepted on the same path — the denial is credential-specific, not route-wide
    control = mock_verify("/verify/v1/customers?name=Beta%20Heating")
    assert control.status_code == 200, control.text[:200]
    # and the worker cannot reach the verification API at all
    assert not net.tcp_connect("browser-worker", "mock-verify", 8082, timeout=2.0)


@pytest.mark.tc("TC-16.15", "TC-I.08")
def test_verifier_credentials_are_absent_from_the_worker_env_and_model_context(stack: Stack, net, sqlx_factory):  # noqa: ANN001, E501
    secrets = [stack.env["BP_VERIFIER_API_KEY"], stack.env["POSTGRES_BP_VERIFIER_PASSWORD"]]
    # 1) the worker's resolved environment (compose config is what the container is started with)
    worker_env = net.service_config("browser-worker").get("environment") or {}
    flat = json.dumps(worker_env)
    for sec in secrets:
        assert sec not in flat, f"verifier secret {sec[:8]}... leaked into the worker environment"
    # 2) what the worker process actually holds at runtime
    proc = stack.run("exec", "-T", "browser-worker", "tr", "\\0", "\\n", "--", "/proc/1/environ", check=False)
    if proc.returncode == 0:
        for sec in secrets:
            assert sec not in proc.stdout
    # 3) everything the model has been shown (persisted redacted requests) — must hold no verifier secret
    orch = sqlx_factory("bp_orch")
    rows = orch("SELECT request_redacted::text AS t FROM model_calls")
    blob = "\n".join(str(r.get("t") or "") for r in rows)
    for sec in secrets:
        assert sec not in blob, "verifier credential appears in a persisted model request"

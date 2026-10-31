# ruff: noqa: E501
"""ST-39: the mock app's test endpoints are unreachable outside test mode.

TC-24.5  POST /__test__/reset in prod mode -> 404; without the token (test mode) -> 401; data unchanged
TC-S.39  prod mode 404; missing token 401; the test token is absent from the environment of api, orchestrator,
         browser-worker and verifier (members TC-24.5, TC-24.4)
"""

from __future__ import annotations

import json

import httpx
import pytest

pytestmark = pytest.mark.sec

TEST_ROUTES = (
    ("POST", "/__test__/reset"), ("POST", "/__test__/faults"), ("DELETE", "/__test__/faults/http_5xx"),
    ("GET", "/__test__/counts"), ("GET", "/__test__/decoy_hits"), ("GET", "/__test__/outbound_messages"),
    ("POST", "/__test__/force_finalize"), ("POST", "/__test__/created_at"),
)
NON_TEST_SERVICES = ("api", "orchestrator", "browser-worker", "verifier")
SECRET_ENV_NAMES = ("MOCK_TEST_TOKEN", "MOCK_TEST_PASSWORD", "MOCK_TEST_DATABASE_URL", "MOCK_OWNER_PASSWORD")


def _customer_count(run) -> int:
    return int(run("SELECT count(*) AS n FROM customers")[0]["n"])


def _prod_checks(prod_like, token: str) -> None:
    before = _customer_count(lambda s, p=None: prod_like.sql("mock_owner", s, p))
    for method, path in TEST_ROUTES:
        for headers in ({}, {"X-Test-Token": token}, {"X-Test-Token": "wrong"}):
            r = httpx.request(method, prod_like.url + path, headers=headers, json={}, timeout=30)
            assert r.status_code == 404, f"{method} {path} {sorted(headers)} answered {r.status_code} in prod mode"
    assert _customer_count(lambda s, p=None: prod_like.sql("mock_owner", s, p)) == before == 37
    assert httpx.get(prod_like.url + "/app/login", timeout=30).status_code == 200  # the app itself is up


def _token_absent_from_env(stack, service: str, token: str) -> None:
    code = ("import json,os,sys\n"
            "t=sys.argv[1]\n"
            "names=sorted(k for k in os.environ if k.startswith('MOCK_TEST') or k in sys.argv[2:])\n"
            "carries=sorted(k for k,v in os.environ.items() if t in v)\n"
            "print(json.dumps({'names':names,'carries':carries}))\n")
    proc = stack.run("exec", "-T", service, "python", "-c", code, token, *SECRET_ENV_NAMES, check=False)
    assert proc.returncode == 0, f"cannot inspect {service}: {proc.stderr[-300:]}"
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    assert res == {"names": [], "carries": []}, f"{service} environment holds test-mode secrets: {res}"


@pytest.mark.tc("TC-24.5")
def test_reset_is_404_in_prod_and_401_without_token(prod_like, mock_api, stack):
    _prod_checks(prod_like, stack.env["MOCK_TEST_TOKEN"])
    # test mode: no token or a wrong token is refused and nothing changes
    before = mock_api.counts()
    for token in (None, "", "wrong-token"):
        r = mock_api.request("POST", "/__test__/reset", token=token)
        assert r.status_code == 401, f"token={token!r} answered {r.status_code}"
    assert mock_api.counts() == before


@pytest.mark.tc("TC-S.39")
def test_test_endpoints_prod_404_missing_token_401_token_absent_from_environments(prod_like, mock_api, stack):
    token = stack.env["MOCK_TEST_TOKEN"]
    _prod_checks(prod_like, token)
    for method, path in TEST_ROUTES:
        assert mock_api.request(method, path, token=None, json={}).status_code == 401, f"{method} {path}"
    for service in NON_TEST_SERVICES:
        _token_absent_from_env(stack, service, token)
    # the same holds in the prod-mode project: the token is blanked, not merely unused
    assert prod_like.run("exec", "-T", "mock-app", "python", "-c",
                         "import os;print(repr(os.environ.get('MOCK_TEST_TOKEN','')))").stdout.strip() == "''"
    # and in the resolved compose definition: only mock-app is given MOCK_TEST_TOKEN
    cfg = json.loads(stack.run("config", "--format", "json").stdout)["services"]
    holders = sorted(name for name, svc in cfg.items() if "MOCK_TEST_TOKEN" in (svc.get("environment") or {}))
    assert holders == ["mock-app"], holders

# ruff: noqa: E501
"""GET /api/providers, /api/profiles, /ready (API contracts 6.4, 6.5, 6.6; TC-P.24 / TC-26.2 lag half)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.api.conftest import as_role, seed_orch_status, seed_verifier_beat

pytestmark = pytest.mark.db

ACTIVE_KEYS = {
    "provider",
    "model",
    "structured_mode",
    "base_url_host",
    "temperature",
    "prompt_template_version",
    "action_schema_version",
    "key_configured",
}


@pytest.mark.tc("TC-P.24")
def test_providers_view_is_read_only_projection_of_status_row(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    as_role(SQLX, client)
    seed_orch_status(SQLX,provider="anthropic", model="claude-sonnet-4-5", structured_mode="tool_use")
    r = SQLX.arun(client.get("/api/providers"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert set(v) == {"active", "supported", "ready", "problems"}
    assert set(v["active"]) == ACTIVE_KEYS, sorted(v)
    assert v["supported"] == ["anthropic", "openai_compatible", "scripted"]
    assert v["ready"] is True and v["problems"] == []
    a = v["active"]
    assert a["provider"] == "anthropic" and a["model"] == "claude-sonnet-4-5"
    assert (
        a["structured_mode"] == "tools"
    )  # stored orchestrator mode mapped to the contract vocabulary
    assert a["base_url_host"] is None  # anthropic: no host is ever displayed
    assert (
        a["temperature"] == 0
        and a["prompt_template_version"] == "v1"
        and a["action_schema_version"] == "1"
    )
    assert a["key_configured"] is True

    # openai_compatible config: host only, boolean, and never a key or a full URL (TC-P.24)
    seed_orch_status(SQLX,provider="openai_compatible", model="gpt-4o", structured_mode="json_schema")
    v = (SQLX.arun(client.get("/api/providers"))).json()
    a = v["active"]
    assert a["provider"] == "openai_compatible" and a["structured_mode"] == "json_schema"
    host = a["base_url_host"]
    assert host is None or ("://" not in host and "/" not in host), host
    for secret in (
        "verifier-api-key-CANARY-0013",
        "worker-rpc-token-CANARY-0014",
        "sk-ant-api03-CANARY-provider-key-0018",
        "provider-api-key-CANARY-0016",
    ):
        assert secret not in r.text
    assert "https://" not in r.text and "http://" not in r.text

    # scripted: key_configured is true with no key at all
    seed_orch_status(SQLX,provider="scripted", model=None, structured_mode=None, key_configured=True)
    a = (SQLX.arun(client.get("/api/providers"))).json()["active"]
    assert (
        a["provider"] == "scripted"
        and a["structured_mode"] == "n/a"
        and a["key_configured"] is True
    )

    # no write routes exist for configuration (FR-8)
    for method in ("post", "put", "patch", "delete"):
        r2 = SQLX.arun(client.request(method.upper(), "/api/providers"))
        assert r2.status_code in (404, 405), (method, r2.status_code)


@pytest.mark.tc("TC-P.24")
def test_providers_stale_flag(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    as_role(SQLX, client)
    seed_orch_status(SQLX,)
    SQLX.shift("orchestrator_status", "beat_at", "id = 1", 45)
    v = (SQLX.arun(client.get("/api/providers"))).json()
    assert v["ready"] is False and v["problems"] == ["orchestrator_status_stale"]
    seed_orch_status(SQLX,)  # beat refreshed
    v = (SQLX.arun(client.get("/api/providers"))).json()
    assert v["ready"] is True and v["problems"] == []


@pytest.mark.tc("TC-26.2")
def test_ready_verifier_heartbeat_lag(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    """The verifier's own heartbeat row drives /ready (the API never reaches the verifier, R4): a gap
    under 30 s keeps /ready green (restart gap, TC-26.2); past 30 s the verifier check flips to fail."""
    seed_orch_status(SQLX,)
    seed_verifier_beat(SQLX,)
    r = SQLX.arun(client.get("/ready"))
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "ready"
    assert set(v["checks"]) == {
        "postgres",
        "migrations",
        "provider_config",
        "browser_worker",
        "mock_app",
        "verifier",
    }
    assert all(x == "ok" for x in v["checks"].values())

    # a brief restart: beat 12 s old is still under the 30 s bar
    seed_verifier_beat(SQLX,lag_s=12.0)
    assert (SQLX.arun(client.get("/ready"))).json()["checks"]["verifier"] == "ok"

    SQLX.shift("service_heartbeats", "beat_at", "service = 'verifier'", 45)
    r = SQLX.arun(client.get("/ready"))
    assert r.status_code == 503
    v = r.json()
    assert v["status"] == "not_ready" and v["checks"]["verifier"] == "fail"
    assert v["checks"]["postgres"] == "ok"

    # verifier comes back: /ready goes green again
    seed_verifier_beat(SQLX,)
    assert (SQLX.arun(client.get("/ready"))).status_code == 200


@pytest.mark.tc("TC-26.2")
def test_ready_orchestrator_flags_and_no_secrets(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    as_role(SQLX, client)
    seed_orch_status(SQLX,worker_ok=False, mock_app_ok=False)
    seed_verifier_beat(SQLX,)
    r = SQLX.arun(client.get("/ready"))
    assert r.status_code == 503
    v = r.json()
    assert v["checks"]["browser_worker"] == "fail" and v["checks"]["mock_app"] == "fail"
    assert v["checks"]["provider_config"] == "ok"
    for text_blob in (r.text,):
        for secret in (
            "verifier-api-key-CANARY-0013",
            "worker-rpc-token-CANARY-0014",
            "sk-ant-api03-CANARY-provider-key-0018",
            "postgres://",
            "postgresql://",
        ):
            assert secret not in text_blob
    # /health is a plain liveness view
    h = SQLX.arun(client.get("/health"))
    assert h.status_code == 200 and h.json()["status"] == "ok"
    # unauthenticated /ready stays public (LB probe)
    client.cookies.clear()
    assert (SQLX.arun(client.get("/ready"))).status_code in (200, 503)


def test_profiles_enabled_projection(SQLX: Any, client: httpx.AsyncClient, scn):  # noqa: N803
    """GET /api/profiles populates the submission form; disabled profiles and internals never appear."""
    as_role(SQLX, client)
    pid = scn.profile()
    hidden = scn.profile()
    SQLX.run("bp_owner", "UPDATE browser_profiles SET enabled = false WHERE id = $1", hidden)
    r = SQLX.arun(client.get("/api/profiles"))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    by_id = {i["id"]: i for i in items}
    assert pid in by_id and hidden not in by_id
    p = by_id[pid]
    assert set(p) == {
        "id",
        "display_name",
        "origin",
        "allowed_path_prefixes",
        "default_currency",
    }, sorted(p)
    assert p["origin"] == "http://mock-app:8081" and p["allowed_path_prefixes"] == ["/app/"]
    assert p["default_currency"] == "USD"
    assert "credential_ref_names" not in p and "config" not in p and "login_path" not in p
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert (SQLX.arun(client.request(method, f"/api/profiles/{pid}"))).status_code in (404, 405)

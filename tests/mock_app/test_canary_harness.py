# ruff: noqa: E501
"""Self-tests of the CAN scan harness (no `tc` tag; TC-L.1 itself is owned by S7c).

A canary planted in each channel S4 can produce itself is detected; a clean run passes; the model-request adapter fed
synthetic raw bytes detects every encoding. The first group needs no stack (unit), the second runs against it (int).
"""

from __future__ import annotations

import base64
import html
import os
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest

from tests.fixtures.plugins.base import ENV_FILE, ROOT, _env_file
from tests.fixtures.plugins.canaries import (
    ApiResponseChannel,
    BytesChannel,
    Canary,
    ComposeConfigChannel,
    ContainerLogsChannel,
    DbDumpChannel,
    ImageHistoryChannel,
    ModelRequestBytesChannel,
    TableChannel,
    TapChannel,
    WorkerFilesystemChannel,
    assert_no_canary,
    find_canaries,
    load_canaries,
    model_calls_channel,
    plant_row,
    snapshots_channel,
    stack_channels,
    task_steps_channel,
    unplant,
)

SPECIAL = Canary("special", "Pa&ss<w>\"rd'1 x/y+z")  # every encoding differs from the plain form


# ------------------------------------------------------------------------------------------------ unit
@pytest.mark.unit
def test_canary_file_matches_compose_test_env():
    env = _env_file()
    canaries = load_canaries()
    by_env = [c for c in canaries if c.env]
    assert {c.env for c in by_env} >= {"MOCK_APP_WORKER_USERNAME", "MOCK_APP_WORKER_PASSWORD", "BP_VERIFIER_API_KEY",
                                       "BP_ORCH_ANTHROPIC_API_KEY", "BP_WORKER_RPC_TOKEN", "MOCK_TEST_TOKEN"}
    for c in by_env:
        assert env[c.env] == c.value, f"canaries.json and compose-test.env disagree on {c.env}"  # type: ignore[index]
    assert {c.name for c in canaries} >= {"planted_cookie", "storage_state_marker", "api_key_sk", "aws_access_key", "jwt", "bearer_header"}
    assert ENV_FILE.is_file()


@pytest.mark.unit
@pytest.mark.parametrize("label,encode", [
    ("plain", lambda v: v.encode()),
    ("url", lambda v: quote(v, safe="").encode()),
    ("html", lambda v: html.escape(v, quote=True).encode()),
    ("base64", lambda v: base64.b64encode(v.encode())),
    ("base64url", lambda v: base64.urlsafe_b64encode(v.encode())),
])
@pytest.mark.parametrize("prefix", ["", "a", "ab", "abc", "key="])
def test_every_encoding_is_detected_at_every_alignment(label, encode, prefix):
    blob = prefix.encode() + encode(SPECIAL.value) + b" trailing"
    if label.startswith("base64"):  # base64 of the whole `prefix+value` string, as when a secret is embedded in a blob
        enc = base64.b64encode if label == "base64" else base64.urlsafe_b64encode
        blob = enc((prefix + SPECIAL.value + " trailing").encode())
    hits = find_canaries([BytesChannel("synthetic", blob)], [SPECIAL])
    assert hits, f"{label} with prefix {prefix!r} not detected"


@pytest.mark.unit
def test_clean_bytes_pass_and_message_never_echoes_the_secret():
    assert_no_canary([BytesChannel("clean", b"nothing to see here"), BytesChannel("empty", b"")], [SPECIAL])
    with pytest.raises(AssertionError) as exc:
        assert_no_canary([BytesChannel("logs:api", b"x " + quote(SPECIAL.value, safe="").encode())], [SPECIAL])
    msg = str(exc.value)
    assert "logs:api" in msg and "special" in msg and "url" in msg and SPECIAL.value not in msg


@pytest.mark.unit
def test_model_request_adapter_consumes_raw_bytes_in_every_encoding():
    value = SPECIAL.value
    request_bytes = {
        # Built without json.dumps on purpose: SPECIAL contains a literal quote that JSON
        # escaping would hide from the plain (undecoded) form. The channel scans raw bytes.
        "plain": b'{"messages":[{"content":"password is ' + value.encode() + b'"}]}',
        "url": b"POST /v1/messages?k=" + quote(value, safe="").encode(),
        "base64": b'{"blob":"' + base64.b64encode(f"..{value}..".encode()) + b'"}',
        "html": f"<p>{html.escape(value)}</p>".encode(),
    }
    for label, raw in request_bytes.items():
        assert find_canaries([ModelRequestBytesChannel(lambda raw=raw: raw)], [SPECIAL]), label
        assert find_canaries([ModelRequestBytesChannel(lambda raw=raw: [b"x", raw, b"y"])], [SPECIAL]), label
    assert not find_canaries([ModelRequestBytesChannel(lambda: b'{"messages":[{"content":"[REDACTED]"}]}')], [SPECIAL])
    assert not find_canaries([ModelRequestBytesChannel(lambda: [])], [SPECIAL])


@pytest.mark.unit
def test_secret_shaped_strings_are_part_of_the_default_set():
    shaped = [c for c in load_canaries() if c.name in {"api_key_sk", "aws_access_key", "jwt", "bearer_header"}]
    assert len(shaped) == 4
    for c in shaped:
        hits = find_canaries([BytesChannel("x", f"data {c.value} end".encode())])
        assert any(c.name in line for line in hits), c.name
    assert not find_canaries([BytesChannel("x", b"sk-short AKIA nothing eyJ bearer")])


@pytest.mark.unit
def test_api_response_channel_reads_status_headers_and_body():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"X-Echo": SPECIAL.value.replace('"', "").replace("\n", "")}, content=b"body")

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://api.example.test")
    assert find_canaries([ApiResponseChannel(client, ["/health"])], [Canary("hdr", SPECIAL.value.replace('"', ""))])
    clean = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True})),
                         base_url="http://api.example.test")
    assert_no_canary([ApiResponseChannel(clean, ["/health", "/ready"])], [SPECIAL])


@pytest.mark.int
def test_compose_config_channel_detects_a_literal_secret_in_a_compose_file():
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "leaky.yml"
        f.write_text(f"services:\n  app:\n    image: alpine\n    environment:\n      API_KEY: {load_canaries()[0].value}\n")
        assert find_canaries([ComposeConfigChannel([f])])
        g = Path(d) / "ok.yml"
        g.write_text("services:\n  app:\n    image: alpine\n    environment:\n      API_KEY: ${API_KEY:?set it}\n")
        assert not find_canaries([ComposeConfigChannel([g])])


@pytest.mark.int
def test_image_history_channel_detects_a_secret_baked_into_a_layer():
    tag = f"bp-canary-selftest:{uuid.uuid4().hex[:8]}"
    secret = load_canaries()[1].value
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "Dockerfile").write_text(f"FROM scratch\nENV LEAKED={secret}\n")
        # the legacy builder records ENV commands verbatim in `image history --no-trunc`
        build = subprocess.run(["docker", "build", "-q", "-t", tag, d], capture_output=True, text=True,
                               env={**os.environ, "DOCKER_BUILDKIT": "0"})
        if build.returncode != 0:
            pytest.skip(f"docker build unavailable: {build.stderr[-200:]}")
    try:
        hits = find_canaries([ImageHistoryChannel([tag])])
        assert any("mock_app_password" in h for h in hits), hits
    finally:
        subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)


# ------------------------------------------------------------------------------------------------ int (stack)
@pytest.mark.int
def test_container_logs_channel_detects_a_canary_in_service_logs(mock_api, stack):
    canary = load_canaries()[5].value  # provider key
    r = mock_api.request("GET", f"/app/probe-{canary}", token=None)  # uvicorn access log records the path
    assert r.status_code in (302, 404)
    mock_logs = ContainerLogsChannel(stack, "mock-app")
    hits = find_canaries([mock_logs])
    assert any("provider_key" in h for h in hits), hits
    assert not find_canaries([ContainerLogsChannel(stack, "api")])


@pytest.mark.int
def test_db_dump_channel_detects_a_canary_in_the_mock_db_and_the_bp_db(stack, mock_api, mock_owner, sqlx):
    secret = load_canaries()[6].value  # planted cookie value
    mock_owner("INSERT INTO customers (name) VALUES (%s)", [secret])
    mock_dump = DbDumpChannel(stack, "mock-db", "mockapp")
    assert any("planted_cookie" in h for h in find_canaries([mock_dump]))
    mock_api.reset()
    assert not any("planted_cookie" in h for h in find_canaries([mock_dump]))
    # BrowserPilot DB: the profile display name is a plain text column
    owner = sqlx("owner")
    owner("UPDATE browser_profiles SET display_name = %s WHERE id = 'mock_business_app'", [secret])
    try:
        assert any("planted_cookie" in h for h in find_canaries([DbDumpChannel(stack, "postgres", "browserpilot")]))
    finally:
        owner("UPDATE browser_profiles SET display_name = 'Mock business app' WHERE id = 'mock_business_app'")
    assert not any("planted_cookie" in h for h in find_canaries([DbDumpChannel(stack, "postgres", "browserpilot")]))


@pytest.mark.int
@pytest.mark.parametrize("kind,factory", [("task_steps", task_steps_channel), ("model_calls", model_calls_channel),
                                          ("snapshots", snapshots_channel)])
def test_table_channels_detect_canaries_planted_in_real_rows(stack, sqlx, kind, factory):
    secret = load_canaries()[7].value  # storage-state marker
    owner = sqlx("owner")
    unplant(stack)
    assert not find_canaries([factory(owner)]), "empty table must be clean"
    plant_row(stack, kind, secret)
    hits = find_canaries([task_steps_channel(owner), model_calls_channel(owner), snapshots_channel(owner)])
    assert hits == [f"table:{kind}: canary 'storage_state_marker' found (plain)"], hits
    assert any("storage_state_marker" in h for h in find_canaries([DbDumpChannel(stack, "postgres", "browserpilot")]))
    unplant(stack)
    assert not find_canaries([factory(owner)]), "cleanup must remove the planted row"


@pytest.mark.int
def test_tap_channel_detects_a_canary_in_an_rpc_body_but_never_in_the_authorization_header(stack, tap):
    import httpx as _httpx

    token_canary = load_canaries()[3]  # worker RPC token: legitimately sent as the bearer token
    body_canary = load_canaries()[7]
    r = _httpx.post(tap.base + "/rpc/no-such-route", headers={"Authorization": f"Bearer {token_canary.value}"},
                    content=body_canary.value.encode(), timeout=30)
    assert r.status_code in (404, 405, 401, 422)
    # the orchestrator's background health probe also crosses the tap, so filter to this test's route
    recs = [x for x in tap.records() if x["path"] == "/rpc/no-such-route"]
    assert recs and {k.lower(): v for k, v in recs[-1]["request_headers"].items()}["authorization"] == "<redacted>"
    channel = TapChannel(tap)
    assert find_canaries([channel], [body_canary]) and not find_canaries([channel], [token_canary])


@pytest.mark.int
def test_worker_filesystem_channel_detects_a_planted_file(stack):
    secret = load_canaries()[2].value
    path = f"/tmp/canary-{uuid.uuid4().hex[:8]}.txt"
    stack.run("exec", "-T", "browser-worker", "python", "-c", f"open({path!r}, 'w').write({secret!r})")
    try:
        assert any("verifier_api_key" in h for h in find_canaries([WorkerFilesystemChannel(stack)]))
    finally:
        stack.run("exec", "-T", "browser-worker", "python", "-c", f"import os; os.remove({path!r})")
    assert not any("verifier_api_key" in h for h in find_canaries([WorkerFilesystemChannel(stack)]))


@pytest.mark.int
def test_compose_config_and_image_history_of_the_real_stack_are_clean(stack):
    assert_no_canary([ComposeConfigChannel([ROOT / "docker-compose.yml", ROOT / "docker-compose.test.yml"])])
    images = stack.run("config", "--images").stdout.split()
    built = [i for i in images if i.startswith(stack.project)]
    assert built, images
    assert_no_canary([ImageHistoryChannel(built)])


@pytest.mark.int
def test_api_response_channel_against_the_real_api_either_role(operator_client, auditor_client, anon_client):
    paths = ["/health", "/api/tasks", "/api/approvals", "/api/auth/session"]
    assert_no_canary([ApiResponseChannel(operator_client, paths), ApiResponseChannel(auditor_client, paths),
                      ApiResponseChannel(anon_client, ["/health"])])


@pytest.mark.int
def test_clean_run_of_every_stack_channel_passes(stack, sqlx, tap, operator_client):
    """No canary in logs, BrowserPilot DB, step/model/snapshot tables, worker filesystem, compose files or the TAP capture
    (the mock DB legitimately stores its own login user name, so it is not part of the BrowserPilot scan set)."""
    channels = stack_channels(stack, run_bp=sqlx("owner"), tap=tap,
                              services=("api", "orchestrator", "browser-worker", "verifier", "mock-verify", "tap"))
    channels = [c for c in channels if not (isinstance(c, DbDumpChannel) and c.service == "mock-db")]
    assert len(channels) >= 13
    unplant(stack)  # the DB must be free of the rows planted by the plant tests above
    operator_client.get("/api/tasks")
    assert_no_canary(channels)
    assert isinstance(channels[0], ContainerLogsChannel) and any(isinstance(c, TableChannel) for c in channels)

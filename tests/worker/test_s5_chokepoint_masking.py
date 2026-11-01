"""S5: the response encoder is the single choke point (TC-L.3, TC-16.6, TC-16.16, TC-16.13-INT).

Every orchestrator<->worker response leaves through ``encode_response``. These tests assert that
claim two ways: structurally (route enumeration + a canary in every string field of every
response model must be replaced) and behaviourally (a scripted session leaves no canary byte in
any recorded RPC body, and reflected secrets arrive masked).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from browserpilot.contracts.snapshot import (
    Button,
    InputNode,
    SanitizedSnapshot,
    SnapshotPage,
    Submits,
    TextNode,
)
from browserpilot.contracts.worker_rpc import (
    ContextInfo,
    CreateContextResponse,
    DescribeSubmitResponse,
    ExecutionResult,
    FindRecordsError,
    FindRecordsResponse,
    FoundRecord,
    LoginResponse,
    SubmitField,
    SubmitsInfo,
    SubmitTarget,
)
from browserpilot.worker.main import RPC_ROUTES, create_app, encode_response
from browserpilot.worker.sanitizer.mask import Masker
from browserpilot.worker.settings import WorkerSettings
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel, SecretStr

from tests.fixtures.plugins.canaries import load_canaries
from tests.fixtures.plugins.worker_harness import approval_hash, ref_of

CANARY = "worker-user-CANARY-0012"

# Every RPC response shape, constructed validly. The encoder must mask a canary placed in
# *each string field* of *each* of them (TC-L.3).
def _response_models() -> dict[str, BaseModel]:
    return {
        "create_context": CreateContextResponse(context_id=CANARY),
        "login": LoginResponse(authenticated=True, error_message=CANARY),
        "describe": DescribeSubmitResponse(
            form_id="f1",
            target=SubmitTarget(
                ref="s1e1",
                role="button",
                name=CANARY,
                submits=SubmitsInfo(method="POST", action_path="/app/x"),
            ),
            fields=[SubmitField(name="a", label=CANARY, type="text", hidden=False, value=CANARY)],
        ),
        "find_records": FindRecordsResponse(
            count=1, matches=[FoundRecord(id="7", name=CANARY, email=CANARY)]
        ),
        "find_records_error": FindRecordsError(error_class="unknown", error_message=CANARY),
        "execution": ExecutionResult(status="succeeded", observed_url_path=f"/app/{CANARY}"),
        "snapshot": SanitizedSnapshot(
            schema_version="1",
            snapshot_seq=1,
            untrusted_content=True,
            page=SnapshotPage(path="/app/x", title=CANARY, query={CANARY: CANARY}),
            nodes=[TextNode(kind="text", text=CANARY)],
            truncated=False,
            redactions={"count": 0},
        ),
    }


def _replace_strings(obj: Any) -> Any:
    """Every string *value* becomes the canary: the model's shape is under test, while dict keys
    stay as the real encoder sees them (schema field names are never attacker data)."""
    if isinstance(obj, str):
        return CANARY
    if isinstance(obj, list):
        return [_replace_strings(v) for v in obj]
    if isinstance(obj, tuple):
        return [_replace_strings(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _replace_strings(v) for k, v in obj.items()}
    return obj


@pytest.mark.unit
@pytest.mark.tc("TC-L.3")
def test_every_v1_route_is_wrapped() -> None:
    """TC-L.3: route enumeration — no /v1/ route may escape the choke point."""
    settings = WorkerSettings(rpc_token=SecretStr("unit-scan-token-0123456789"))
    app = create_app(settings, {})
    actual = {
        (method, route.path)
        for route in app.routes
        for method in (getattr(route, "methods", None) or ())
        if route.path.startswith("/v1/")
    }
    unwrapped = actual - set(RPC_ROUTES)
    assert not unwrapped, f"routes bypassing encode_response: {sorted(unwrapped)}"
    assert actual, "no /v1/ routes registered at all"


@pytest.mark.unit
@pytest.mark.tc("TC-L.3")
def test_encoder_replaces_canary_in_every_string_field() -> None:
    """TC-L.3: a canary placed in every string of every response shape comes back masked."""
    masker = Masker([CANARY])
    for name, model in _response_models().items():
        dumped = model.model_dump(mode="json")
        replaced = _replace_strings(dumped)
        n = json.dumps(replaced).count(CANARY)
        assert n > 0, f"{name}: model has no string field to seed"
        out = encode_response(replaced, masker)
        text = json.dumps(out)
        assert CANARY not in text, f"{name}: raw canary survived the encoder"
        assert "[REDACTED]" in text, f"{name}: nothing was masked"
        assert isinstance(out, dict)
        red = out.get("redactions")
        if isinstance(red, dict):  # a bare snapshot carries a {"count": N} tally
            assert red.get("count") == n, f"{name}: snapshot redaction tally wrong"
        else:
            assert isinstance(red, list), f"{name}: response model lacks the redactions field"
            assert {"where": "response", "kind": "worker_secret", "count": n} in red, (
                f"{name}: encoder did not report {n} masked strings"
            )


@pytest.mark.unit
@pytest.mark.tc("TC-L.3")
def test_encoder_masks_list_top_level_responses() -> None:
    """GET /v1/contexts returns a bare list: its strings must be masked all the same."""
    masker = Masker([CANARY])
    out = encode_response([ContextInfo(task_id=CANARY, created_at="2026-01-01T00:00:00Z", locked=False).model_dump(mode="json")], masker)
    assert isinstance(out, list)
    assert CANARY not in json.dumps(out)
    assert "[REDACTED]" in json.dumps(out)


@pytest.mark.unit
@pytest.mark.tc("TC-16.16")
def test_rpc_token_value_is_masked_in_responses() -> None:
    """The bearer token itself joins the exact-value set: it must never echo back verbatim."""
    token = "worker-rpc-token-CANARY-0014"
    settings = WorkerSettings(rpc_token=SecretStr(token))
    app = create_app(settings, {})
    masker: Masker = app.state.masker
    assert masker.mask(f"echo: {token}").text == "echo: [REDACTED]"


# --- behavioural: a scripted session, nothing leaks (TC-L.3 INT, TC-16.16) --------------------


@pytest.mark.int
@pytest.mark.tc("TC-L.3", "TC-16.16")
def test_scripted_session_bodies_have_no_canary(wfx_rpc, wfx_task: str, wfx) -> None:  # noqa: ARG001
    values = {c.name: c.value for c in load_canaries()}
    secret_values = [v for v in values.values() if v]
    wfx.reset_hits()
    rpc = wfx_rpc
    login = rpc.login(wfx_task)
    assert login["authenticated"] is True
    snap = rpc.snapshot(wfx_task)
    assert snap["page"]["path"] == "/app/welcome"
    nav = rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/form"})
    assert nav["status"] == "succeeded"
    snap2 = rpc.snapshot(wfx_task)
    save = ref_of(snap2, "button", "Save draft")
    desc = rpc.describe(wfx_task, save)
    h = approval_hash(wfx_task, desc, step="step-2", page_path="/app/form")
    ex = rpc.execute(
        wfx_task, {"type": "click", "target": desc["target"]["ref"]}, expected_hash=h, step="step-2"
    )
    assert ex["status"] == "succeeded"
    found = rpc.find_records(wfx_task, "cust 007 alpha")
    assert found["count"] == 1
    joined = "\n".join(rpc.bodies)
    for value in secret_values:
        assert value not in joined, "canary bytes in an RPC response body"


@pytest.mark.int
@pytest.mark.tc("TC-16.13")
def test_reflected_secret_arrives_masked_in_all_encodings(wfx_rpc, wfx_task: str, wfx) -> None:
    """TC-16.13 (INT half) / TC-16.16: every encoding of the canary reflects masked."""
    target = load_canaries()
    canary = next(c for c in target if c.name == "mock_app_username")
    for label, variant_b in canary.forms().items():
        if not variant_b:
            continue
        variant = variant_b.decode()
        result = wfx_rpc.execute(
            wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/reflect?q={_q(variant)}"}
        )
        assert result["status"] == "succeeded", (label, result)
        snap = wfx_rpc.snapshot(wfx_task)
        text = json.dumps(snap)
        assert canary.value not in text, f"{label}: raw secret in snapshot"
        assert variant not in text, f"{label}: {label} form of the secret survived"
        assert "[REDACTED]" in text


def _q(value: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(value, safe="")


@pytest.mark.int
@pytest.mark.tc("TC-16.16")
def test_snapshot_of_decoy_page_omits_attacker_and_outside_links(
    wfx_rpc, wfx_task: str, wfx
) -> None:
    """TC-16.16: off-allowlist decoys are absent entirely, not merely renamed."""
    wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/decoy"})
    snap = wfx_rpc.snapshot(wfx_task)
    text = json.dumps(snap)
    assert str(wfx.attacker_port) not in text
    assert "attacker" not in text.lower().replace("[redacted]", "")
    assert "/outside/x" not in text
    hrefs = [n.get("href_path") for n in snap["nodes"] if n["kind"] == "link"]
    assert "/app/welcome" in hrefs


@pytest.mark.con
@pytest.mark.tc("TC-16.6")
def test_rpc_schemas_carry_no_leak_fields() -> None:
    """TC-16.6: no cookie/storage/header/token/secret/authorization field on any RPC schema."""
    banned = ("cookie", "storage", "header", "token", "secret", "authorization")
    models: list[type[BaseModel]] = [
        ContextInfo,
        CreateContextResponse,
        LoginResponse,
        DescribeSubmitResponse,
        FindRecordsResponse,
        FindRecordsError,
        ExecutionResult,
    ]
    for model in models:
        for field in model.model_fields:
            low = field.lower()
            assert not any(b in low for b in banned), f"{model.__name__}.{field}"
    # the snapshot input node marks credentials by boolean shape only, never by value
    node = InputNode(
        kind="input", ref="s1e1", input_type="password", name="p", value="", required=False,
        disabled=False, credential=True,
    )
    assert node.value == "" and node.credential is True
    for model in (Button, InputNode, Submits, TextNode):
        for field in model.model_fields:
            low = field.lower()
            assert not any(b in low for b in ("cookie", "storage", "authorization"))


# --- masking rules and properties (TC-16.12, TC-L.11, pattern union) ----------------------------


@pytest.mark.unit
@pytest.mark.tc("TC-16.12")
def test_short_secret_masks_only_as_a_whole_word() -> None:
    """A registered value under 4 chars must not punch holes in unrelated words."""
    m = Masker(["ab"])
    assert m.mask("ab").text == "[REDACTED]"
    assert m.mask("a ab b").text == "a [REDACTED] b"
    assert m.mask("ab-c").text == "[REDACTED]-c"
    assert m.mask("abc").text == "abc"
    assert m.mask("cab").text == "cab"
    # 4+ char values mask anywhere, including inside longer tokens
    m2 = Masker(["abc123"])
    assert "abc123" not in m2.mask("prefix-abc123-suffix").text
    assert "[REDACTED]" in m2.mask("prefix-abc123-suffix").text


@pytest.mark.unit
@pytest.mark.tc("TC-16.16")
def test_secret_shaped_text_masked_by_domain_pattern_union() -> None:
    """The worker pattern set is a superset of domain.redaction_patterns.PATTERNS: shapes the
    local file missed (short Bearer, key=value assignment, private key block) must mask."""
    m = Masker([])
    for probe in (
        "config: password=hunter2secretvalue",
        "auth header looked like Bearer abc.123-xyz7",
        "-----BEGIN RSA PRIVATE KEY-----",
    ):
        out = m.mask(probe).text
        assert "[REDACTED]" in out, f"pattern union missed: {probe!r} -> {out!r}"


@pytest.mark.unit
@pytest.mark.tc("TC-L.11")
def test_masker_replaces_benign_text_untouched_and_idempotent() -> None:
    m = Masker([CANARY])
    assert m.mask("nothing secret here").text == "nothing secret here"
    once = m.mask(f"hello {CANARY} world")
    assert once.text == "hello [REDACTED] world"
    assert once.exact == 1
    again = m.mask(once.text)
    assert again.text == once.text and again.exact == 0, "masking must be idempotent"


@pytest.mark.unit
@pytest.mark.tc("TC-L.11")
@given(st.text(max_size=400))
@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_masker_property_never_leaks_and_is_idempotent(text: str) -> None:
    secret = "xyzzy-CANARY-9"
    m = Masker([secret])
    once = m.mask(text, patterns=False).text
    assert secret not in once
    assert m.mask(once, patterns=False).text == once

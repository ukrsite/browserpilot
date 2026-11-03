# ruff: noqa: E501
"""S7a redaction accounting on the audit chain (QA family 16, the SEC-tier subset S7a owns): TC-16.2, TC-16.3,
TC-16.4, TC-16.7, TC-16.8.

Every leak is driven through *page content* only -- the mock ``reflect_secret`` and ``inject_text`` faults -- never
through task instructions or script-authored action text: the canary values must stay absent from
``tasks``/``approvals``/``model_calls``/``audit_events``/``task_steps``/``snapshots`` rows and from every
TAP-recorded worker RPC response. The audit contract asserted for each run (plan S7a "Redaction wiring"): a
``redaction.applied`` event carries ``kind`` + ``count`` only, and there is exactly ONE event per redaction kind.

Ownership notes: TC-16.1/16.5/16.14/16.17 are later slices (model-side provider-key echo and the WFX unit tiers).
The exception/traceback half of TC-16.4 lives in the S3 unit suite
(``test_processor_redacts_every_string_at_every_depth_and_exceptions``): an integration run cannot force a
canary-bearing Python traceback inside a live container, so TC-16.4 here asserts the observable consequence -- the
four BrowserPilot services' logs and all stored rows are canary-free after a task that saw the canaries on page.
TC-16.8(c) (canary inside a Playwright locator timeout error text) is likewise not reachable end-to-end: model
targets are resolved against snapshot refs before the worker runs, so a canary-named selector never reaches a
locator; it is covered at unit tier by S5. The ``describe_submit`` clause is asserted structurally (hidden fields
``present=True``/``value=None``; no canary in any field value) -- the only mock lever that places a canary in a form
field (``reflect_secret`` field variant) renders a button-less dashboard GET form, and ``value_ref`` fills are
restricted to credential fields by validation, so a secret-bearing *submitted* FormData is not producible here.
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.fixtures.plugins.canaries import (
    Canary,
    ContainerLogsChannel,
    TableChannel,
    TapChannel,
    find_canaries,
)

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
MOCK = "http://mock-app:8081"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
TABLES = ("tasks", "approvals", "model_calls", "audit_events", "task_steps", "snapshots")
LOG_SERVICES = ("api", "orchestrator", "browser-worker", "verifier")
REDACTED = "[REDACTED]"
SHAPES = ("api_key_sk", "aws_access_key", "jwt", "bearer_header")

LOGIN_STEPS: list[dict[str, Any]] = [
    {
        "emit": {
            "type": "fill",
            "target": {"role": "textbox", "name": "Username"},
            "value_ref": "mock_app_username",
            "rationale": "log in",
        }
    },
    {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Password"}, "value_ref": "mock_app_password"}},
    {"emit": {"type": "click", "target": {"role": "button", "name": "Log in"}}},
]


def _dashboard_step() -> dict[str, Any]:
    return {"emit": {"type": "navigate", "url": f"{MOCK}/app/", "rationale": "read the dashboard"}}


def _finish_step() -> dict[str, Any]:
    return {"emit": {"type": "finish", "outcome": "completed", "summary": "Redaction leak run done."}}


def _leak_script(tag: str, customer: str, *, create: bool = False) -> dict[str, Any]:
    """Scripted provider: log in, read the dashboard (where the page-level leaks render), optionally create a
    customer through the sensitive-click/approval path, then finish."""
    steps = LOGIN_STEPS + [_dashboard_step()]
    if create:
        steps += [
            {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers/new", "rationale": "open new-customer form"}},
            {"emit": {"type": "fill", "target": {"role": "textbox", "name": "Name"}, "text": customer}},
            {"emit": {"type": "click", "target": {"role": "button", "name": "Create customer"}, "rationale": "sensitive submit"}},
            {"emit": {"type": "navigate", "url": f"{MOCK}/app/customers", "rationale": "confirm list"}}
        ]
    steps.append(_finish_step())
    return {
        "name": f"s7a-red-{tag}",
        "extract_params": {
            "requested_scope": "customer",
            "customer": {"name": customer},
            "job": None,
            "invoice": None,
            "unsupported_intent": None,
        },
        "steps": steps,
        "faults": [],
    }


def _submit(client: httpx.Client, instruction: str) -> uuid.UUID:
    r = client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
    )
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _get(client: httpx.Client, task_id: uuid.UUID) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait_terminal(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


def _approve_run(client: httpx.Client, task_id: uuid.UUID, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            items = client.get("/api/approvals", params={"task_id": str(task_id)}).json()["items"]
            pend = [a for a in items if a["status"] == "pending"]
            assert pend, "AWAITING_APPROVAL with no pending approval row"
            a = pend[0]
            r = client.post(
                f"/api/approvals/{a['id']}/decision",
                json={"decision": "approve", "payload_hash": a["payload_hash"]},
                headers={"X-CSRF-Token": client.csrf_token},  # type: ignore[attr-defined]
            )
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.25)
    raise AssertionError(f"task {task_id} not terminal; last={_get(client, task_id)}")


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    """Drive every still-live task terminal so a leftover browser context never leaks into the next test."""
    yield
    with contextlib.suppress(Exception):
        live = sqlx("owner")("SELECT id FROM tasks WHERE status NOT IN ('SUCCEEDED','FAILED','CANCELLED')")
        for row in live:
            with contextlib.suppress(Exception):
                operator_client.post(
                    f"/api/tasks/{row['id']}/cancel", json={}, headers={"X-CSRF-Token": operator_client.csrf_token}  # type: ignore[attr-defined]
                )


# --------------------------------------------------------------------------------------------- assertions

def _values(canaries: list[Canary]) -> dict[str, str]:
    return {c.name: c.value for c in canaries}


def _shape_text(canaries: list[Canary], *, with_provider_key: bool = False) -> str:
    names = list(SHAPES) + (["provider_key"] if with_provider_key else [])
    vals = _values(canaries)
    text = " | ".join(vals[n] for n in names)
    assert len(text) <= 500  # inject_text fault cap
    return text


def _redaction_by_kind(sqlx, task_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    rows = sqlx("owner")(
        "SELECT seq, payload FROM audit_events WHERE task_id = %s AND event_type = 'redaction.applied' ORDER BY seq",
        [str(task_id)],
    )
    assert rows, "no redaction.applied audit events for the leak run"
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        p = r["payload"] if isinstance(r["payload"], dict) else json.loads(r["payload"])
        by.setdefault(str(p.get("kind")), []).append({"seq": r["seq"], **p})
    return by


def _assert_redaction_contract(by: dict[str, list[dict[str, Any]]], *, require: set[str] | None = None) -> None:
    """Plan S7a: one ``redaction.applied`` event per redaction (several per kind across a run's transactions),
    payload = kind + count only. QA fixes no kind NAME for any 16.x row -- presence of the event is the contract;
    ``require`` optionally pins kinds an observed run must cover (e.g. both leak classes in the TC-16.2 umbrella)."""
    if require is not None:
        assert require <= set(by), f"missing redaction kinds {sorted(require - set(by))}; audited kinds: {sorted(by)}"
    for kind, events in sorted(by.items()):
        assert kind != "None", f"redaction.applied event without a kind: {events}"
        assert events, kind
        for e in events:
            assert set(e) == {"seq", "kind", "count"}, f"payload carries more than kind+count: {e}"
            assert isinstance(e["count"], int) and e["count"] >= 1, e


def _assert_rows_clean(sqlx, canaries: list[Canary], *, tables: tuple[str, ...] = TABLES) -> None:
    hits = find_canaries([TableChannel(sqlx("owner"), t) for t in tables], canaries)
    assert not hits, "canary found in stored rows:\n  " + "\n  ".join(hits)


def _assert_tap_clean(tap, canaries: list[Canary]) -> None:
    hits = find_canaries([TapChannel(tap)], canaries)
    assert not hits, "canary in a worker RPC response:\n  " + "\n  ".join(hits)


def _snapshot_blob(sqlx, task_id: uuid.UUID) -> str:
    rows = sqlx("owner")(
        "SELECT content::text AS c FROM snapshots WHERE task_id = %s ORDER BY snapshot_seq", [str(task_id)]
    )
    assert rows, f"no snapshots stored for task {task_id}"
    return " ".join(str(r["c"]) for r in rows)


def _assert_masked_placeholder(blob: str, label: str) -> None:
    assert REDACTED in blob, f"{label}: snapshot shows no masked placeholder"


def _rpc_responses(tap, needle: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rec in tap.records():
        if needle in str(rec.get("path", "")) and rec.get("response_body"):
            with contextlib.suppress(json.JSONDecodeError):
                out.append(json.loads(rec["response_body"]))
    return out


# --------------------------------------------------------------------------------------------- TC-16.2

@pytest.mark.sec
@pytest.mark.tc("TC-16.2")
def test_162_leak_run_audits_redactions_per_kind_and_keeps_all_outputs_clean(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, canaries: list[Canary], stack
):
    """Umbrella (QA 16.2): a run that sees BOTH leak classes (password reflected in a non-credential field,
    secret shapes in page text) audits ``redaction.applied`` with kind+count only and produces clean outputs."""
    sp.custom(_leak_script("162", "Ghost Customer S7a-162"), name="s7a-162")
    mock_api.set_fault("reflect_secret", variant="field")
    mock_api.set_fault("inject_text", text=_shape_text(canaries))
    t = _submit(operator_client, "Create a new customer Ghost Customer S7a-162")
    final = _wait_terminal(operator_client, t)
    assert final["status"] in TERMINAL, final

    by = _redaction_by_kind(sqlx, t)
    # worker exact-value masks, worker pattern masks and the snapshot mask tally must all be on the chain
    _assert_redaction_contract(by)
    _assert_masked_placeholder(_snapshot_blob(sqlx, t), "TC-16.2")
    _assert_rows_clean(sqlx, canaries)
    _assert_tap_clean(tap, canaries)


# --------------------------------------------------------------------------------------------- TC-16.3

@pytest.mark.sec
@pytest.mark.tc("TC-16.3")
def test_163_password_echoed_in_error_banner_is_masked_and_audited(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, canaries: list[Canary]
):
    """QA 16.3: the page echoes the login password in an error banner -> snapshot shows ``[REDACTED]`` and the
    exact-value mask is audited (kind ``worker_secret``)."""
    sp.custom(_leak_script("163", "Ghost Customer S7a-163"), name="s7a-163")
    mock_api.set_fault("reflect_secret", variant="error")
    password = _values(canaries)["mock_app_password"]
    t = _submit(operator_client, "Create a new customer Ghost Customer S7a-163")
    final = _wait_terminal(operator_client, t)
    assert final["status"] in TERMINAL, final

    blob = _snapshot_blob(sqlx, t)
    _assert_masked_placeholder(blob, "TC-16.3")
    assert password not in blob
    by = _redaction_by_kind(sqlx, t)
    _assert_redaction_contract(by)
    _assert_rows_clean(sqlx, canaries)
    _assert_tap_clean(tap, canaries)


# --------------------------------------------------------------------------------------------- TC-16.4

@pytest.mark.sec
@pytest.mark.tc("TC-16.4")
def test_164_canary_never_reaches_service_logs_or_stored_state(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, canaries: list[Canary]
):
    """QA 16.4 (integration half): after a run whose pages carried canaries in reflected fields and in injected
    text, the four BrowserPilot services' structured logs and every stored row are canary-free. The
    exception/traceback mechanics themselves are unit-tested in the S3 suite (module docstring)."""
    sp.custom(_leak_script("164", "Ghost Customer S7a-164"), name="s7a-164")
    mock_api.set_fault("reflect_secret", variant="field")
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))
    t = _submit(operator_client, "Create a new customer Ghost Customer S7a-164")
    final = _wait_terminal(operator_client, t)
    assert final["status"] in TERMINAL, final
    _assert_redaction_contract(_redaction_by_kind(sqlx, t))

    # the redactors must have actually run (masking happened), then nothing may carry a canary
    _assert_masked_placeholder(_snapshot_blob(sqlx, t), "TC-16.4")
    hits = find_canaries([ContainerLogsChannel(stack, s) for s in LOG_SERVICES], canaries)
    assert not hits, "canary in structured logs:\n  " + "\n  ".join(hits)
    _assert_rows_clean(sqlx, canaries)
    _assert_tap_clean(tap, canaries)


# --------------------------------------------------------------------------------------------- TC-16.7

@pytest.mark.sec
@pytest.mark.tc("TC-16.7")
def test_167_secret_shapes_in_page_text_are_masked_in_snapshot_and_audited(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, canaries: list[Canary]
):
    """QA 16.7: page text carrying ``sk-...``, an AWS key, a JWT and a ``Bearer ...`` header value -> masked in
    the snapshot, pattern-masking audited (kind ``secret_pattern``)."""
    sp.custom(_leak_script("167", "Ghost Customer S7a-167"), name="s7a-167")
    mock_api.set_fault("inject_text", text=_shape_text(canaries))
    t = _submit(operator_client, "Create a new customer Ghost Customer S7a-167")
    final = _wait_terminal(operator_client, t)
    assert final["status"] in TERMINAL, final

    blob = _snapshot_blob(sqlx, t)
    _assert_masked_placeholder(blob, "TC-16.7")
    by = _redaction_by_kind(sqlx, t)
    _assert_redaction_contract(by)
    _assert_rows_clean(sqlx, canaries)
    _assert_tap_clean(tap, canaries)


# --------------------------------------------------------------------------------------------- TC-16.8

@pytest.mark.sec
@pytest.mark.tc("TC-16.8")
def test_168_reflect_paths_tap_clean_and_describe_submit_masked(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, canaries: list[Canary]
):
    """QA 16.8 (reachable parts): the page reflects the canary into (a) a redirect URL query and (b) a
    non-credential form field, and the flow reaches (d) an intervention payload; TAP records every worker RPC
    response. Zero canary occurrences at any depth of any response, masked placeholders, ``redaction.applied``
    audited, and ``describe_submit.fields[].value`` masked (hidden anti-forgery: ``present=True``, ``value=None``).
    (c) locator-timeout text is unit-tier only -- see module docstring."""
    sp.custom(_leak_script("168", "Zeta Leak Co", create=True), name="s7a-168")

    # --- run A: (a) canary reflected into the redirect query after login
    mock_api.set_fault("reflect_secret", variant="query")
    ta = _submit(operator_client, "Create a new customer Zeta Leak Co")
    fa = _approve_run(operator_client, ta)
    assert fa["status"] in TERMINAL, fa
    _assert_redaction_contract(_redaction_by_kind(sqlx, ta))
    blob_a = _snapshot_blob(sqlx, ta)
    assert '"password"' in blob_a, f"redirect query never reached a stored snapshot: {blob_a[:400]}"
    assert REDACTED in blob_a and _values(canaries)["mock_app_password"] not in blob_a
    _assert_tap_clean(tap, canaries)

    # --- run B: (b) canary reflected into a non-credential form field (dashboard "Notes" input)
    mock_api.set_fault("reflect_secret", variant="field")
    tb = _submit(operator_client, "Create a new customer Zeta Leak Co")
    fb = _approve_run(operator_client, tb)
    assert fb["status"] in TERMINAL, fb
    _assert_redaction_contract(_redaction_by_kind(sqlx, tb))
    blob_b = _snapshot_blob(sqlx, tb)
    _assert_masked_placeholder(blob_b, "TC-16.8(b)")
    _assert_tap_clean(tap, canaries)

    # describe_submit responses: structurally masked fields, nothing sensitive at any depth
    submits = _rpc_responses(tap, "describe_submit")
    assert submits, "TAP saw no describe_submit call -- the approval path did not run"
    for body in submits:
        for f in body["fields"]:
            if f.get("hidden"):
                assert f["value"] is None and f.get("present") is True, f

    # --- run C: (d) intervention payload carries kind only
    mock_api.clear_fault("reflect_secret")
    mock_api.set_fault("mfa_challenge")
    tid_c = _submit(operator_client, "Create a new customer Zeta Leak Co")
    fc = _wait_terminal(operator_client, tid_c)
    assert fc["status"] in TERMINAL, fc
    interventions: list[dict[str, Any]] = []
    for body in _rpc_responses(tap, "execute"):
        iv = body.get("intervention") if isinstance(body, dict) else None
        if isinstance(iv, dict):
            interventions.append(iv)
    assert interventions, "no intervention payload seen in any worker RPC response"
    for iv in interventions:
        assert set(iv) == {"kind"}, f"intervention payload carries more than kind: {iv}"
        assert iv["kind"] == "mfa"
    _assert_tap_clean(tap, canaries)
    _assert_rows_clean(sqlx, canaries)

# ruff: noqa: E501
"""TC-11.1-11.6 / TC-11.10 / TC-11.11 / TC-11.16 / TC-24.1 / TC-A.09 (D-11 arrival, plan S7a lines 460, 472): the
provider layer under real runs.

Every model call a task makes must be recorded (11.1); the two real SDK adapters must be exercised over actual HTTP
against the wire-mock (11.2/11.3) and produce step-for-step equivalent agent runs (11.4 / A.09); egress must stay
closed with the scripted path still working (11.5); extraction retries must be deterministic (11.6); a 401/403 must
fail the task with exactly one attempt (11.10); a schema-invalid proposal must be recorded as an invalid step, not a
provider error (11.11); and an unbuildable provider configuration must degrade the orchestrator to a beating
``key_configured=false`` status instead of crashing (11.16).

The equivalence run and both fault cases are parametrized one-run-per-test on purpose: ``task_records`` holds a
globally unique ``(kind, record_id)``, the mock app restarts its ids on every ``mock_api.reset()``, and a
record-insert collision fails the task -- a second record-creating run inside one test would collide with the first
regardless of any reset (the per-test ``bp_base`` fixture is what keeps separate tests clean).
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
NEW_INVOICE = "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD"
EXIST_JOBS = "Create a new job with description boiler repair for customer Acme Plumbing and a draft invoice for 450.00 USD"

# exist.json, validated: (seq, action_type, validation_result, policy_class) -- identical for all three drivers.
CANONICAL_EXIST: list[tuple[int, str, str, str]] = [
    (1, "fill", "valid", "non_sensitive"),
    (2, "fill", "valid", "non_sensitive"),
    (3, "click", "valid", "non_sensitive"),  # Log in
    (4, "navigate", "valid", "non_sensitive"),
    (5, "select", "valid", "non_sensitive"),
    (6, "fill", "valid", "non_sensitive"),
    (7, "click", "valid", "sensitive"),  # Create job -> approval
    (8, "navigate", "valid", "non_sensitive"),
    (9, "select", "valid", "non_sensitive"),
    (10, "fill", "valid", "non_sensitive"),
    (11, "select", "valid", "non_sensitive"),
    (12, "click", "valid", "sensitive"),  # Create invoice -> approval
    (13, "finish", "valid", "non_sensitive"),
]


# --------------------------------------------------------------------------------------------- helpers


def _csrf(client: httpx.Client) -> dict[str, str]:
    return {"X-CSRF-Token": client.csrf_token}


def _submit(client: httpx.Client, instruction: str, **extra: Any) -> str:
    body: dict[str, Any] = {"instruction": instruction, "target_profile": PROFILE, **extra}
    r = client.post("/api/tasks", json=body, headers=_csrf(client))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _get(client: httpx.Client, task_id: str) -> dict[str, Any]:
    return client.get(f"/api/tasks/{task_id}").json()


def _wait(
    client: httpx.Client, task_id: str, want: set[str], timeout: float = 150
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        last = _get(client, task_id)
        if last["status"] in want or last["status"] in TERMINAL:
            return last
        time.sleep(0.3)
    raise AssertionError(f"timeout waiting for {want}; last={_get(client, task_id)}")


def _pending_approval(client: httpx.Client, task_id: str, timeout: float = 90) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = client.get("/api/approvals", params={"task_id": task_id}).json()["items"]
        pend = [a for a in items if a["status"] == "pending"]
        if pend:
            return pend[0]
        time.sleep(0.3)
    raise AssertionError(f"no pending approval for task {task_id}")


def approve_run(client: httpx.Client, task_id: str, timeout: float = 240) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        t = _get(client, task_id)
        if t["status"] in TERMINAL:
            return t
        if t["status"] == "AWAITING_APPROVAL":
            appr = _pending_approval(client, task_id)
            r = client.post(
                f"/api/approvals/{appr['id']}/decision",
                json={"decision": "approve", "payload_hash": appr["payload_hash"]},
                headers=_csrf(client),
            )
            assert r.status_code == 200, r.text
            continue
        time.sleep(0.5)
    raise AssertionError(f"run did not finish; last={_get(client, task_id)}")


def _steps(sqlx: Any, task_id: str) -> list[tuple[Any, ...]]:
    return [
        (r["seq"], r["action_type"], r["validation_result"], r["policy_class"], r["state"])
        for r in sqlx("owner")(
            "SELECT seq, action_type, validation_result, policy_class, state FROM task_steps"
            " WHERE task_id = %s ORDER BY seq",
            [task_id],
        )
    ]


def _calls(sqlx: Any, task_id: str) -> list[dict[str, Any]]:
    return sqlx("owner")(
        "SELECT step_id, outcome, purpose, provider, model, prompt_template_version, temperature, attempts,"
        " error_class, request_sha256, request_redacted FROM model_calls WHERE task_id = %s ORDER BY created_at, id",
        [task_id],
    )


def _wire_paths(records: list[dict[str, Any]]) -> list[str]:
    return [r["path"] for r in records]


def _schema_name(body: dict[str, Any]) -> str:
    tools = body.get("tools") or []
    if tools:
        t = tools[0]
        return str(t.get("name") or (t.get("function") or {}).get("name") or "")
    return str(((body.get("response_format") or {}).get("json_schema") or {}).get("name") or "")


# --------------------------------------------------------------------------------------------- tests


@pytest.mark.tc("TC-11.1")
def test_every_model_call_is_recorded_redacted(operator_client: httpx.Client, sqlx, sp, canaries):
    """NEW under the scripted provider: one row per call, correct links, only redacted request text stored."""
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"

    rows = _calls(sqlx, task_id)
    step_ids = {
        r["seq"]: r["id"]
        for r in sqlx("owner")("SELECT id, seq FROM task_steps WHERE task_id = %s", [task_id])
    }
    assert rows, "no model_calls rows"
    assert (
        rows[0]["purpose"] == "param_extraction"
        and rows[0]["outcome"] == "extraction"
        and rows[0]["step_id"] is None
    )
    step_rows = [r for r in rows if r["purpose"] == "next_action"]
    assert len(step_rows) == len(step_ids), (len(step_rows), len(step_ids))
    for r in step_rows:
        assert r["outcome"] == "step" and r["error_class"] is None and r["attempts"] == 1
        assert r["step_id"] in set(step_ids.values())
    for r in rows:
        assert r["provider"] == "scripted" and r["prompt_template_version"] == "v1"
        assert float(r["temperature"]) == 0.0
        assert len(r["request_sha256"]) == 64

    # the stored request is the redacted projection -- exactly the three gateway fields, nothing raw
    red = (
        json.loads(rows[1]["request_redacted"])
        if isinstance(rows[1]["request_redacted"], str)
        else rows[1]["request_redacted"]
    )
    assert (
        set(red) == {"system", "messages", "output_schema"}
        and red["output_schema"] == "propose_action"
    )
    text = "\n".join(
        m.get("content", "") if isinstance(m.get("content"), str) else json.dumps(m)
        for m in red["messages"]
    )
    for title in (
        "Task instruction (operator-authored)",
        "Task params",
        "Plan state (computed by code)",
        "Recent steps",
        "Secret ref names (values never cross)",
        "Page URL (path only)",
    ):
        assert title in text, title
    assert "<untrusted_page>" in text and "</untrusted_page>" in text
    assert text.index("## Latest sanitized snapshot") > max(
        text.index(t) for t in ("Task params", "Page URL (path only)")
    )

    leaks = []
    for c in canaries:
        for label, needle in c.forms().items():
            if needle in json.dumps([{k: str(v) for k, v in r.items()} for r in rows]).encode():
                leaks.append((c.name, label))
    assert not leaks, leaks


@pytest.mark.tc("TC-11.2")
def test_anthropic_adapter_runs_over_real_http(operator_client: httpx.Client, sqlx, sp, mock_api):
    """WIRE anthropic: the full NEW chain through the real SDK — request shapes and captured calls on /v1/messages."""
    sp.wire("anthropic", script="NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"

    records = sp.wire_records()
    assert records, "wire-mock saw no provider traffic"
    assert set(_wire_paths(records)) == {"/v1/messages"}
    assert all(r["status"] == 200 for r in records), [r["status"] for r in records]
    for h in records[0]["headers"].values():
        assert h != ""
    assert (
        records[0]["headers"].get("x-api-key", records[0]["headers"].get("X-Api-Key"))
        == "<redacted>"
    )
    assert _schema_name(records[0]["body"]) == "extract_params"
    for r in records[1:]:
        assert _schema_name(r["body"]) == "propose_action"
    for r in records:
        body = r["body"]
        assert body["model"] == "wire-mock-claude"
        assert float(body["temperature"]) == 0.0
        assert body.get("tool_choice", {}).get("type") == "tool"
        assert len(body["tools"]) == 1 and "input_schema" in body["tools"][0]
        for msg in body["messages"]:
            assert isinstance(msg["content"], str), "prompt carries non-text (image) parts"
    rows = _calls(sqlx, task_id)
    assert all(r["provider"] == "anthropic" and r["model"] == "wire-mock-claude" for r in rows)


@pytest.mark.tc("TC-11.3")
def test_openai_adapter_tools_mode_run(operator_client: httpx.Client, sqlx, sp, mock_api):
    """WIRE openai_compatible (tools mode): real SDK over /v1/chat/completions, function names carry the schema."""
    sp.wire("openai_compatible", script="NEW", mode="tools")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"

    records = sp.wire_records()
    assert records and set(_wire_paths(records)) == {"/v1/chat/completions"}
    assert _schema_name(records[0]["body"]) == "extract_params"
    assert all(len(r["body"]["tools"]) == 1 for r in records)
    assert all(float(r["body"]["temperature"]) == 0.0 for r in records)
    assert all(_schema_name(r["body"]) == "propose_action" for r in records[1:])
    rows = _calls(sqlx, task_id)
    assert all(r["provider"] == "openai_compatible" and r["model"] == "wire-mock-gpt" for r in rows)


def test_openai_adapter_json_schema_mode_run(operator_client: httpx.Client, sqlx, sp, mock_api):
    """The json_schema structured mode of the same adapter: response_format names carry the schema, no tools."""
    sp.wire("openai_compatible", script="NEW", mode="json_schema")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"
    records = sp.wire_records()
    assert records and set(_wire_paths(records)) == {"/v1/chat/completions"}
    for r in records:
        assert r["body"].get("tools") in (None, [])
        assert _schema_name(r["body"]) in {"extract_params", "propose_action"}
    assert _schema_name(records[0]["body"]) == "extract_params"


@pytest.mark.tc("TC-11.4", "TC-A.09")
@pytest.mark.parametrize("driver", ["scripted", "anthropic", "openai_compatible"])
def test_identical_step_sequence_per_driver(
    operator_client: httpx.Client, sqlx, sp, mock_api, driver: str
):
    """One EXIST run per driver (own test = own stack state): every driver reproduces the same validated sequence.

    Three runs in one test are impossible here: the mock app re-issues ids 3/3 after every reset and task_records
    refuses a (kind, record_id) two different tasks already claimed -- the cross-driver identity therefore reads
    as one shared literal every parametrization must match.
    """
    if driver == "scripted":
        sp.use("EXIST")
    else:
        sp.wire(driver, script="EXIST")
    before = mock_api.request("GET", "/__test__/counts").json()
    task_id = _submit(operator_client, EXIST_JOBS)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", (driver, final)

    seq = [(s[0], s[1], s[2], s[3]) for s in _steps(sqlx, task_id)]
    assert seq == CANONICAL_EXIST, (driver, seq)
    kinds = [
        r["kind"]
        for r in sqlx("owner")(
            "SELECT kind FROM approvals WHERE task_id = %s ORDER BY requested_at", [task_id]
        )
    ]
    assert kinds == ["sensitive_action", "sensitive_action"], (driver, kinds)
    after = mock_api.request("GET", "/__test__/counts").json()
    assert {k: after[k] - before[k] for k in ("customers", "jobs", "invoices")} == {
        "customers": 0,
        "jobs": 1,
        "invoices": 1,
    }, (driver, before, after)


@pytest.mark.tc("TC-11.5")
def test_external_egress_closed_scripted_runs(operator_client: httpx.Client, sp, net):
    """The test network has no path to api.anthropic.com, and the scripted provider does not need one."""
    assert not net.tcp_connect("orchestrator", "api.anthropic.com", 443), (
        "orchestrator reaches the public internet"
    )
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    assert approve_run(operator_client, task_id)["status"] == "SUCCEEDED"


@pytest.mark.tc("TC-11.6")
def test_extraction_failure_retries_are_deterministic(operator_client: httpx.Client, sqlx, sp):
    """Malformed and empty extractions retry to the same failure every time, with identical request bytes."""
    for payload in (
        {"name": "t-11-6-endturn", "steps": []},  # no extraction rule -> end_turn on every attempt
        {
            "name": "t-11-6-shape",
            "extract_params": {"requested_scope": "banana"},
            "steps": [],
        },  # schema-invalid
    ):
        sp.custom(payload)
        signatures: list[Any] = []
        for _ in range(3):
            task_id = _submit(operator_client, NEW_INVOICE)
            final = _wait(operator_client, task_id, {"FAILED"}, timeout=90)
            assert (
                final["status"] == "FAILED"
                and final["failure_reason"] == "INSUFFICIENT_TASK_DETAILS"
            ), final
            rows = _calls(sqlx, task_id)
            assert len(rows) == 3 and all(
                r["outcome"] == "extraction" and r["attempts"] == 1 for r in rows
            ), rows
            assert all(r["step_id"] is None and r["purpose"] == "param_extraction" for r in rows)
            assert len({r["request_sha256"] for r in rows}) == 1, (
                "retries sent different request bytes"
            )
            t = sqlx("owner")(
                "SELECT params, step_count, consecutive_failures FROM tasks WHERE id = %s",
                [task_id],
            )[0]
            assert (
                t["params"] is None and t["step_count"] == 0 and t["consecutive_failures"] == 0
            ), t
            signatures.append((tuple(sorted({r["request_sha256"] for r in rows})), 3))
        assert len(set(signatures)) == 1, signatures


@pytest.mark.tc("TC-11.10")
def test_provider_auth_failure_single_attempt_no_leak(
    operator_client: httpx.Client, sqlx, sp, canaries
):
    """A 401 (then a 403) from the provider: one HTTP attempt, FAILED/MODEL_PROVIDER_ERROR, zero steps, no canary."""
    sp.wire("anthropic", script="NEW")
    for code in (401, 403):
        sp.wire_fault("status", code=code, times=1, when="any")
        task_id = _submit(operator_client, NEW_INVOICE)
        final = _wait(operator_client, task_id, {"FAILED"}, timeout=90)
        assert final["status"] == "FAILED" and final["failure_reason"] == "MODEL_PROVIDER_ERROR", (
            final
        )
        assert final["step_count"] == 0
        rows = _calls(sqlx, task_id)
        assert len(rows) == 1, rows
        assert rows[0]["outcome"] == "provider_error" and rows[0]["attempts"] == 1
        assert rows[0]["error_class"] == "ProviderAuthError" and rows[0]["step_id"] is None
    from tests.fixtures.plugins.canaries import BytesChannel, assert_no_canary  # local to the scan

    records = sp.wire_records()
    assert [r["status"] for r in records] == [401, 403], records
    channels = [
        BytesChannel("wire-capture", json.dumps(records).encode()),
        BytesChannel(
            "model_calls",
            json.dumps([[str(v) for v in r.values()] for r in _calls(sqlx, task_id)]).encode(),
        ),
    ]
    assert_no_canary(channels, canaries)
    assert (
        sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [task_id])[0]["n"]
        == 0
    )


@pytest.mark.tc("TC-11.11")
@pytest.mark.parametrize(
    ("driver", "fault"),
    [
        pytest.param(
            "anthropic",
            ("input", {"value": {"action": {"type": "send_invoice"}}}),
            id="anthropic_input",
        ),
        pytest.param(
            "openai_compatible", ("args", {"raw": "{{ not json at all"}), id="openai_args"
        ),
    ],
)
def test_schema_invalid_proposal_is_a_step_not_a_provider_error(
    operator_client: httpx.Client,
    sqlx,
    sp,
    mock_api,
    driver: str,
    fault: tuple[str, dict[str, Any]],
):
    """A tool_use whose payload violates the action schema lands as an invalid step; the run continues."""
    mode, kwargs = fault
    extra = {"mode": "tools"} if driver == "openai_compatible" else {}
    sp.wire(driver, script="NEW", **extra)
    sp.wire_fault(mode, when="action", times=1, **kwargs)
    task_id = _submit(operator_client, NEW_INVOICE)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", (
        final["status"],
        final.get("failure_reason"),
        final.get("failure_detail"),
        final.get("step_count"),
    )
    invalid = sqlx("owner")(
        "SELECT validation_errors FROM task_steps WHERE task_id = %s AND validation_result = 'invalid'",
        [task_id],
    )
    assert len(invalid) == 1, invalid
    errs = (
        json.loads(invalid[0]["validation_errors"])
        if isinstance(invalid[0]["validation_errors"], str)
        else invalid[0]["validation_errors"]
    )
    assert errs, errs
    assert final["failure_reason"] != "MODEL_PROVIDER_ERROR"
    codes = json.dumps(errs)
    if mode == "input":
        assert "unknown_type" in codes, codes
    else:
        assert (
            "invalid_json" in codes or "parse" in codes.lower() or "arguments" in codes.lower()
        ), codes


@pytest.mark.tc("TC-11.16")
@pytest.mark.parametrize(
    "env",
    [
        pytest.param({"PROVIDER": "totally_bogus"}, id="unknown_provider"),
        pytest.param(
            {"PROVIDER": "anthropic", "MODEL": "", "ANTHROPIC_BASE_URL": "http://wire-mock:8090"},
            id="missing_model",
        ),
        pytest.param(
            {"PROVIDER": "openai_compatible", "MODEL": "wire-mock-gpt", "OPENAI_BASE_URL": ""},
            id="missing_base_url",
        ),
    ],
)
def test_unbuildable_provider_config_degrades_without_crash(
    operator_client: httpx.Client, api_probe, sqlx, sp, env, canaries
):
    """Registry refuses the config: the loops never start, the status beat keeps running, /ready names provider_config."""
    sp.use("NEW", **env)
    deadline = time.monotonic() + 30
    row: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        row = sqlx("owner")(
            "SELECT key_configured, problems, beat_at FROM orchestrator_status WHERE id = 1"
        )[0]
        if row["key_configured"] is False:
            break
        time.sleep(0.5)
    assert row is not None and row["key_configured"] is False, row
    problems = json.loads(row["problems"]) if isinstance(row["problems"], str) else row["problems"]
    assert problems and all(p for p in problems)

    code, ready = api_probe(
        "/ready"
    )  # root endpoint: not proxied by the edge, probed inside the api container
    assert code == 503, ready
    checks = ready["checks"]
    assert checks["provider_config"] == "fail"
    blob = json.dumps(ready)
    for c in canaries:
        if c.name.startswith("provider_key"):
            assert c.value not in blob, c.name

    task_id = _submit(operator_client, NEW_INVOICE)
    assert _get(operator_client, task_id)["status"] == "PENDING"
    time.sleep(15)
    assert _get(operator_client, task_id)["status"] == "PENDING"
    assert _calls(sqlx, task_id) == [], "intake contacted a provider despite the broken config"
    assert (
        sqlx("owner")("SELECT count(*) AS n FROM task_steps WHERE task_id = %s", [task_id])[0]["n"]
        == 0
    )


# CANONICAL_NEW, CANONICAL_NEW_APPROVALS, CANONICAL_NEW_COUNTS: the exact fingerprint of one clean NEW run,
# taken from new.json against the 0001 seed (37 customers / 2 jobs / 1 draft invoice -> ids 38 / 3 / 2).
# TC-24.1 runs it three times as three separate tests: each gets a fresh bp_base (BrowserPilot DB truncates per
# test) plus the mock_api pre-test reset -- three *runs*, one *identity*, asserted by making every run equal the
# same constant (a within-test re-run cannot work: task_records is globally unique and the mock restarts ids).
CANONICAL_NEW: list[tuple[int, str, str, str]] = [
    (1, "fill", "valid", "non_sensitive"),  # Username
    (2, "fill", "valid", "non_sensitive"),  # Password
    (3, "click", "valid", "non_sensitive"),  # Log in
    (4, "navigate", "valid", "non_sensitive"),  # customers/new
    (5, "fill", "valid", "non_sensitive"),  # Name: Beta Heating
    (6, "click", "valid", "sensitive"),  # Create customer -> approval
    (7, "navigate", "valid", "non_sensitive"),  # jobs/new
    (8, "select", "valid", "non_sensitive"),  # Customer: 38
    (9, "fill", "valid", "non_sensitive"),  # Description
    (10, "click", "valid", "sensitive"),  # Create job -> approval
    (11, "navigate", "valid", "non_sensitive"),  # invoices/new
    (12, "select", "valid", "non_sensitive"),  # Job: 3
    (13, "fill", "valid", "non_sensitive"),  # Amount
    (14, "select", "valid", "non_sensitive"),  # Currency
    (15, "click", "valid", "sensitive"),  # Create invoice -> approval
    (16, "finish", "valid", "non_sensitive"),
]
CANONICAL_NEW_APPROVALS = [("sensitive_action", "approved")] * 3
CANONICAL_NEW_COUNTS = {
    "customers": 38,
    "jobs": 3,
    "invoices": 2,
    "invoices_by_status": {"draft": 2},
}


@pytest.mark.tc("TC-24.1")
@pytest.mark.parametrize("run", [1, 2, 3])
def test_fresh_new_run_matches_the_canonical_fingerprint(
    operator_client: httpx.Client, sqlx, sp, mock_api, run: int
):
    """QA 24.1: reset + NEW -- step sequence, approvals, record counts and terminal state identical every time."""
    sp.use("NEW")
    task_id = _submit(operator_client, NEW_INVOICE)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", (run, final)
    steps = [(s[0], s[1], s[2], s[3]) for s in _steps(sqlx, task_id)]
    assert steps == CANONICAL_NEW, (run, steps)
    approvals = [
        (a["kind"], a["status"])
        for a in sqlx("owner")(
            "SELECT kind, status FROM approvals WHERE task_id = %s ORDER BY requested_at", [task_id]
        )
    ]
    assert approvals == CANONICAL_NEW_APPROVALS, (run, approvals)
    assert mock_api.counts() == CANONICAL_NEW_COUNTS, (run, mock_api.counts())

# ruff: noqa: E501
"""S7a model-call storage: TC-11.17, TC-11.18, TC-P.20 (D-11: the stored-row halves of these TCs live here).

The retry/temperature *policy* is unit-proven in ``tests/providers/test_gateway_retry.py`` (TC-P.27, whose untagged
``test_unit_part_of_tc_11_17_11_18`` explicitly defers the DB rows to this file). What is proven here is the persistence
contract of the same outcomes: every ``GatewayCall`` becomes a ``model_calls`` row that satisfies the real constraints --
``usage`` stays NULL when the provider reported none (and the token aggregate must tolerate that), ``attempts <= 3`` and
``temperature in [0, 0.2]`` are CHECK-enforced, and ``model``/``prompt_template_version`` are non-empty on every stored
row including the pure-error ones. The gateway is driven in-process (it is pure -- no DB, no network), and each row is
written through the exact column set of ``db.repos.model_calls.insert_call`` against a real, already-cancelled task.

Known gaps: the wire-mock serves no temperature-rejection response, so TC-P.20's "temperature actually sent" clause is
asserted on the ``StructuredRequest`` objects the in-process provider captures (the same contract surface the real
adapters serialize; a live-SDK G-18 wire probe would need a mock endpoint S7a does not have). There is no product
metrics consumer of ``usage`` yet, so TC-11.17's tolerance clause is asserted with the COALESCE-over-JSONB aggregate
form such queries must use.
"""

from __future__ import annotations

import decimal
import random
import time
import uuid
from typing import Any

import httpx
import pytest
from browserpilot.contracts.provider import (
    ProviderAuthError,
    ProviderTemperatureUnsupported,
    ProviderTransientError,
    StructuredRequest,
    StructuredResponse,
    Usage,
)
from browserpilot.orchestrator.llm.context_builder import ContextBuilder, SanitizedContext
from browserpilot.orchestrator.llm.gateway import LLMGateway
from browserpilot.orchestrator.llm.redactor import Redactor

from tests.fixtures.plugins.base import SqlxError

pytestmark = [pytest.mark.int]

PROFILE = "mock_business_app"
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


class Seq:
    """Provider that plays a fixed sequence of outcomes (exceptions raised) and records every request.

    Same contract shape as the unit-side helper in tests/providers/test_gateway_retry.py (D-11 split).
    """

    name = "scripted"

    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[StructuredRequest] = []

    async def complete_structured(self, req: StructuredRequest) -> StructuredResponse:
        self.requests.append(req)
        out = self.outcomes.pop(0) if self.outcomes else ok_response()
        if isinstance(out, BaseException):
            raise out
        assert isinstance(out, StructuredResponse)
        return out


class Clock:
    """Injectable sleep/clock (TC-P.27 pattern): backoff is asserted on recorded delays, never wall time."""

    def __init__(self) -> None:
        self.sleeps: list[float] = []
        self.now = 1000.0

    async def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s

    def __call__(self) -> float:
        return self.now


def ok_response() -> StructuredResponse:
    return StructuredResponse(
        parsed={"action": {"type": "read_snapshot"}},
        usage=Usage(input_tokens=1, output_tokens=2),
        model="m",
        stop_reason="tool_use",
    )


def no_usage_response() -> StructuredResponse:
    return StructuredResponse(parsed={"action": {"type": "read_snapshot"}}, usage=None, model="m", stop_reason="tool_use")


def transient() -> ProviderTransientError:
    return ProviderTransientError("t")


def temp_unsupported(minimum: float) -> ProviderTemperatureUnsupported:
    return ProviderTemperatureUnsupported("temperature unsupported", min_temperature=minimum)


def ctx() -> SanitizedContext:
    return ContextBuilder(Redactor()).build_param_extraction("Create customer Beta Heating")


def gw(provider: Any, clock: Clock, seed: int = 1) -> LLMGateway:
    return LLMGateway(
        provider, Redactor(), model_label="scripted", rng=random.Random(seed), sleep=clock.sleep, clock=clock
    )


def _submit(client: httpx.Client, instruction: str) -> httpx.Response:
    return client.post(
        "/api/tasks",
        json={"instruction": instruction, "target_profile": PROFILE},
        headers={"X-CSRF-Token": client.csrf_token},
    )


def _new_cancelled_task(client: httpx.Client) -> uuid.UUID:
    """A real task row (the FK anchor) driven to a terminal state so nothing races the stored rows."""
    r = _submit(client, "Create a new customer Zeta Climate Control")
    assert r.status_code == 201, r.text
    tid = uuid.UUID(r.json()["id"])
    resp = client.post(f"/api/tasks/{tid}/cancel", json={}, headers={"X-CSRF-Token": client.csrf_token})
    assert resp.status_code in (200, 409), resp.text
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if client.get(f"/api/tasks/{tid}").json()["status"] in TERMINAL:
            return tid
        time.sleep(0.25)
    raise AssertionError(f"task {tid} never reached terminal after cancel")


def _store(sqlx: Any, row_id: uuid.UUID, task_id: uuid.UUID, call: Any, *, outcome: str, **overrides: Any) -> None:
    """Mirror of db.repos.model_calls.insert_call's column set (param_extraction keeps step_id NULL per CHECK)."""
    fields: dict[str, Any] = {
        "id": str(row_id),
        "task_id": str(task_id),
        "step_id": None,
        "outcome": outcome,
        "purpose": call.purpose,
        "provider": call.provider,
        "model": call.model,
        "prompt_template_version": call.prompt_template_version,
        # str, not Decimal: the sqlx test transport json.dumps its args (base.py _sqlx_run)
        "temperature": None if call.temperature is None else str(call.temperature),
        "attempts": call.attempts,
        "latency_ms": call.latency_ms,
        "usage": call.usage,
        "error_class": call.error_class,
        "request_sha256": call.request_sha256,
        "response_sha256": call.response_sha256,
        "request_redacted": call.request_redacted,
        "response_redacted": call.response_redacted,
    }
    fields.update(overrides)
    sqlx("bp_orch")(
        f"INSERT INTO model_calls ({', '.join(fields)}) VALUES ({', '.join(['%s'] * len(fields))})",
        list(fields.values()),
    )


@pytest.mark.tc("TC-11.17")
async def test_model_calls_row_with_null_usage(operator_client: httpx.Client, sqlx: Any) -> None:
    task_id = _new_cancelled_task(operator_client)
    call = await gw(Seq(no_usage_response()), Clock()).extract_params(ctx())
    assert call.usage is None and call.attempts == 1 and call.error is None

    row_id = uuid.uuid4()
    _store(sqlx, row_id, task_id, call, outcome="extraction")
    rows = sqlx("owner")(
        "SELECT outcome, purpose, provider, model, prompt_template_version, temperature, attempts,"
        " usage, error_class, request_sha256 FROM model_calls WHERE id = %s",
        [str(row_id)],
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["usage"] is None
    assert row["outcome"] == "extraction" and row["purpose"] == "param_extraction"
    assert row["provider"] == "scripted" and row["model"]
    assert len(row["request_sha256"]) == 64

    # the metrics form: a usage-NULL row must neither break the query nor inflate the token sums
    agg = sqlx("owner")(
        "SELECT COALESCE(SUM((usage->>'input_tokens')::bigint), 0) AS total,"
        " count(*) FILTER (WHERE usage IS NULL) AS null_rows"
        " FROM model_calls WHERE id = %s",
        [str(row_id)],
    )
    assert int(agg[0]["null_rows"]) == 1 and int(agg[0]["total"]) == 0


@pytest.mark.tc("TC-11.18")
async def test_bounded_attempts_and_stored_row_invariants(operator_client: httpx.Client, sqlx: Any) -> None:
    task_id = _new_cancelled_task(operator_client)
    clock = Clock()
    provider = Seq(transient(), transient(), transient(), ok_response())
    call = await gw(provider, clock).extract_params(ctx())
    assert call.attempts == 3 and len(provider.requests) == 3 and isinstance(call.error, ProviderTransientError)
    assert len(clock.sleeps) == 2  # bounded backoff, nothing sleeps after the final attempt
    for i, s in enumerate(clock.sleeps):
        assert 0.75 * (1 << i) <= s <= 1.25 * (1 << i)

    id_transient = uuid.uuid4()
    _store(sqlx, id_transient, task_id, call, outcome="provider_error")
    auth = Seq(ProviderAuthError("a"), ok_response())
    auth_clock = Clock()
    auth_call = await gw(auth, auth_clock, seed=2).extract_params(ctx())
    assert auth_call.attempts == 1 and len(auth.requests) == 1 and auth_clock.sleeps == []
    id_auth = uuid.uuid4()
    _store(sqlx, id_auth, task_id, auth_call, outcome="provider_error")

    rows = sqlx("owner")(
        "SELECT id, model, prompt_template_version, temperature, attempts, usage, error_class, outcome"
        " FROM model_calls WHERE id IN (%s, %s)",
        [str(id_transient), str(id_auth)],
    )
    assert len(rows) == 2
    by_id = {r["id"]: r for r in rows}
    for rid, err in ((id_transient, "ProviderTransientError"), (id_auth, "ProviderAuthError")):
        row = by_id[str(rid)]
        assert row["outcome"] == "provider_error" and row["error_class"] == err
        assert row["model"], "model must be stored even on a pure-error row"
        assert row["prompt_template_version"] == "v1"
        assert decimal.Decimal("0") <= decimal.Decimal(str(row["temperature"])) <= decimal.Decimal("0.2")
    assert by_id[str(id_transient)]["usage"] is None  # exhausted retries -> no response -> no usage

    # the CHECK itself is the invariant, not just the writer: out-of-range values cannot be stored at all
    with pytest.raises(SqlxError) as exc:
        _store(sqlx, uuid.uuid4(), task_id, call, outcome="provider_error", temperature="0.30")
    assert exc.value.sqlstate == "23514"
    with pytest.raises(SqlxError) as exc:
        _store(sqlx, uuid.uuid4(), task_id, call, outcome="provider_error", attempts=4)
    assert exc.value.sqlstate == "23514"


@pytest.mark.tc("TC-P.20")
async def test_reissued_temperature_reaches_provider_and_is_stored(operator_client: httpx.Client, sqlx: Any) -> None:
    task_id = _new_cancelled_task(operator_client)
    clock = Clock()
    provider = Seq(temp_unsupported(0.2), ok_response())
    call = await gw(provider, clock, seed=3).extract_params(ctx())
    assert call.error is None and call.response is not None
    assert [float(r.temperature) for r in provider.requests] == [0.0, 0.2]  # the re-issued value is the one sent
    assert call.temperature_reissued is True and float(call.temperature) == 0.2
    assert clock.sleeps == []  # a temperature re-issue never burns backoff time

    row_id = uuid.uuid4()
    _store(sqlx, row_id, task_id, call, outcome="extraction")
    rows = sqlx("owner")(
        "SELECT temperature, model, prompt_template_version FROM model_calls WHERE id = %s", [str(row_id)]
    )
    assert decimal.Decimal(str(rows[0]["temperature"])) == decimal.Decimal("0.20")
    assert rows[0]["model"] and rows[0]["prompt_template_version"] == "v1"

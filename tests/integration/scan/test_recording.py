# ruff: noqa: E501
"""TC-N.19 (S7c): the model-call recording audit across >=100 calls and all three provider paths.

QA N.19: ">=100 model calls across scripted, Anthropic-adapter and OpenAI-adapter runs; every
model_calls row has all NOT NULL fields, ``temperature`` 0, the correct model per adapter, no
checkpoint restart duplicating calls." The single-task ceiling is 40 steps (domain limit), so the
100-call bar is reached across this module's seven runs (five scripted NEW runs plus one run per
wire adapter) accumulated module-side; the final test pins the total. ``model`` values match the
wire-mock names the adapters were configured with (S7a wire-run precedent).

Interpretation note: "no checkpoint restart duplicating calls" is exercised by the clean scripted
runs themselves (no kill fixture is wired in, so no restart can occur) — the duplicate-call case
after a crash is owned by S7b's resilience suite.
"""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from tests.integration.scan import runner

pytestmark = [pytest.mark.int, pytest.mark.sec]

_COLUMNS = (
    "SELECT outcome, purpose, provider, model, prompt_template_version, temperature, attempts,"
    " error_class, request_sha256, step_id FROM model_calls WHERE task_id = %s ORDER BY created_at, id"
)

# module accumulators: (provider -> call count) across this file's runs, read by the final test
_CALLS: dict[str, int] = {"scripted": 0, "anthropic": 0, "openai_compatible": 0}


def _audit_run_rows(sqlx, task_id: str, provider: str, model: str | None = None) -> int:
    rows = sqlx("owner")(_COLUMNS, [task_id])
    assert rows, f"task {task_id} recorded no model_calls rows"
    for r in rows:
        assert r["outcome"] is not None and r["purpose"] is not None and r["attempts"] >= 1, r
        assert r["provider"] == provider and r["model"] is not None, r
        if model is not None:
            assert r["model"] == model, r
        assert r["prompt_template_version"] == "v1", r
        assert Decimal(str(r["temperature"])) == Decimal("0"), f"temperature != 0: {r}"
        assert isinstance(r["request_sha256"], str) and len(r["request_sha256"]) == 64, r
    assert len({(task_id, r["request_sha256"]) for r in rows}) == len(rows), "duplicated calls"
    return len(rows)


@pytest.mark.tc("TC-N.19")
def test_n19_scripted_run_a_all_calls_recorded(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.use("NEW")
    _CALLS["scripted"] += _audit_run_rows(sqlx, runner.run_new(operator_client), "scripted")


@pytest.mark.tc("TC-N.19")
def test_n19_scripted_run_b(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.use("NEW")
    _CALLS["scripted"] += _audit_run_rows(sqlx, runner.run_new(operator_client), "scripted")


@pytest.mark.tc("TC-N.19")
def test_n19_scripted_run_c(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.use("NEW")
    _CALLS["scripted"] += _audit_run_rows(sqlx, runner.run_new(operator_client), "scripted")


@pytest.mark.tc("TC-N.19")
def test_n19_scripted_run_d(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.use("NEW")
    _CALLS["scripted"] += _audit_run_rows(sqlx, runner.run_new(operator_client), "scripted")


@pytest.mark.tc("TC-N.19")
def test_n19_scripted_run_e(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.use("NEW")
    _CALLS["scripted"] += _audit_run_rows(sqlx, runner.run_new(operator_client), "scripted")


@pytest.mark.tc("TC-N.19")
def test_n19_anthropic_adapter_run(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.wire("anthropic")
    _CALLS["anthropic"] += _audit_run_rows(sqlx, runner.run_new(operator_client), "anthropic", "wire-mock-claude")


@pytest.mark.tc("TC-N.19")
def test_n19_openai_compatible_run(operator_client: httpx.Client, sqlx, sp) -> None:
    sp.wire("openai_compatible", mode="tools")
    _CALLS["openai_compatible"] += _audit_run_rows(
        sqlx, runner.run_new(operator_client), "openai_compatible", "wire-mock-gpt"
    )


# defined last on purpose: pytest's file order makes this the post-run audit of the module's totals

@pytest.mark.tc("TC-N.19")
def test_n19_at_least_100_calls_across_all_three_providers() -> None:
    """The QA bar: >=100 recorded calls, none of them duplicates, from all three provider paths."""
    total = sum(_CALLS.values())
    assert total >= 100, f"only {total} calls recorded: {_CALLS}"
    assert all(v > 0 for v in _CALLS.values()), _CALLS

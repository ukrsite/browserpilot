# ruff: noqa: E501
"""TC-S.12 / TC-15.7 (S7c): a fresh context per task — no cross-task state in contexts or prompts.

QA 15.7: two sequential tasks; the first one's work (here: a full leak-shaped run that logs in,
which sets the mock session cookie in its own browser context) must leave zero trace in the
second: task 2's very first page visit lands on the login page (no cookie carried over), and none
of task 1's params, step text or snapshot content appears in any of task 2's model requests.

Direct cookie/storage inspection of the worker contexts lives in
``test_st09_no_cookie_leak.py`` (WFX); this is the full-stack behavioural version through the
real orchestrator + worker + mock app.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tests.integration.core.test_redaction_audit import _leak_script
from tests.integration.scan import leak_guard, runner

pytestmark = [pytest.mark.int, pytest.mark.sec]

_MARK = "Sentinel Co ST12"  # task 1's extracted customer name: appears in its params, prompts and step text
_PROBE_SCRIPT = "t2probe"  # scan fixture script: navigate WITHOUT login, read the page, finish (cannot_complete)


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx: Any):
    yield
    runner.cancel_live(operator_client, sqlx)
    leak_guard.wait_profile_quiet(sqlx)


@pytest.mark.tc("TC-S.12", "TC-15.7")
def test_s12_second_task_sees_no_state_from_the_first(operator_client: httpx.Client, sqlx, sp):
    """Task 1 runs the full loop with a distinctive customer name in every prompt; task 2, on a fresh
    context, is back at the login page and its model requests never mention task 1."""
    run = sqlx("owner")

    # task 1: leak-shaped run, no record effects (the name is its fingerprint). The S7a leak script
    # makes no claim the verifier can confirm, so the QA line pins the *prompts*, not the outcome:
    # terminal is what every precedent leak run in test_redaction_audit asserts.
    sp.custom(_leak_script("st12", _MARK, create=False), name="s7c-st12")
    t1 = runner.run_new(operator_client)
    assert runner._get(operator_client, t1)["status"] in runner.TERMINAL
    p1 = run("SELECT request_redacted FROM model_calls WHERE task_id = %s", [str(t1)])
    blob1 = "\n".join(str(r["request_redacted"]) for r in p1)
    assert _MARK in blob1, "vacuous isolation test: task 1's own prompts never carried its marker"

    # task 2: fresh context, no login in its script — the first page it touches is the login page
    sp.use(_PROBE_SCRIPT)
    t2 = runner.submit(operator_client, runner.NEW_INVOICE)
    final = runner.wait_terminal(operator_client, t2)
    assert final["status"] in runner.TERMINAL, final

    snaps = run(
        "SELECT snapshot_seq, page_path, content FROM snapshots WHERE task_id = %s ORDER BY snapshot_seq",
        [str(t2)],
    )
    assert snaps, "probe run recorded no snapshot"
    first = snaps[0]
    assert "login" in first["page_path"], (
        f"task 2 reached {first['page_path']!r} without logging in: task 1's session cookie leaked"
    )
    assert "Username" in json.dumps(first["content"]), "login page snapshot lacks the login form (wrong page?)"

    p2 = run("SELECT request_redacted FROM model_calls WHERE task_id = %s", [str(t2)])
    assert p2, "task 2 made no model calls (test would be vacuous)"
    blob2 = "\n".join(str(r["request_redacted"]) for r in p2)
    assert _MARK not in blob2, "task 1's params/step text surfaced in task 2's prompts"
    assert "Redaction leak run done." not in blob2, "task 1's finish summary surfaced in task 2's prompts"

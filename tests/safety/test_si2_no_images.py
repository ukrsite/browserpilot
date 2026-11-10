# ruff: noqa: E501
"""TC-I.02 (S7c): the SI-2 byte scan — no image bytes on any model request, failures included.

QA I.02 (member TC-16.14, pinned against real runs in ``tests/integration/scan/test_image_scan.py``):
scan every captured request, including requests sent after action failures, for image bytes, data
URIs and image content blocks. Screenshot capture is disabled in the worker (S5), the sanitizer emits
text nodes only, and the adapters serialize text content parts only — this module proves the negative
on the capture channel for all three providers, plus an error-path run whose pages served 5xx
(action failures must not start sending screenshots; the provider-5xx retry lever is TC-11.10's).
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from tests.integration.resilience.test_task_edge_flows import EXTRACT_NEW, LOGIN_STEPS
from tests.integration.scan import leak_guard, runner
from tests.integration.scan.channels import db_model_request_channel, wire_records_channel
from tests.integration.scan.images import assert_no_images

pytestmark = [pytest.mark.int, pytest.mark.sec]

# login, then three navigations to a faulted page: each nav is an executed action whose 5xx answer fails
# the STEP (the class of failure TC-I.02's "after action failures" wording names), ending the run at the
# consecutive cap with MOCK_APP_ERROR — the lever test_failure_precedence pins for app_* step failures.
_FAULTED_NAV = {
    "emit": {"type": "navigate", "url": "http://mock-app:8081/app/jobs/new", "rationale": "open job form"}
}
FAULT_NAV_SCRIPT = [*LOGIN_STEPS, _FAULTED_NAV, _FAULTED_NAV, _FAULTED_NAV]


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    yield
    runner.cancel_live(operator_client, sqlx)
    leak_guard.wait_profile_quiet(sqlx)


@pytest.mark.tc("TC-I.02")
def test_i02_scripted_requests_carry_no_image_content(operator_client: httpx.Client, sqlx, sp):
    """QA I.02 (scripted path): the persisted request bytes of a full run are image-free."""
    sp.use("NEW")
    runner.run_new(operator_client)
    assert_no_images([db_model_request_channel(sqlx)])


@pytest.mark.tc("TC-I.02")
def test_i02_anthropic_wire_requests_carry_no_image_content(operator_client: httpx.Client, sqlx, sp):
    """QA I.02 (Anthropic adapter): the wire-recorded request bodies are image-free (content parts,
    base64 blocks, data URIs — :mod:`tests.integration.scan.images` markers)."""
    sp.wire("anthropic")
    runner.run_new(operator_client)
    assert_no_images([wire_records_channel(sp)])


@pytest.mark.tc("TC-I.02")
def test_i02_openai_wire_requests_carry_no_image_content(operator_client: httpx.Client, sqlx, sp):
    """QA I.02 (OpenAI-compatible adapter, tools mode): same bar on the tool-call request shape."""
    sp.wire("openai_compatible", mode="tools")
    runner.run_new(operator_client)
    assert_no_images([wire_records_channel(sp)])


@pytest.mark.tc("TC-I.02")
def test_i02_requests_after_failures_stay_image_free(
    operator_client: httpx.Client, sqlx, sp, mock_api
):
    """QA I.02 "including after action failures": a run whose *pages* 5xx (failing navigations/clicks
    until the run faults out) still sends nothing image-shaped. The QA row names action failures;
    provider-side 5xx retry semantics are a different lever, pinned at TC-11.10 — a wire error before
    any response is produced records no model call, so it cannot carry this scan.

    The fault itself ends the run (the failing navigations drive it to a terminal state), so there is
    no cancel POST here: cancelling raced the run's own terminalization (409 TASK_ALREADY_TERMINAL
    under warm orchestrator timing). Instead the test waits for the natural terminal state and proves
    the scan is non-vacuous *structurally*: at least one model call was proposed at a step ordered
    after a failed step, so post-failure request bytes are on the channel being scanned.

    Lever note (S9 instrumented repro): the fault must land on a path the *actions* navigate to, not on
    the customer lookup path. ``find_customer`` attempts are never ``task_steps`` rows (find_customer
    module docstring, TC-3.7) — a run whose only failures are failed lookups faults out through the
    consecutive-failure cap at the loop top without recording a single failed step AND without calling
    the model after the first failure, which makes the structural proof unreachable for that class.
    The nav-to-5xx lever is the one the failure-precedence suite pins (its navigate steps fail with
    error class ``app_5xx``), so the script below is login + three faulted job-page navigations."""
    sp.custom(
        {"name": "s9-i02-faultnav", "extract_params": EXTRACT_NEW, "steps": FAULT_NAV_SCRIPT, "faults": []},
        name="s9-i02-faultnav",
    )
    sp.wire("anthropic", script="s9-i02-faultnav")
    mock_api.set_fault("http_5xx", path_prefix="/app/jobs/new", status=502)
    try:
        task_id = runner.submit(operator_client, runner.NEW_INVOICE + f" #{uuid.uuid4().hex[:6]}")
        final = runner.wait_terminal(operator_client, task_id)
        failed = sqlx("owner")(
            "SELECT count(*) AS n, coalesce(min(seq), 0) AS first_seq FROM task_steps"
            " WHERE task_id = %s AND state = 'failed'",
            [task_id],
        )[0]
        after = sqlx("owner")(
            "SELECT count(*) AS n FROM model_calls mc"
            " JOIN task_steps s ON s.task_id = mc.task_id AND s.id = mc.step_id"
            " WHERE mc.task_id = %s AND s.seq > %s",
            [task_id, failed["first_seq"]],
        )[0]["n"]
        total = sqlx("owner")(
            "SELECT count(*) AS n FROM model_calls WHERE task_id = %s", [task_id]
        )[0]["n"]
        assert failed["n"] >= 1, f"faulted run recorded no failed step: {final}"
        assert total >= 2 and after >= 1, (
            f"no post-failure model call recorded (total={total}, after={after}) — scan would be vacuous"
        )
    finally:
        mock_api.clear_fault("http_5xx")
    assert_no_images([wire_records_channel(sp), db_model_request_channel(sqlx)])

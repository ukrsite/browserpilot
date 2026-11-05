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

import time
import uuid

import httpx
import pytest

from tests.integration.scan import leak_guard, runner
from tests.integration.scan.channels import db_model_request_channel, wire_records_channel
from tests.integration.scan.images import assert_no_images

pytestmark = [pytest.mark.int, pytest.mark.sec]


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
    while the agent keeps stepping and retrying) still sends nothing image-shaped. The QA row names
    action failures; provider-side 5xx retry semantics are a different lever, pinned at TC-11.10 —
    a wire error before any response is produced records no model call, so it cannot carry this scan."""
    sp.wire("anthropic")
    mock_api.set_fault("http_5xx", path_prefix="/app/customers", status=502)
    try:
        task_id = runner.submit(operator_client, runner.NEW_INVOICE + f" #{uuid.uuid4().hex[:6]}")
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:  # wait for at least two recorded calls, then stop the run
            n = sqlx("owner")("SELECT count(*) AS n FROM model_calls WHERE task_id = %s", [task_id])[0]["n"]
            if n >= 2:
                break
            time.sleep(0.25)
        else:
            pytest.fail("failing run recorded no model calls (scan would be vacuous)")
        r = operator_client.post(f"/api/tasks/{task_id}/cancel", json={}, headers=runner._csrf(operator_client))
        assert r.status_code in (200, 204), r.text
        assert runner.wait_terminal(operator_client, task_id)
    finally:
        mock_api.clear_fault("http_5xx")
    assert_no_images([wire_records_channel(sp), db_model_request_channel(sqlx)])

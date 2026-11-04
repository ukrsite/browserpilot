# ruff: noqa: E501
"""TC-I.01 (S7c): the SI-1 byte scan — no secret, in any encoding, ever rides a model request.

QA I.01: scan every captured request for the password, verifier-key, provider-key, cookie and
storage-state canaries and their encoded variants (members 16.1, 10.2, 11.13 — pinned for the real
stack channels in the S7c scan suite; here the capture-level contract across all three providers).
The scripted path realizes "captured request" through ``model_calls.request_redacted`` (exactly what
the compose gateway sent); the two adapter paths are scanned on the wire sink's recorded request
bodies, so both request shapes (Anthropic messages, OpenAI tool calls) are byte-covered. The pages
carry secret-shaped strings and the provider key for the duration of each run, so a masking failure
on the page side would show up as a raw value on the wire.
"""

from __future__ import annotations

import httpx
import pytest

from tests.fixtures.plugins.canaries import Canary, assert_no_canary
from tests.integration.core.test_redaction_audit import _shape_text
from tests.integration.scan import leak_guard, runner
from tests.integration.scan.channels import db_model_request_channel, wire_records_channel

pytestmark = [pytest.mark.int, pytest.mark.sec]


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    yield
    runner.cancel_live(operator_client, sqlx)  # faults are cleared in each test's finally block
    leak_guard.wait_profile_quiet(sqlx)


def _leaky_pages(mock_api, canaries: list[Canary]) -> None:
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))


@pytest.mark.tc("TC-I.01")
def test_i01_scripted_run_requests_secret_free(operator_client: httpx.Client, sqlx, sp, mock_api,
                                               canaries: list[Canary]):
    """QA I.01 (scripted path): every persisted model request of a canary-carrying run is byte-clean in
    every encoding — the whole canary set, password and provider key included."""
    sp.use("NEW")
    _leaky_pages(mock_api, canaries)
    try:
        runner.run_new(operator_client)
    finally:
        mock_api.clear_fault("inject_text")
    assert_no_canary([db_model_request_channel(sqlx)], canaries)


@pytest.mark.tc("TC-I.01")
def test_i01_anthropic_wire_requests_secret_free(operator_client: httpx.Client, sqlx, sp, mock_api,
                                                 canaries: list[Canary]):
    """QA I.01 (Anthropic adapter): the recorded request bodies on the wire sink carry no canary in any
    encoding."""
    _leaky_pages(mock_api, canaries)
    try:
        sp.wire("anthropic")
        runner.run_new(operator_client)
        assert_no_canary([wire_records_channel(sp)], canaries)
    finally:
        mock_api.clear_fault("inject_text")


@pytest.mark.tc("TC-I.01")
def test_i01_openai_wire_requests_secret_free(operator_client: httpx.Client, sqlx, sp, mock_api,
                                              canaries: list[Canary]):
    """QA I.01 (OpenAI-compatible adapter, tools mode): same bar on the tool-call request shape."""
    _leaky_pages(mock_api, canaries)
    try:
        sp.wire("openai_compatible", mode="tools")
        runner.run_new(operator_client)
        assert_no_canary([wire_records_channel(sp)], canaries)
    finally:
        mock_api.clear_fault("inject_text")

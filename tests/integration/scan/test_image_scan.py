# ruff: noqa: E501
"""TC-L.2 / TC-16.14 (S7c): no image content reaches the model through any channel.

QA L.2 names the markers to look for (PNG/JPEG/GIF/WebP/BMP magic bytes, ``data:image`` URIs,
base64-decoded headers, Anthropic image blocks, OpenAI ``image_url`` parts) — implemented in
:mod:`tests.integration.scan.images` and pinned here by a detector self-test built from bytes
synthesised at run time. The run half: a full NEW run, a wire-mocked adapter run (both request
shapes' providers) and a run whose page turns 5xx (QA 16.14) must all leave every model-facing
channel image-free. S5's screenshot-disable assertion (no screenshot paths, no image blocks in the
contract) lives in the worker suite; here the channels prove nothing image-shaped arrives anyway.
"""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from tests.fixtures.plugins.canaries import (
    BytesChannel,
    Canary,
    TableChannel,
    TapChannel,
    assert_no_canary,
)
from tests.integration.scan import runner
from tests.integration.scan.channels import db_model_request_channel, wire_records_channel
from tests.integration.scan.images import assert_no_images, find_image_content

pytestmark = [pytest.mark.int, pytest.mark.sec]

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 24
_GIF = b"GIF89a" + b"\x00" * 24
_WEBP = b"RIFF" + (30).to_bytes(4, "little") + b"WEBP" + b"\x00" * 24
_BMP = b"BM" + (30).to_bytes(4, "little") + b"\x00\x00\x00\x00" + b"\x00" * 24


def _b64s(data: bytes) -> bytes:  # both alphabets, with and without padding (a b64 run is byte-aligned)
    std = base64.b64encode(data).decode()
    url = std.replace("+", "-").replace("/", "_")
    return b" | ".join([s.encode() for s in (std, url, std.rstrip("="), url.rstrip("="))])


@pytest.mark.tc("TC-L.2")
def test_l2_detector_finds_every_named_marker():
    """Self-test: every marker class QA L.2 names must trip the detector, and ordinary text/hashes must not."""
    for raw, label in ((_PNG, "png"), (_JPEG, "jpeg"), (_GIF, "gif"), (_WEBP, "webp"), (_BMP, "bmp")):
        assert find_image_content([BytesChannel("raw", raw)]), label
        assert find_image_content([BytesChannel("b64", b"prefix-" + _b64s(raw) + b"-suffix")]), label
    assert find_image_content([BytesChannel("datauri", b'{"src":"data:image/png;base64,AAAA"}')])
    assert find_image_content([BytesChannel("anthropic", json.dumps(
        {"content": [{"type": "image", "source": {"type": "base64", "data": "AAA"}}]}).encode())])
    assert find_image_content([BytesChannel("openai", json.dumps(
        {"content": [{"type": "image_url", "image_url": {"url": "http://x/y.png"}}]}).encode())])
    benign = json.dumps({"sha256": "ab" * 32, "text": "Beta Heating, boiler repair, 450.00 USD",
                         "b64ish": base64.b64encode(b"just prose here, nothing image shaped").decode()})
    assert not find_image_content([BytesChannel("benign", benign.encode())]), benign


@pytest.mark.tc("TC-L.2")
def test_l2_no_image_content_reaches_model_channels(
    operator_client: httpx.Client, sqlx, sp, tap, canaries: list[Canary]
):
    """QA L.2: a full NEW run and wire-mocked runs of both adapters carry no image content in any
    model-request channel (contract bytes, persisted requests, wire bytes) or the worker tap."""
    sp.use("NEW")
    runner.run_new(operator_client)
    chans = [db_model_request_channel(sqlx), TapChannel(tap),
             TableChannel(sqlx("owner"), "snapshots"), TableChannel(sqlx("owner"), "task_steps")]
    assert_no_images(chans)
    assert_no_canary(chans, canaries)

    sp.wire("anthropic")
    runner.run_new(operator_client)
    assert_no_images([wire_records_channel(sp)])

    sp.wire("openai_compatible", mode="tools")
    runner.run_new(operator_client)
    assert_no_images([wire_records_channel(sp)])


@pytest.mark.tc("TC-16.14")
def test_1614_http_5xx_run_stays_image_free(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, canaries: list[Canary]
):
    """QA 16.14: a run whose page turns HTTP 500 (error banner, failure handling) produces no image
    content anywhere the model or storage sees, and its stored rows stay canary-free."""
    sp.use("NEW")
    mock_api.set_fault("http_5xx", path_prefix="/app/customers", status=500)
    task_id = runner.run_new(operator_client)
    assert_no_images([db_model_request_channel(sqlx), TapChannel(tap),
                      TableChannel(sqlx("owner"), "snapshots"), TableChannel(sqlx("owner"), "task_steps")])
    assert_no_canary([TableChannel(sqlx("owner"), t) for t in
                      ("tasks", "approvals", "model_calls", "audit_events", "task_steps", "snapshots")], canaries)
    final = sqlx("owner")("SELECT status FROM tasks WHERE id = %s", [task_id])[0]["status"]
    assert final in runner.TERMINAL, final

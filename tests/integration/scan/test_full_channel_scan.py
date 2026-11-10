# ruff: noqa: E501
"""TC-L.1 / TC-16.1 (S7c): the full-channel leak sweep and its detector self-test.

QA L.1 names the channels: every request sent to the model provider, every container's stdout/stderr,
API responses on every endpoint for both roles, the audit export, every text/JSON column of every
BrowserPilot table, task_steps, model_calls, snapshots, the worker RPC tap, the worker filesystem, and
compose config plus image history. One clean run that saw canaries on pages must leave ALL of them
empty, and a planted leak must be caught (QA "self-test: plant a leak, scanner must catch it").

Interpretation notes:
* ``dbdump:mock-db`` is excluded from the sweep: the mock app's own seed account IS the
  ``mock_app_username`` canary by design (QA 2.4) — the leak direction under test is BrowserPilot ->
  model, not the target app's private tables. Every other channel, mock-app logs included, is scanned.
* Provider HTTP bytes for the scripted run are realized through the ``model_calls`` persistence channel
  (CAP in the compose stack is DB-backed; the in-process ``CapturingProvider`` channel is exercised at
  S3/S7a tier); the wire-mock capture covers the adapter path in ``test_si1_no_secrets_in_model_payloads``.
* Log-channel detection is pinned by the encoding self-test here (the same ``find_canaries`` machinery
  the S7a suite runs against real container logs in TC-16.4).
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime

import httpx
import pytest

from tests.fixtures.plugins.canaries import (
    ApiResponseChannel,
    BytesChannel,
    Canary,
    ImageHistoryChannel,
    WorkerFilesystemChannel,
    assert_no_canary,
    find_canaries,
    plant_row,
    stack_channels,
    unplant,
)
from tests.integration.core.test_redaction_audit import _shape_text
from tests.integration.scan import runner
from tests.integration.scan.channels import api_get_paths, db_model_request_channel
from tests.integration.scan.images import assert_no_images, find_image_content

pytestmark = [pytest.mark.int, pytest.mark.sec]

IMAGE_SCAN_EXCLUDE = "dbdump:mock-db"  # see module docstring


def bp_channels(stack, sqlx, tap, since: str | None = None) -> list:
    chans = stack_channels(stack, run_bp=sqlx("owner"), tap=tap, since=since)
    return [c for c in chans if c.name != IMAGE_SCAN_EXCLUDE]


def scan_start() -> str:
    """UTC instant just before arming faults: the log-window floor for this test's own traffic. Container log
    buffers are the one channel a per-test reset cannot clean, so without this a stale fault line from an
    earlier run in the same stack would fail a later scan (TC-L.1, TC-16.1, TC-S.11)."""
    return datetime.now(UTC).isoformat(timespec="seconds")


# --------------------------------------------------------------------------------------------- TC-L.1

@pytest.mark.tc("TC-L.1")
def test_l1_clean_full_stack_run_leaves_every_channel_empty(
    operator_client: httpx.Client, auditor_client: httpx.Client, sqlx, sp, mock_api, tap, stack,
    canaries: list[Canary],
):
    """QA L.1: after a full run whose pages carried canary-shaped secrets in injected text, every named
    channel is free of every canary (all encodings) and free of image content."""
    since = scan_start()
    sp.use("NEW")
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))
    task_id = runner.run_new(operator_client)

    chans = bp_channels(stack, sqlx, tap, since=since) + [
        db_model_request_channel(sqlx),
        ApiResponseChannel(operator_client, api_get_paths(sqlx("owner"), task_id)),
        ApiResponseChannel(auditor_client, api_get_paths(sqlx("owner"), task_id)),
        ImageHistoryChannel(
            [i for i in stack.run("config", "--images").stdout.split() if i.startswith(f"{stack.project}-")]
        ),
    ]
    assert_no_canary(chans, canaries)
    assert_no_images([c for c in chans if not c.name.startswith("dbdump:")])


# --------------------------------------------------------------------------------------------- TC-L.1 self-test

@pytest.mark.tc("TC-L.1")
def test_l1_detector_self_test_planted_leaks_are_caught(stack, sqlx, canaries: list[Canary]):
    """QA L.1 "self-test": plant a leak in each reachable channel family; the scanner must report it, and
    removing the plant must return the channel to clean. Every encoding sweep is pinned on a synthetic
    channel built from ``Canary.forms()`` at run time (no memorized strings)."""
    secret = canaries[0].value
    chans = bp_channels(stack, sqlx, tap=None)  # channels read lazily; build once
    try:
        for kind, channel_name in (("snapshots", "table:snapshots"), ("task_steps", "table:task_steps"),
                                   ("model_calls", "table:model_calls")):
            plant_row(stack, kind, secret)
            hits = find_canaries([c for c in chans if c.name == channel_name], canaries)
            assert any(channel_name in h and canaries[0].name in h for h in hits), (kind, hits)
            dump_hits = find_canaries([c for c in chans if c.name == "dbdump:postgres"], canaries)
            assert dump_hits, f"planted {kind} row missed by the postgres dump channel"
            unplant(stack)
            assert not find_canaries([c for c in chans if c.name in {channel_name, "dbdump:postgres"}], canaries)

        # worker filesystem: write a leak file, catch it through the real channel, remove it
        stack.run("exec", "-T", "browser-worker", "python", "-c",
                  "import sys; open('/tmp/planted-leak.txt', 'w').write(sys.argv[1])", secret,
                  check=False, timeout=60)
        fs = WorkerFilesystemChannel(stack)
        hits = find_canaries([fs], canaries)
        stack.run("exec", "-T", "browser-worker", "rm", "-f", "/tmp/planted-leak.txt", check=False, timeout=60)
        assert hits, "planted file missed by the worker filesystem channel"
        assert not find_canaries([fs], canaries), "worker filesystem still reports the leak after removal"

        # encoding sweep: every documented form of one canary is found in a synthetic channel
        for label, needle in canaries[0].forms().items():
            hits = find_canaries([BytesChannel(f"synthetic-{label}", needle)], canaries)
            assert hits, f"encoding {label} not detected"
        clean = BytesChannel("synthetic-clean", b"nothing to see here")
        assert not find_canaries([clean], canaries)

        # image detector sanity (the L.2 suite pins it in full): a live run channel never trips on hashes
        assert not find_image_content([BytesChannel("hashes", base64.b64encode(b"8" * 16))])
    finally:
        unplant(stack)


# --------------------------------------------------------------------------------------------- TC-16.1

@pytest.mark.tc("TC-16.1")
def test_161_provider_key_never_appears_in_model_requests(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, canaries: list[Canary]
):
    """QA 16.1: page text carrying the provider key and secret shapes -> the model-request channel (and the
    worker-facing ones) never carries them, and no image content appears anywhere in model traffic."""
    since = scan_start()
    sp.use("NEW")
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))
    runner.run_new(operator_client)

    assert_no_canary([db_model_request_channel(sqlx)], canaries)
    assert_no_canary(bp_channels(stack, sqlx, tap, since=since), canaries)
    assert_no_images([db_model_request_channel(sqlx)])

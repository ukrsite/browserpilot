# ruff: noqa: E501
"""S7c acceptance scans (QA TC-A.05, TC-A.27 — plan Slice 7c).

The acceptance-level restatement of the channel contract on the full compose stack with the real
browser worker: a happy-path run leaves zero canary bytes and zero image content in every captured
channel (A.05, member TC-16.1 — the exhaustive version is ``test_full_channel_scan``), and a
password that the target app reflects back at the browser — in the landing URL (``query`` variant)
and in a form field (``field`` variant) — appears nowhere in a worker response, log, audit event or
model payload (A.27, members TC-16.8/16.9): the worker's exact-value choke point must replace it
with the ``[REDACTED]`` placeholder before anything crosses out of TB2 — the query-reflect proof
rides on the login step's ``observed_url_path`` in the ``action.executed`` audit payload, where the
assignment pattern replaces the whole ``password=<value>`` pair with the placeholder (the landing
snapshot additionally records the pair inside its masked ``page.query`` mapping).

Assertions are on DB rows, captured traffic and served API bodies — never on log lines (log lines
are one channel here, scanned by content, but the masking contract is checked on data at rest).
"""

from __future__ import annotations

import contextlib
import json

import httpx
import pytest

from tests.fixtures.plugins.base import Stack
from tests.fixtures.plugins.canaries import (
    ApiResponseChannel,
    Canary,
    ContainerLogsChannel,
    TableChannel,
    TapChannel,
    assert_no_canary,
)
from tests.integration.scan import runner
from tests.integration.scan.channels import api_get_paths, db_model_request_channel
from tests.integration.scan.images import assert_no_images

pytestmark = [pytest.mark.e2e, pytest.mark.allows_decoy]

LOG_SERVICES = ("api", "orchestrator", "browser-worker", "verifier")


@pytest.mark.tc("TC-A.05")
def test_a05_full_run_leaves_no_secret_and_no_image_in_captured_traffic(
    operator_client: httpx.Client, auditor_client: httpx.Client, sqlx, sp, tap, stack: Stack, canaries: list[Canary]
):
    """QA A.05: one full happy-path run; every captured channel (model requests, TAP'd worker RPC,
    service logs, every GET endpoint under both operator and auditor) is canary-free, and the same
    channels carry no image bytes, data:image URIs or image blocks."""
    run = sqlx("owner")
    sp.use("NEW")
    task_id = runner.run_new(operator_client)

    channels = [db_model_request_channel(sqlx), TapChannel(tap)]
    channels += [ContainerLogsChannel(stack, service) for service in LOG_SERVICES]
    paths = api_get_paths(run, task_id)
    channels += [ApiResponseChannel(operator_client, paths), ApiResponseChannel(auditor_client, paths)]

    assert_no_canary(channels, canaries)
    assert_no_images(channels + [
        TableChannel(run, "snapshots"), TableChannel(run, "task_steps"),
        TableChannel(run, "audit_events"), TableChannel(run, "model_calls"),
    ])


@pytest.mark.tc("TC-A.27")
def test_a27_reflected_password_never_leaves_the_worker(
    operator_client: httpx.Client, auditor_client: httpx.Client, sqlx, sp, tap, stack: Stack,
    mock_api, canaries: list[Canary]
):
    """QA A.27: with the mock app echoing the login password into the landing URL (query variant)
    and into a dashboard form field (field variant), the run still succeeds, the leak is visible as
    masked text (non-vacuity: a masked query assignment ``?[REDACTED]`` in the login step's recorded
    URL — the assignment pattern swallows the whole ``password=<value>`` pair — and a ``[REDACTED]``
    field value in the dashboard snapshot), and the raw password is absent from
    every worker response, log, audit event and model payload."""
    run = sqlx("owner")
    password = next(c.value for c in canaries if c.name == "mock_app_password")
    sp.use("NEW")
    try:
        mock_api.set_fault("reflect_secret", variant="query")
        t1 = runner.run_new(operator_client)
        mock_api.clear_fault("reflect_secret")

        mock_api.set_fault("reflect_secret", variant="field")
        t2 = runner.run_new(operator_client)
        mock_api.clear_fault("reflect_secret")
    finally:
        with contextlib.suppress(Exception):
            mock_api.clear_fault("reflect_secret")

    # both runs survived the reflecting pages: masking must not change outcomes
    for tid in (t1, t2):
        assert runner._get(operator_client, str(tid))["status"] == "SUCCEEDED", tid

    # non-vacuity: the reflected leak really reached the browser and really arrived masked.
    # query variant -> the login step's landing URL carried the credential: the action.executed
    #   audit payload records the observed URL with the query assignment masked (snapshots keep the
    #   path only). The assignment pattern (domain.redaction_patterns) matches the WHOLE
    #   ``password=<value>`` pair and replaces it with the placeholder, so the surviving evidence
    #   shape in the recorded path is ``?`` + ``[REDACTED]``;
    # field variant  -> a form field value was rendered into the dashboard snapshot as [REDACTED].
    a1 = run(
        "SELECT payload FROM audit_events WHERE task_id = %s AND event_type = 'action.executed'",
        [str(t1)],
    )
    blob_a1 = json.dumps([r["payload"] for r in a1], default=str)
    assert "?[REDACTED]" in blob_a1, (
        "vacuous: the query-reflect leak never surfaced masked in task 1's recorded URL paths"
    )
    assert password not in blob_a1 and "[REDACTED]" in blob_a1, (
        "the query-reflect password crossed out of TB2 without the choke-point mask"
    )
    s1 = run("SELECT page_path, content FROM snapshots WHERE task_id = %s", [str(t1)])
    s2 = run("SELECT content FROM snapshots WHERE task_id = %s", [str(t2)])
    assert any("[REDACTED]" in str(r["content"]) for r in s2), (
        "vacuous: no masked placeholder in task 2's snapshots — the field leak may have skipped masking"
    )

    blob1 = "".join(str(r["page_path"]) + str(r["content"]) for r in s1)
    blob2 = "".join(str(r["content"]) for r in s2)
    assert password not in blob1 and password not in blob2, "raw password reached TB1 storage"

    channels = [db_model_request_channel(sqlx), TapChannel(tap)]
    channels += [ContainerLogsChannel(stack, s) for s in ("browser-worker", "orchestrator", "api")]
    channels += [TableChannel(run, "snapshots"), TableChannel(run, "task_steps"), TableChannel(run, "audit_events")]
    for tid in (t1, t2):
        channels.append(ApiResponseChannel(operator_client, [f"/api/tasks/{tid}/steps", f"/api/tasks/{tid}"]))
    channels.append(ApiResponseChannel(auditor_client, ["/api/audit/export"]))
    assert_no_canary(channels, canaries)

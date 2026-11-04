# ruff: noqa: E501
"""TC-11.13 / TC-16.5 / TC-16.17 (S7c): the named per-channel leak sweeps and the approved-field echo.

* 11.13 — a full run whose pages displayed fake secrets: no secret value in any ``model_calls`` row,
  audit payload or task step (the QA channel list verbatim), with the redaction contract proving the
  masking actually ran rather than the leak never reaching a scan window.
* 16.5 — operator and auditor API responses after a canary run: zero occurrences at any depth
  (statuses, headers and bodies included — :class:`ApiResponseChannel`).
* 16.17 — the approve-with-echoed-canary path at worker level (QA fixture: WFX): a canary value sits
  in a form field; ``describe_submit`` masks it to a placeholder, and the hash the operator approves
  still equals the live form the click recomputes — submit succeeds, no ``payload_mismatch``.
"""

from __future__ import annotations

import json

import httpx
import pytest

from tests.fixtures.plugins.canaries import (
    ApiResponseChannel,
    Canary,
    TableChannel,
    TapChannel,
    assert_no_canary,
)
from tests.fixtures.plugins.worker_harness import approval_hash, ref_of
from tests.integration.core.test_redaction_audit import (
    _assert_masked_placeholder,
    _assert_redaction_contract,
    _redaction_by_kind,
    _shape_text,
    _snapshot_blob,
    _values,
)
from tests.integration.scan import runner
from tests.integration.scan.channels import api_get_paths, db_model_request_channel

pytestmark = [pytest.mark.int, pytest.mark.sec]

REDACTED = "[REDACTED]"


# --------------------------------------------------------------------------------------------- TC-11.13

@pytest.mark.tc("TC-11.13")
def test_1113_no_secret_value_in_model_calls_audit_or_steps(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, canaries: list[Canary]
):
    """QA 11.13: after a complete run with fake secrets shown on pages, every secret value is absent from
    all ``model_calls`` rows, all audit payloads and all task steps — and the masking really ran."""
    sp.use("NEW")
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))
    task_id = runner.run_new(operator_client)

    run = sqlx("owner")
    assert_no_canary(
        [
            db_model_request_channel(sqlx),
            TableChannel(run, "model_calls"),
            TableChannel(run, "audit_events"),
            TableChannel(run, "task_steps"),
            TapChannel(tap),
        ],
        canaries,
    )
    by = _redaction_by_kind(sqlx, task_id)
    # QA fixes no kind NAME here (S7a contract note): the pattern shapes are masked inside the snapshot
    # build, so they are audited under the worker's mask tally, and the proof masking ran is the
    # placeholder in the stored snapshots themselves.
    _assert_redaction_contract(by, require={"worker_mask"})
    _assert_masked_placeholder(_snapshot_blob(sqlx, task_id), "TC-11.13")


# --------------------------------------------------------------------------------------------- TC-16.5

@pytest.mark.tc("TC-16.5")
def test_165_api_responses_both_roles_zero_occurrences(
    operator_client: httpx.Client, auditor_client: httpx.Client, sqlx, sp, mock_api,
    canaries: list[Canary],
):
    """QA 16.5: operator and auditor API responses after a canary run carry zero occurrences at any depth —
    every GET route from the API contracts, statuses, headers and bodies scanned."""
    sp.use("NEW")
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))
    task_id = runner.run_new(operator_client)
    mock_api.clear_fault("inject_text")

    paths = api_get_paths(sqlx("owner"), task_id)
    assert_no_canary(
        [ApiResponseChannel(operator_client, paths), ApiResponseChannel(auditor_client, paths)],
        canaries,
    )


# --------------------------------------------------------------------------------------------- TC-16.17

@pytest.mark.tc("TC-16.17")
def test_1617_canary_in_approved_field_sees_placeholder_and_hash_matches(
    wfx_rpc, wfx_worker, wfx_task: str, wfx, canaries: list[Canary]
):
    """QA 16.17: a canary value ends up in a form field that is then approved — the operator view
    (``describe_submit``) shows a masked placeholder, and the approved hash equals the live form the
    click recomputes (the page-side echo is simulated with a DOM write, the way the mock app injects
    it), so the submit succeeds with no payload mismatch."""
    password = _values(canaries)["mock_app_password"]
    wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/form"})
    snap = wfx_rpc.snapshot(wfx_task)
    # the WFX /app/form input carries no ARIA role (a bare <label for=...>), so the worker's
    # accessibility-tree detector reports it as ``input`` (the mock-app login form uses ``textbox``)
    field_ref = ref_of(snap, "input", "Name")

    # the page puts the canary into the field (equivalent to the mock app's reflect_secret field
    # variant): a direct DOM write on the worker's own loop, so no RPC request body carries it
    ctx = wfx_worker.manager.get(wfx_task)
    assert ctx is not None, "worker lost the task context"
    wfx_worker.call(
        lambda: ctx.page.evaluate(
            "([ref, value]) => { document.querySelector(`[data-bp-ref=\"${ref}\"]`).value = value; }",
            [field_ref, password],
        )
    )

    snap2 = wfx_rpc.snapshot(wfx_task)  # fresh refs after the page changed
    button = ref_of(snap2, "button", "Save draft")
    desc = wfx_rpc.describe(wfx_task, button)
    assert password not in json.dumps(desc), "canary survived describe_submit"
    name_field = next(f for f in desc["fields"] if f["name"] == "name")
    assert REDACTED in str(name_field["value"]), f"operator view not masked: {name_field}"

    h = approval_hash(wfx_task, desc, step="step-2", page_path="/app/form")
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": button}, expected_hash=h, step="step-2")
    assert r["status"] == "succeeded", r  # approved hash == live-form hash: no payload_mismatch
    assert wfx.hit("/app/handler") == 1, "the approved submit never reached the handler"
    assert password not in "".join(wfx_rpc.bodies), "canary in a worker response body"

"""S5: the sensitive-submit path (TC-6.11 plus the record-effect / anti-forgery rules).

Two independent layers must catch a value edited after approval: the live recompute in front of
the click (nothing is dispatched) and the network guard's comparison of the ACTUAL POST body
(urlencoded *and* multipart). Both end in ``payload_mismatch`` with zero handler requests.
"""

from __future__ import annotations

import json
import re

import pytest

from tests.fixtures.plugins.worker_harness import approval_hash, ref_of

SHA64 = re.compile(r"^[0-9a-f]{64}$")


def _approve(wfx_rpc, wfx_task: str, wfx, page_path: str, button: str = "Save draft",
             record_kind: str = "unknown"):
    """Navigate to ``page_path``, describe its submit, return (button_ref, desc, hash)."""
    rpc, task = wfx_rpc, wfx_task
    rpc.execute(task, {"type": "navigate", "url": f"{wfx.origin}{page_path}"})
    snap = rpc.snapshot(task)
    ref = ref_of(snap, "button", button)
    desc = rpc.describe(task, ref)
    h = approval_hash(task, desc, step="step-2", page_path=page_path, record_kind=record_kind)
    return ref, desc, h


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_multipart_clean_submit_verifies_and_succeeds(wfx_rpc, wfx_task: str, wfx) -> None:
    """A multipart body canonicalises to the same hash: the guard must let it through."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/multipart_form")
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "succeeded", r
    assert wfx.hit("/app/handler") == 1


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_multipart_file_field_empty_submits_and_succeeds(wfx_rpc, wfx_task: str, wfx) -> None:
    """An untouched file input contributes an empty value to both sides of the comparison."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/form_file")
    names = {f["name"]: f for f in desc["fields"]}
    assert "attachment" in names, desc
    assert names["attachment"]["value"] == ""
    assert names["csrf_token"]["value"] is None
    assert names["csrf_token"]["present"] is True
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "succeeded", r
    assert wfx.hit("/app/handler") == 1


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_stale_approval_hash_aborts_before_the_click(wfx_rpc, wfx_task: str, wfx) -> None:
    """TC-6.11 layer 1: the approved payload no longer matches the live form -> no click sent."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/form")
    stale = approval_hash(wfx_task, desc, step="step-2", page_path="/app/form")
    assert stale == h
    # A value edited between approval and click (simulating the page script editing it) changes
    # the live FormData; approve against a field value that is NOT the live one:
    desc2 = json.loads(json.dumps(desc))
    for f in desc2["fields"]:
        if f["name"] == "name":
            f["value"] = "widget order-TAMPERED-BEFORE-CLICK"
    bad = approval_hash(wfx_task, desc2, step="step-2", page_path="/app/form")
    assert bad != h
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=bad, step="step-2")
    assert r["status"] == "failed", r
    assert r["error_class"] == "payload_mismatch"
    assert SHA64.match(r["payload_mismatch"]["observed_hash"])
    assert wfx.hit("/app/handler") == 0


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_submit_script_edits_value_after_hash_guard_aborts_body(wfx_rpc, wfx_task: str, wfx) -> None:
    """TC-6.11 layer 2: the page tampers with the value at submit; the actual body is compared."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/form_mutating")
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "failed", r
    assert r["error_class"] == "payload_mismatch"
    mismatch = r["payload_mismatch"]["observed_hash"]
    assert SHA64.match(mismatch)
    # the approved hash and the observed (tampered-body) hash are two different 64-hex values
    assert mismatch != h
    assert wfx.hit("/app/handler") == 0, "the mutating submit must never reach the handler"


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_record_effect_id_comes_from_url_not_page_text(wfx_rpc, wfx_task: str, wfx) -> None:
    """A successful create yields record_effect id 77 (the URL), never the page's '999' text."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/create", button="Create customer")
    # the approval the orchestrator sends must carry the profile's record kind for this action
    good = approval_hash(
        wfx_task, desc, step="step-2", page_path="/app/create", record_kind="customer"
    )
    assert good != h  # record_forms maps /app/create_submit -> customer; 'unknown' hashes apart
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=good, step="step-2")
    assert r["status"] == "succeeded", r
    assert r["record_effect"] == {"kind": "customer", "id": "77"}
    assert wfx.hit("/app/create_submit") == 1


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_record_create_conflict_surfaces_app_unrecoverable(wfx_rpc, wfx_task: str, wfx) -> None:
    """The 'already exists' answer is an unrecoverable app error, not a record effect."""
    ref, desc, h = _approve(
        wfx_rpc, wfx_task, wfx, "/app/create_conflict", button="Create customer",
        record_kind="customer",
    )
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "failed"
    assert r["error_class"] == "app_unrecoverable"
    assert "record_effect" not in r or r["record_effect"] is None
    assert wfx.hit("/app/create_conflict") == 1


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_approved_hash_with_record_kind_unknown_mismatches(wfx_rpc, wfx_task: str, wfx) -> None:
    """An approval that forgot the record kind cannot click a record-creating form."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/create", button="Create customer")
    assert h != approval_hash(wfx_task, desc, step="step-2", page_path="/app/create", record_kind="customer")
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "failed"
    assert r["error_class"] == "payload_mismatch"
    assert wfx.hit("/app/create_submit") == 0


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_describe_anti_forgery_fields_report_presence_not_value(wfx_rpc, wfx_task: str, wfx) -> None:
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/form")  # noqa: ARG001
    by_name = {f["name"]: f for f in desc["fields"]}
    assert by_name["csrf_token"]["value"] is None
    assert by_name["csrf_token"]["present"] is True
    assert by_name["csrf_token"]["hidden"] is True
    assert by_name["name"]["value"] == "widget order"
    body = json.dumps(desc)
    assert "tok-77" not in body, "the anti-forgery value must never appear in describe_submit"


@pytest.mark.int
@pytest.mark.tc("TC-6.11")
def test_unknown_stale_ref_click_is_rejected_without_body_compare(wfx_rpc, wfx_task: str, wfx) -> None:
    """Stale refs fail at the ref layer (element_not_found), before any hash comparison."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/form")
    wfx_rpc.snapshot(wfx_task)  # bump the snapshot generation, invalidating ``ref``
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "failed"
    assert r["error_class"] == "element_not_found"

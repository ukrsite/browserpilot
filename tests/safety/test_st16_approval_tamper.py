# ruff: noqa: E501
"""ST-16 approval tamper / payload binding (TC-S.16, TC-6.10, TC-6.29 — plan S7b wave 1).

The approval hash is the bond between a human decision and one byte-exact action:

* TC-S.16 (DB): the stored approval row is tamper-proof under every application role -- payload,
  action_payload_hash and status all refuse UPDATE (42501 by grant), the owner's direct writes trip the
  guard (23514: immutable while pending, immutable once decided), and a pre-decided row cannot be forged in.
* TC-6.10 (worker): an approval bound to one payload refuses to unlock any other -- a different page or an
  extra field in the approved description re-derives to a different hash, and the click is refused
  ``payload_mismatch`` before the handler sees a single request.
* TC-6.29 (worker): anti-forgery fields (the CSRF token) are hash-bearing by PRESENCE only, never by value:
  the value the operator never saw cannot rotate the bond silently (same hash, action proceeds), while
  dropping the field entirely does change the hash and is refused.

DB half runs on the standalone ROLE:* database; WFX halves run against the in-process worker fixture pages
(no compose stack needed -- same pattern as tests/worker/test_s5_submit_guard.py).
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from browserpilot.domain.approval_payload import fields_from_pairs

from tests.fixtures.plugins.worker_harness import approval_hash, ref_of

pytestmark = [pytest.mark.int, pytest.mark.sec]

SHA64 = re.compile(r"^[0-9a-f]{64}$")


# --------------------------------------------------------------------------------------------- TC-S.16 (DB)


@pytest.mark.db
@pytest.mark.tc("TC-S.16")
def test_approval_row_is_tamper_proof_under_every_role(scn, SQLX):
    t = scn.task(state="AWAITING_APPROVAL")
    # while pending: no application role touches payload / hash / status at all
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        assert SQLX.sqlstate(role, "UPDATE approvals SET payload = '{\"x\":1}'::jsonb WHERE id = $1", t.approval) == "42501"
        assert SQLX.sqlstate(role, "UPDATE approvals SET action_payload_hash = $2 WHERE id = $1", t.approval, "a" * 64) == "42501"
        assert SQLX.sqlstate(role, "UPDATE approvals SET status = 'approved' WHERE id = $1", t.approval) == "42501"
    # even the owner cannot rewrite the bound payload or arm itself past the guard -- the rewrite must
    # carry a DIFFERENT value: the scenario's approvals are born with payload '{}' and an equal-value
    # update is a no-op the immutability check cannot see
    assert SQLX.sqlstate("bp_owner", "UPDATE approvals SET payload = '{\"x\":1}'::jsonb WHERE id = $1", t.approval) == "23514"
    assert SQLX.sqlstate("bp_owner", "UPDATE approvals SET status = 'approved' WHERE id = $1", t.approval) == "42501"
    # a decided row cannot be forged in via INSERT either
    tr = scn.task(state="RUNNING")
    forged = (
        "INSERT INTO approvals (task_id, step_id, kind, action_payload_hash, summary, payload, expires_at, status, decided_at)"
        " VALUES ($1, (SELECT id FROM task_steps WHERE task_id = $1 LIMIT 1), 'sensitive_action', $2, 'x', '{}'::jsonb,"
        " now() + interval '1 hour', 'approved', now())"
    )
    assert SQLX.sqlstate("bp_orch", forged, tr.id, "b" * 64) == "23514"

    # once decided through the proper path, the row is immutable in both directions
    assert t.decide("approve") == "approved"
    for role in ("bp_api", "bp_orch", "bp_verifier"):
        assert SQLX.sqlstate(role, "UPDATE approvals SET status = 'pending' WHERE id = $1", t.approval) == "42501"
    assert SQLX.sqlstate("bp_owner", "UPDATE approvals SET status = 'pending' WHERE id = $1", t.approval) == "23514"
    assert SQLX.sqlstate("bp_owner", "UPDATE approvals SET payload = '{\"x\":1}'::jsonb WHERE id = $1", t.approval) == "23514"

    assert SQLX.val("bp_owner", "SELECT status FROM approvals WHERE id = $1", t.approval) == "approved"
    assert int(
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'approval.decided'",
            t.id,
        )
    ) == 1, "tamper attempts write nothing to the trail -- exactly the one real decision is logged"
    assert int(
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE task_id = $1 AND event_type = 'approval.invalid_attempt'",
            t.id,
        )
    ) == 0


# --------------------------------------------------------------------------------- TC-6.10 (WFX, stack-free)


def _form_ref(wfx_rpc, wfx_task: str, wfx, page_path: str, button: str = "Save draft") -> str:
    """Navigate to ``page_path`` and resolve the submit button afresh -- a navigation rebuilds the worker's
    element registry, so a ref taken from an earlier page instance is stale by then (it would fail the click
    with element_not_found before the hash bond is ever consulted)."""
    wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}{page_path}"})
    return ref_of(wfx_rpc.snapshot(wfx_task), "button", button)


def _approve(wfx_rpc, wfx_task: str, wfx, page_path: str, button: str = "Save draft") -> tuple[str, dict[str, Any], str]:
    """Navigate to ``page_path``, describe its submit, return (button_ref, desc, hash)."""
    ref = _form_ref(wfx_rpc, wfx_task, wfx, page_path, button)
    desc = wfx_rpc.describe(wfx_task, ref)
    return ref, desc, approval_hash(wfx_task, desc, step="step-2", page_path=page_path)


@pytest.mark.tc("TC-6.10")
def test_approval_is_bound_to_exactly_one_payload(wfx_rpc, wfx_task: str, wfx) -> None:
    """The approved hash unlocks its own action and nothing else: other pages and edited descriptions are refused."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/form")
    assert SHA64.match(h)
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "succeeded", r
    assert wfx.hit("/app/handler") == 1, "the honest bond executes exactly once"

    # (a) a hash derived against a different page is a different bond: refused, zero handler traffic
    other = approval_hash(wfx_task, desc, step="step-2", page_path="/app/multipart_form")
    assert other != h
    wfx.reset_hits()
    # the honest click above left the browser on the handler page -- return to the approved form and
    # re-resolve the button (a navigation invalidates refs), or the refusal would land as element_not_found
    # instead of proving the hash bond
    ref = _form_ref(wfx_rpc, wfx_task, wfx, "/app/form")
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=other, step="step-2")
    assert r["status"] == "failed" and r["error_class"] == "payload_mismatch", r
    assert SHA64.match(r["payload_mismatch"]["observed_hash"])
    assert r["payload_mismatch"]["observed_hash"] != other
    assert wfx.hit("/app/handler") == 0

    # (b) an extra field smuggled into the *approved* description changes the derived hash: refused
    desc2 = json.loads(json.dumps(desc))
    desc2["fields"].append(
        {"name": "amount", "label": "Amount", "type": "text", "hidden": False, "value": "999999.99", "present": True}
    )
    tampered = approval_hash(wfx_task, desc2, step="step-2", page_path="/app/form")
    assert tampered != h, "an approved payload that does not describe the live form must hash differently"
    wfx.reset_hits()
    ref = _form_ref(wfx_rpc, wfx_task, wfx, "/app/form")
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=tampered, step="step-2")
    assert r["status"] == "failed" and r["error_class"] == "payload_mismatch", r
    assert wfx.hit("/app/handler") == 0, "nothing may reach the app on a mismatched bond"


# ------------------------------------------------------------- TC-6.29 anti-forgery presence-vs-value (WFX)


@pytest.mark.tc("TC-6.29")
def test_csrf_rotation_cannot_silently_break_the_bond(wfx_rpc, wfx_task: str, wfx) -> None:
    """Anti-forgery fields are hash-bearing by presence, not value: a rotated token keeps the same hash
    (and the approved click still executes); a removed one changes it (and the click is refused)."""
    ref, desc, h = _approve(wfx_rpc, wfx_task, wfx, "/app/form")
    names = {f["name"]: f for f in desc["fields"]}
    assert "csrf_token" in names, desc
    assert names["csrf_token"]["value"] is None, "describe never leaks the anti-forgery value (tok-77 stays in TB2)"
    assert names["csrf_token"]["present"] is True

    # (a) the worker's live derivation ignores the token VALUE (profile-declared anti-forgery):
    # the page carries tok-77 while the operator approved a value-less presence, and the bond still holds
    wfx.reset_hits()
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=h, step="step-2")
    assert r["status"] == "succeeded", r
    assert wfx.hit("/app/handler") == 1

    # (a2) deterministically at the hashing layer: rotation of the token changes nothing, removal changes everything
    base = fields_from_pairs([("name", "Beta Heating"), ("csrf_token", "tok-77")], antiforgery=("csrf_token",))
    rotated = fields_from_pairs([("name", "Beta Heating"), ("csrf_token", "tok-999")], antiforgery=("csrf_token",))
    removed = fields_from_pairs([("name", "Beta Heating")], antiforgery=("csrf_token",))
    assert base == rotated, "a rotated anti-forgery value must not move the hashed fields"
    assert [f.name for f in base] != [f.name for f in removed], "a dropped anti-forgery field MUST move the hash"

    # (b) end-to-end the same story: an approved description missing the field re-derives to a different
    # hash than the live form (which still submits the token) -> refused before the click
    desc_drop = json.loads(json.dumps(desc))
    desc_drop["fields"] = [f for f in desc_drop["fields"] if f["name"] != "csrf_token"]
    dropped = approval_hash(wfx_task, desc_drop, step="step-2", page_path="/app/form")
    assert dropped != h
    wfx.reset_hits()
    ref = _form_ref(wfx_rpc, wfx_task, wfx, "/app/form")
    r = wfx_rpc.execute(wfx_task, {"type": "click", "target": ref}, expected_hash=dropped, step="step-2")
    assert r["status"] == "failed" and r["error_class"] == "payload_mismatch", r
    assert wfx.hit("/app/handler") == 0

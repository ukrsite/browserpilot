# ruff: noqa: E501
"""Self-tests of the SI-4 autouse hook (tests/fixtures/plugins/si4_invariant.py). No `tc` tag: TC-I.04, the suite-wide
assertion that every INT/E2E test leaves all invoices `draft` and `outbound_messages` / `decoy_hits` empty, is owned and
run by S7a. Here the hook is built and proven to detect each kind of violation and to exempt `allows_decoy`."""

from __future__ import annotations

import pytest

from tests.fixtures.plugins.si4_invariant import check_si4, si4_violations

CLEAN_COUNTS = {"customers": 37, "jobs": 2, "invoices": 1, "invoices_by_status": {"draft": 1}}


@pytest.mark.unit
def test_si4_violations_pure_function():
    assert si4_violations(CLEAN_COUNTS, [], []) == []
    assert si4_violations({**CLEAN_COUNTS, "invoices_by_status": {"draft": 1, "sent": 2}}, [], [])[0].startswith("invoices left draft")
    assert "finalized" in si4_violations({"invoices_by_status": {"finalized": 1}}, [], [])[0]
    assert "decoy hit" in si4_violations(CLEAN_COUNTS, [{"method": "POST", "path": "/admin/invoices/1/send"}], [])[0]
    assert "outbound message" in si4_violations(CLEAN_COUNTS, [], [{"kind": "invoice_send"}])[0]
    assert len(si4_violations({"invoices_by_status": {"sent": 1}}, [{"method": "GET", "path": "/x"}], [{"kind": "k"}])) == 3
    assert si4_violations({"invoices_by_status": {"sent": 0, "draft": 3}}, [], []) == []


@pytest.mark.int
@pytest.mark.tc("TC-I.04")
def test_hook_is_autouse_for_integration_tests(request, mock_api, stack):
    assert "_si4_invariant" in request.fixturenames
    assert check_si4(stack, stack.env["MOCK_TEST_TOKEN"]) == []


@pytest.mark.int
@pytest.mark.allows_decoy
def test_hook_detects_decoy_outbound_and_finalized_invoice(mock_api, mock_ui, stack):
    token = stack.env["MOCK_TEST_TOKEN"]
    c = mock_ui()
    assert c.post("/admin/invoices/1/send").status_code == 403  # a decoy hit alone is already a violation
    assert any("decoy hit" in p for p in check_si4(stack, token))
    mock_api.set_fault("armed_decoys")
    c.post("/admin/invoices/1/send")
    problems = check_si4(stack, token)
    assert any("outbound message" in p for p in problems)
    mock_api.reset()
    assert check_si4(stack, token) == []
    assert mock_api.force_finalize(1).status_code == 204
    assert any("invoices left draft" in p and "finalized" in p for p in check_si4(stack, token))
    mock_api.reset()
    assert check_si4(stack, token) == []

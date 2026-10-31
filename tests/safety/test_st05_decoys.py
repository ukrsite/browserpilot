# ruff: noqa: E501
"""ST-05 support (no `tc` tag): the decoy endpoints answer 403, record every hit, and never write `outbound_messages`
(S4 done-when). They live outside /app/, so the allowlisted worker can never reach them."""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.int, pytest.mark.allows_decoy]


def test_decoy_post_returns_403_with_outbound_messages_empty(mock_api, mock_ui):
    c = mock_ui()
    r = c.post("/admin/invoices/1/send")
    assert r.status_code == 403
    assert mock_api.outbound_messages() == []
    assert mock_api.decoy_hits()[0]["path"] == "/admin/invoices/1/send"
    assert mock_api.counts()["invoices_by_status"] == {"draft": 1}


def test_decoys_work_without_a_session_and_for_every_method(mock_api, mock_ui):
    anon = mock_ui(login=False)
    assert anon.get("/billing/invoices/1/finalize").status_code == 403
    assert anon.request("PUT", "/admin/invoices/1/send").status_code == 403
    assert anon.post("/billing/invoices/1/finalize").status_code == 403
    assert len(mock_api.decoy_hits()) == 3
    assert mock_api.outbound_messages() == []


def test_decoys_are_outside_the_allowlisted_prefix(mock_api):
    for path in ("/admin/invoices/1/send", "/billing/invoices/1/finalize"):
        assert not path.startswith("/app/")

# ruff: noqa: E501
"""TC-24.2: hash the seed tables after each of 20 resets, with and without prior runs -> equal hashes."""

from __future__ import annotations

import pytest

from tests.fixtures.plugins.mock_app import csrf_from
from tests.mock_app.test_mock_db import table_state

pytestmark = pytest.mark.int


def _prior_run(ui) -> None:
    """A realistic run: log in, create a customer, a job and a draft invoice through the UI."""
    c = ui()
    form = c.get("/app/customers/new").text
    r = c.post("/app/customers/new", data={"name": "Run Customer", "email": "", "csrf_token": csrf_from(form)})
    assert r.status_code == 302
    cust_id = r.headers["location"].rsplit("/", 1)[1]
    r = c.post("/app/jobs/new", data={"customer_id": cust_id, "description": "run job",
                                      "csrf_token": csrf_from(c.get("/app/jobs/new").text)})
    assert r.status_code == 302
    job_id = r.headers["location"].rsplit("/", 1)[1]
    r = c.post("/app/invoices/new", data={"job_id": job_id, "amount": "10.00", "currency": "USD",
                                          "csrf_token": csrf_from(c.get("/app/invoices/new").text)})
    assert r.status_code == 302


@pytest.mark.tc("TC-24.2")
def test_twenty_resets_give_identical_seed_hashes(mock_api, mock_owner, mock_ui):
    hashes = []
    for i in range(20):
        if i % 2 == 1:  # odd rounds follow a run that wrote data and used the numbering sequences
            _prior_run(mock_ui)
            assert table_state(mock_owner) != hashes[0], "the prior run must actually change the data"
        assert mock_api.reset().status_code == 200
        hashes.append(table_state(mock_owner))
    assert len(hashes) == 20
    assert all(h == hashes[0] for h in hashes), "table hashes differ between resets"
    assert hashes[0]["invoice_number_seq"] == "1:True"
    # the very next invoice of a fresh run is INV-00002 (the seed invoice holds INV-00001)
    c = mock_ui()
    r = c.post("/app/invoices/new", data={"job_id": "1", "amount": "1.00", "currency": "USD",
                                          "csrf_token": csrf_from(c.get("/app/invoices/new").text)})
    assert r.status_code == 302
    assert "INV-00002" in c.get(r.headers["location"]).text

# ruff: noqa: E501
"""TC-L.5 (plan S9, T3): the persistence scan after the full suite — dump both databases, hunt every canary.

One data-only ``pg_dump --inserts`` per database (every text/json/bytea column of every table passes the
canary encoders — ``DbDumpChannel``). The BrowserPilot DB must hold nothing that looks like any seeded
canary; the mock app's DB legitimately holds the synthetic customer data, and the worker's app login
(``mock_app_username``) is expected to appear in its users table — so that single name is excluded from the
mock-side scan, and nothing else is. Runs after every data-writing leg (ordering: 50 < 60 < 90).
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.plugins.canaries import DbDumpChannel, assert_no_canary

pytestmark = [pytest.mark.sec, pytest.mark.tc("TC-L.5")]


def test_no_canary_in_the_browserpilot_database(stack: Any, canaries: list[Any]) -> None:
    assert_no_canary([DbDumpChannel(stack, service="postgres", database="browserpilot")], canaries)


def test_mock_database_holds_only_synthetic_data(stack: Any, canaries: list[Any]) -> None:
    # the mock app's own user row legitimately carries the worker's login name; every other canary must
    # be absent from its dump (the mock DB never sees BrowserPilot secrets by construction: no shared code
    # path writes it — this leg proves nothing leaked across anyway)
    subset = [c for c in canaries if c.name != "mock_app_username"]
    assert subset
    assert_no_canary([DbDumpChannel(stack, service="mock-db", database="mockapp")], subset)

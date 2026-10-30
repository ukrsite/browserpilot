from datetime import UTC, datetime, timedelta

import pytest
from browserpilot.domain.verification_rules import (
    created_in_window,
    exists_unique,
    id_matches_created,
    overall_pass,
    verify_customer,
)

pytestmark = pytest.mark.unit
T0 = datetime(2026, 10, 30, 14, 0, 0, tzinfo=UTC)
T1 = T0 + timedelta(seconds=10)


def test_exists_unique() -> None:
    assert exists_unique(1).status == "pass"
    assert exists_unique(0).status == "fail"
    assert exists_unique(2).status == "fail"


def test_id_matches_created() -> None:
    assert id_matches_created("5", [{"id": "5"}]).status == "pass"
    assert id_matches_created("5", [{"id": "6"}]).status == "fail"
    assert id_matches_created("5", [{"id": "5"}, {"id": "6"}]).status == "fail"
    assert id_matches_created("5", []).status == "fail"


def test_created_in_window_inclusive_and_tz() -> None:
    assert created_in_window("2026-10-30T14:00:05.000000Z", T0, T1).status == "pass"
    assert created_in_window("2026-10-30T14:00:00Z", T0, T1).status == "pass"
    assert created_in_window("2026-10-30T14:00:10Z", T0, T1).status == "pass"
    assert created_in_window("2026-10-30T13:59:59Z", T0, T1).status == "fail"
    assert created_in_window("2026-10-30T14:00:11Z", T0, T1).status == "fail"
    assert created_in_window("2026-10-30T14:00:05", T0, T1).status == "fail"  # naive
    assert created_in_window("garbage", T0, T1).status == "fail"
    assert created_in_window("2026-10-30T16:00:05+02:00", T0, T1).status == "pass"


def test_verify_customer_full_pass() -> None:
    out = verify_customer("beta heating", [{"id": "5", "name": "Beta  Heating"}], "5",
                          "2026-10-30T14:00:05Z", T0, T1)  # fmt: skip
    assert [o.check for o in out] == ["exists_unique", "id_matches_created", "created_in_window"]
    assert overall_pass(out)


def test_verify_customer_reuse_has_no_created_checks() -> None:
    out = verify_customer(
        "beta heating", [{"id": "5", "name": "Beta Heating"}], None, None, None, None
    )
    assert [o.check for o in out] == ["exists_unique"]


def test_verify_customer_duplicate_fails() -> None:
    rows = [{"id": "5", "name": "Beta Heating"}, {"id": "6", "name": "beta heating"}]
    out = verify_customer("beta heating", rows, "5", "2026-10-30T14:00:05Z", T0, T1)
    assert not overall_pass(out)
    assert not overall_pass([])

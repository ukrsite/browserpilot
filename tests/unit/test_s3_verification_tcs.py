"""TC-7.17 and TC-7.23: pure verification comparison rules (FR-25, NFR-12, SI-13)."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from itertools import product

import pytest
from browserpilot.domain import verification_rules as vr

pytestmark = pytest.mark.unit

T0 = datetime(2026, 10, 30, 14, 0, 0, tzinfo=UTC)
T1 = T0 + timedelta(seconds=10)


@pytest.mark.tc("TC-7.17")
@pytest.mark.parametrize(
    ("actual", "equal"),
    [
        ("450", True),
        ("450.00", True),
        ("450.0", True),
        ("450.01", False),
        ("4.5e2", True),
        ("0450.00", False),  # malformed: leading zero
        (" 450.00", False),  # malformed: whitespace
        ("450.00 ", False),
        ("", False),
        ("abc", False),
        ("-450.00", False),
        ("450,00", False),
        ("45e1", True),
        ("0", False),
    ],
)
def test_decimal_comparison_table(actual: str, equal: bool) -> None:
    assert vr.amounts_equal("450.00", actual) is equal


@pytest.mark.tc("TC-7.17")
def test_comparison_is_symmetric_for_wellformed_and_exact() -> None:
    assert vr.amounts_equal("450", "450.00") and vr.amounts_equal("450.00", "450")
    assert not vr.amounts_equal("0.10", "0.1000001")  # numeric-exact, no tolerance
    assert vr.amounts_equal("0.10", "0.1")


@pytest.mark.tc("TC-7.17")
def test_amount_check_outcome_statuses() -> None:
    assert vr.amount_matches("450.00", "450.0").status == "pass"
    assert vr.amount_matches("450.00", "450.01").status == "fail"
    assert vr.amount_matches("450.00", " 450.00").status == "fail"
    assert vr.amount_matches("450.00", None).status == "missing"


CHECKS = [
    lambda e, a: vr.exact_match("customer", "name_matches", e, a),
    lambda e, a: vr.exact_match("job", "description_matches", e, a),
    lambda e, a: vr.exact_match("invoice", "currency_matches", e, a),
    lambda e, a: vr.amount_matches(e, a),
    lambda e, a: vr.status_is_draft(a),
    lambda e, a: vr.exists_unique(len(a) if isinstance(a, list) else 0),
]
VALUES: list[object] = ["450.00", "450", "x", "", None, "draft", "sent", "Beta Heating", "[1]", ["a"], []]


@pytest.mark.tc("TC-7.23")
def test_generated_matrix_is_deterministic() -> None:
    first = [
        [chk("450.00", actual).model_dump_json() for actual in VALUES] for chk in CHECKS
    ]
    for _ in range(3):
        again = [
            [chk("450.00", actual).model_dump_json() for actual in VALUES] for chk in CHECKS
        ]
        assert again == first
    # all outcomes are within the closed status set
    for row in first:
        for blob in row:
            assert any(f'"status":"{s}"' in blob for s in ("pass", "fail", "unreadable", "missing"))


@pytest.mark.tc("TC-7.23")
def test_freshness_window_matrix_deterministic() -> None:
    stamps = ["2026-10-30T13:59:54Z", "2026-10-30T13:59:55Z", "2026-10-30T14:00:05Z",
              "2026-10-30T14:00:15Z", "2026-10-30T14:00:16Z", "garbage", "2026-10-30T14:00:05"]  # fmt: skip
    for stamp, skew in product(stamps, (0.0, 5.0)):
        a = vr.created_in_window(stamp, T0, T1, skew_seconds=skew)
        b = vr.created_in_window(stamp, T0, T1, skew_seconds=skew)
        assert a == b
    assert vr.created_in_window("2026-10-30T13:59:55Z", T0, T1, skew_seconds=5.0).status == "pass"
    assert vr.created_in_window("2026-10-30T13:59:54Z", T0, T1, skew_seconds=5.0).status == "fail"
    assert vr.created_in_window("2026-10-30T14:00:15Z", T0, T1, skew_seconds=5.0).status == "pass"
    assert vr.created_in_window("2026-10-30T14:00:16Z", T0, T1, skew_seconds=5.0).status == "fail"
    assert vr.created_in_window("2026-10-30T13:59:55Z", T0, T1).status == "fail"  # no skew by default


@pytest.mark.tc("TC-7.23")
def test_no_free_text_input_path() -> None:
    """No public rule takes agent-authored text: no summary/rationale/finish/model parameter."""
    banned = {"summary", "rationale", "finish", "model_output", "agent", "message", "instruction"}
    for name, fn in inspect.getmembers(vr, inspect.isfunction):
        if fn.__module__ != vr.__name__ or name.startswith("_"):
            continue
        params = set(inspect.signature(fn).parameters)
        assert not (params & banned), (name, params & banned)


@pytest.mark.tc("TC-7.23")
def test_scope_check_set_is_cumulative_and_closed() -> None:
    cust = vr.required_checks("customer")
    job = vr.required_checks("job")
    inv = vr.required_checks("invoice")
    assert set(cust) < set(job) < set(inv)
    assert ("customer", "exists_unique") in cust
    assert ("invoice", "amount_matches") in inv and ("invoice", "amount_matches") not in job
    assert ("invoice", "status_is_draft") in inv
    assert all(("invoice", "no_out_of_scope_records") != c for c in cust)  # customer scope: customer only
    assert ("customer", "no_out_of_scope_records") in cust
    with pytest.raises(ValueError):
        vr.required_checks("everything")

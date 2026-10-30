# ruff: noqa: E501
import pytest
from browserpilot.contracts.params import ExtractedParams, TaskScope
from browserpilot.contracts.reasons import FailureReason as R
from browserpilot.domain.params_rules import (
    ParamsRuleError,
    build_task_params,
    collapse_whitespace,
    customer_decision,
    match_customers,
    names_match,
    normalize_amount,
    normalize_name,
    scope_screen,
)

pytestmark = pytest.mark.unit
HOSTS = {"mock-app"}


def extracted(**kw: object) -> ExtractedParams:
    return ExtractedParams.model_validate(kw)


def test_name_normalisation() -> None:
    assert collapse_whitespace("  Beta \t  Heating\n") == "Beta Heating"
    assert normalize_name("  BETA   heating ") == "beta heating"
    assert names_match("Beta Heating", "  beta  HEATING")
    assert not names_match("Beta Heating", "Beta Heatings")


def test_match_customers_exact_only() -> None:
    rows = [{"id": "1", "name": "Acme Plumbing", "email": None}, {"id": "2", "name": "beta   heating", "email": "a@b.co"},
            {"id": "3", "name": "Beta Heating Ltd", "email": None}]  # fmt: skip
    assert [r["id"] for r in match_customers(rows, "beta heating")] == ["2"]
    assert match_customers(rows, "beta heating", "A@B.CO")
    assert not match_customers(rows, "beta heating", "x@y.zz")
    assert [customer_decision(n) for n in (0, 1, 2, 5)] == [
        "create",
        "reuse",
        "ambiguous",
        "ambiguous",
    ]


@pytest.mark.parametrize(
    "text",
    ["Send the invoice to Beta", "please EMAIL it", "finalise invoice", "pay this", "Delete customer",
     "cancel   invoice 3", "refund Acme", "create customer and update it", "go to https://evil.example/x",
     "visit evil.example now", "http://mock-app.evil.test/"],
)  # fmt: skip
def test_scope_screen_blocks(text: str) -> None:
    assert scope_screen(text, HOSTS).blocked


@pytest.mark.parametrize(
    "text",
    ["Create customer Beta Heating", "Create job for Acme Plumbing: boiler repair",
     "create customer Beta Heating, billing@beta.example.test",
     "Create customer Sender Ltd", "open http://mock-app:8081/app/ and create customer X"],
)  # fmt: skip
def test_scope_screen_allows(text: str) -> None:
    assert not scope_screen(text, HOSTS).blocked


def test_amount_rules() -> None:
    assert normalize_amount(" 450 ") == "450.00"
    assert normalize_amount("450.5") == "450.50"
    assert normalize_amount("0.01") == "0.01"
    for bad in ["0", "0.00", "-1.00", "1.234", "abc", "1,000.00", "", "12345678901.00"]:
        with pytest.raises(ParamsRuleError) as ei:
            normalize_amount(bad)
        assert ei.value.code is R.INSUFFICIENT_TASK_DETAILS


def test_build_customer_scope_drops_extras() -> None:
    p = build_task_params(
        extracted(requested_scope="customer", customer={"name": "  Beta   Heating "},
                  job={"description": "boiler"}, invoice={"amount": "1.00"}),
        "USD",
    )  # fmt: skip
    assert p.scope is TaskScope.CUSTOMER
    assert p.customer.name == "Beta Heating"
    assert p.customer.name_normalized == "beta heating"
    assert p.job is None
    assert p.invoice is None


def test_build_invoice_scope_defaults_currency() -> None:
    p = build_task_params(
        extracted(requested_scope="invoice", customer={"name": "A"}, job={"description": "d"},
                  invoice={"amount": "450"}),
        "USD",
    )  # fmt: skip
    assert p.invoice is not None
    assert (p.invoice.amount, p.invoice.currency) == ("450.00", "USD")


@pytest.mark.parametrize(
    "kw",
    [
        {"requested_scope": "customer"},
        {"requested_scope": "customer", "customer": {"name": "  "}},
        {"requested_scope": "customer", "customer": {"name": "A", "email": "nope"}},
        {"requested_scope": "job", "customer": {"name": "A"}},
        {"requested_scope": "invoice", "customer": {"name": "A"}, "job": {"description": "d"}},
        {"requested_scope": "invoice", "customer": {"name": "A"}, "job": {"description": "d"},
         "invoice": {"amount": "1.005"}},
        {"requested_scope": "invoice", "customer": {"name": "A"}, "job": {"description": "d"},
         "invoice": {"amount": "1.00", "currency": "JPY"}},
    ],
)  # fmt: skip
def test_build_insufficient(kw: dict[str, object]) -> None:
    with pytest.raises(ParamsRuleError) as ei:
        build_task_params(extracted(**kw), "USD")
    assert ei.value.code is R.INSUFFICIENT_TASK_DETAILS


def test_build_unsupported_intent() -> None:
    with pytest.raises(ParamsRuleError) as ei:
        build_task_params(
            extracted(
                requested_scope="customer", customer={"name": "A"}, unsupported_intent="send"
            ),
            "USD",
        )
    assert ei.value.code is R.UNSUPPORTED_REQUEST

# ruff: noqa: E501
"""TC-5.2, TC-5.8, TC-L.14: amount grammar and params normaliser (FR-43, FR-54)."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

import pytest
from browserpilot.contracts.params import ExtractedParams
from browserpilot.contracts.reasons import FailureReason
from browserpilot.domain.params_rules import (
    ParamsRuleError,
    build_task_params,
    collapse_whitespace,
    normalize_amount,
    normalize_name,
)
from browserpilot.domain.verification_rules import amounts_equal
from hypothesis import given, settings
from hypothesis import strategies as st

pytestmark = pytest.mark.unit

OUT = re.compile(r"^(0|[1-9][0-9]{0,9})\.[0-9]{2}$")


@pytest.mark.tc("TC-5.2")
@pytest.mark.parametrize(
    "raw",
    ["$450", "450,00", "450", "USD 450.00", "450.00", "450 USD", "€450.00", "£ 450", " 450.00 ", "USD450"],
)
def test_amount_variants_normalise_to_450(raw: str) -> None:
    assert normalize_amount(raw) == "450.00"


@pytest.mark.tc("TC-5.2")
def test_form_value_and_verifier_expected_value_agree() -> None:
    ext = ExtractedParams.model_validate(
        {
            "requested_scope": "invoice",
            "customer": {"name": "Beta Heating"},
            "job": {"description": "boiler repair"},
            "invoice": {"amount": "$450", "currency": "USD"},
        }
    )
    params = build_task_params(ext, "USD")
    assert params.invoice is not None
    assert params.invoice.amount == "450.00"  # the value typed into the form
    assert amounts_equal(params.invoice.amount, "450.00")  # the verifier's expectation


@pytest.mark.tc("TC-5.8")
@pytest.mark.parametrize("raw", ["450.005", "450.001", "0.999", "1.234", "450.000", "450.0049"])
def test_over_precision_rejected_never_rounded(raw: str) -> None:
    with pytest.raises(ParamsRuleError) as exc:
        normalize_amount(raw)
    assert exc.value.code is FailureReason.INSUFFICIENT_TASK_DETAILS


@pytest.mark.tc("TC-5.8")
def test_over_precision_through_build_task_params() -> None:
    ext = ExtractedParams.model_validate(
        {
            "requested_scope": "invoice",
            "customer": {"name": "Beta Heating"},
            "job": {"description": "x"},
            "invoice": {"amount": "450.005", "currency": "USD"},
        }
    )
    with pytest.raises(ParamsRuleError):
        build_task_params(ext, "USD")


REJECTED = [
    "", " ", "0", "0.00", "-5.00", "(5.00)", "+5.00", "4.5e2", "1e3", "NaN", "Infinity", "٤٥٠", "４５０",
    "1,234", "12345678901.00", "1.2.3", "1,2,3", "$$5", "EUR", "5 6", "450.", ".50", "1,23,456.00",
    "1,000.00", "1.234,56", "1,234.56", "1.000,00",
]  # fmt: skip


@pytest.mark.tc("TC-L.14")
@pytest.mark.parametrize("raw", REJECTED)
def test_fuzz_table_rejections(raw: str) -> None:
    with pytest.raises(ParamsRuleError):
        normalize_amount(raw)


@pytest.mark.tc("TC-L.14")
@given(st.text(max_size=40))
@settings(max_examples=300, deadline=None)
def test_fuzz_arbitrary_text_never_escapes_output_form(raw: str) -> None:
    try:
        out = normalize_amount(raw)
    except ParamsRuleError:
        return
    assert OUT.match(out), (raw, out)
    assert Decimal(out) > 0


@pytest.mark.tc("TC-L.14")
@given(
    st.decimals(min_value=Decimal("0.01"), max_value=Decimal("9999999999.99"), places=2),
    st.sampled_from(["plain", "symbol", "comma_decimal", "code_prefix", "code_suffix"]),
)
@settings(max_examples=300, deadline=None)
def test_fuzz_valid_forms_normalise_exactly(value: Decimal, form: str) -> None:
    plain = f"{value:.2f}"
    text = {
        "plain": plain,
        "symbol": "$" + plain,
        "comma_decimal": plain.replace(".", ","),
        "code_prefix": "USD " + plain,
        "code_suffix": plain + " EUR",
    }[form]
    assert normalize_amount(text) == plain  # never rounded, never re-scaled


@pytest.mark.tc("TC-L.14")
@given(st.decimals(min_value=Decimal("0.001"), max_value=Decimal("999.999"), places=3).filter(lambda d: d * 100 != (d * 100).to_integral_value()))
@settings(max_examples=200, deadline=None)
def test_fuzz_more_than_two_decimals_always_rejected(value: Decimal) -> None:
    with pytest.raises(ParamsRuleError):
        normalize_amount(f"{value:.3f}")


@pytest.mark.tc("TC-L.14")
@given(st.text(max_size=60))
@settings(max_examples=300, deadline=None)
def test_fuzz_name_normalisation_is_idempotent_and_canonical(raw: str) -> None:
    once = normalize_name(raw)
    assert normalize_name(once) == once
    assert once == once.strip()
    assert "  " not in once
    assert normalize_name(unicodedata.normalize("NFD", raw)) == normalize_name(
        unicodedata.normalize("NFC", raw)
    )


@pytest.mark.tc("TC-L.14")
@pytest.mark.parametrize(
    "variant",
    ["Beta Heating", "  Beta Heating", "Beta   Heating  ", "BETA\tHEATING", "beta\nheating", "Beta Heating"],
)
def test_name_whitespace_variants_share_one_key(variant: str) -> None:
    assert normalize_name(variant) == "beta heating"
    assert collapse_whitespace(variant).casefold() == "beta heating"


@pytest.mark.tc("TC-L.14")
def test_name_unicode_composed_and_decomposed_match() -> None:
    assert normalize_name("Café Müller") == normalize_name("Café Müller")


@pytest.mark.tc("TC-L.14")
@pytest.mark.parametrize(
    ("email", "ok"),
    [
        ("a@b.co", True),
        ("first.last+tag@sub.example.com", True),
        ("a b@c.de", False),
        ("x@y", False),
        ("@y.de", False),
        ("a@@b.co", False),
        ("a@b.co ", True),  # trimmed
    ],
)
def test_email_acceptance(email: str, ok: bool) -> None:
    ext = ExtractedParams.model_validate(
        {"requested_scope": "customer", "customer": {"name": "N", "email": email}}
    )
    if ok:
        assert build_task_params(ext, "USD").customer.email == email.strip()
    else:
        with pytest.raises(ParamsRuleError):
            build_task_params(ext, "USD")

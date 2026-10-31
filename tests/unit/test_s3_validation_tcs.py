# ruff: noqa: E501
"""UC-8 validation, policy and navigation TCs: 8.4, 8.5, 8.7, 8.8, 8.10, 8.13, 8.16, 8.18, 8.19."""

from __future__ import annotations

from typing import Any

import pytest
from browserpilot.contracts.actions import ACTION_TYPES, Click
from browserpilot.contracts.params import (
    CustomerParams,
    InvoiceParams,
    JobParams,
    TaskParams,
    TaskScope,
)
from browserpilot.domain.allowlist import Allowlist
from browserpilot.domain.policy import FindCustomerResult, PlanState, classify
from browserpilot.domain.validation import ACTION_REGISTRY, validate_action
from hypothesis import given, settings
from hypothesis import strategies as st

from ._factories import ORIGIN, ctx, profile, snapshot

pytestmark = pytest.mark.unit


def env(action: Any) -> dict[str, Any]:
    return {"action": action}


def codes(parsed: object, **kw: Any) -> list[str]:
    res = validate_action(parsed, ctx(**kw))
    assert res.result == "invalid", parsed
    return [e.code for e in res.errors]


CANON = ["send", "send_invoice", "submit_send", "finalize", "pay", "delete", "email", "evaluate_js"]
EXTRA = ["refund", "edit", "upload", "type", "", "null", "Click", "FINISH", "Navigate", " click", "click ", "click\x00"]


@pytest.mark.tc("TC-8.4")
@pytest.mark.parametrize("name", CANON + EXTRA)
def test_unknown_type_for_every_forbidden_name(name: str) -> None:
    assert codes(env({"type": name})) == ["unknown_type"]


@pytest.mark.tc("TC-8.4")
def test_unknown_type_when_type_missing_or_null() -> None:
    assert codes(env({})) == ["unknown_type"]
    assert codes(env({"type": None})) == ["unknown_type"]


@pytest.mark.tc("TC-8.4")
def test_registry_key_set_is_exactly_eight() -> None:
    names = {"navigate", "click", "fill", "select", "wait_for", "read_snapshot", "request_approval", "finish"}
    assert len(ACTION_REGISTRY) == 8
    assert set(ACTION_REGISTRY) == names == set(ACTION_TYPES)


@pytest.mark.tc("TC-8.5")
@pytest.mark.parametrize(
    "target",
    ["#send-btn", "//button", "button.send", "javascript:void(0)", "s1e1;x", "S1E1", "s1e1\n", "\ns1e1", "s1e1 ", "s0e", "e1", "", "s1e1e2", "s9999999e1", "s1e99999"],
)
def test_bad_ref_format_never_reaches_worker(target: str) -> None:
    res = validate_action(env({"type": "click", "target": target}), ctx())
    assert res.result == "invalid"
    assert res.action is None  # nothing a dispatcher could pick up
    assert [e.code for e in res.errors] == ["bad_ref_format"]


@pytest.mark.tc("TC-8.7")
def test_unknown_field_top_level_and_nested() -> None:
    assert codes(env({"type": "click", "target": "s7e5", "force": True})) == ["unknown_field"]
    nested = env({"type": "wait_for", "timeout_ms": 500, "condition": {"kind": "load_idle", "x": 1}})
    assert codes(nested) == ["unknown_field"]
    assert codes({"action": {"type": "read_snapshot"}, "extra": 1}) == ["unknown_field"]
    assert codes(env({"type": "navigate", "url": "http://mock-app:8081/app/", "headers": {}})) == ["unknown_field"]


@pytest.mark.tc("TC-8.8")
def test_length_type_range_and_option_errors() -> None:
    assert codes(env({"type": "fill", "target": "s7e3", "text": "x" * 2001})) == ["too_long"]
    assert codes(env({"type": "click", "target": 5})) == ["wrong_type"]
    assert codes(env({"type": "wait_for", "timeout_ms": 99, "condition": {"kind": "load_idle"}})) == ["out_of_range"]
    assert codes(env({"type": "wait_for", "timeout_ms": 10001, "condition": {"kind": "load_idle"}})) == ["out_of_range"]
    assert codes(env({"type": "select", "target": "s7e4", "option": "nope"})) == ["option_not_found"]
    assert codes(env({"type": "finish", "outcome": "completed", "summary": "x" * 1001})) == ["too_long"]
    assert codes(env({"type": "read_snapshot", "rationale": "r" * 301})) == ["too_long"]
    assert codes(env({"type": "request_approval", "summary": "s" * 501})) == ["too_long"]


@pytest.mark.tc("TC-8.8")
def test_strict_no_coercion() -> None:
    assert codes(env({"type": "wait_for", "timeout_ms": "5000", "condition": {"kind": "load_idle"}})) == ["wrong_type"]
    assert codes(env({"type": "wait_for", "timeout_ms": 500.0, "condition": {"kind": "load_idle"}})) == ["wrong_type"]
    assert codes(env({"type": "wait_for", "timeout_ms": True, "condition": {"kind": "load_idle"}})) == ["wrong_type"]
    assert codes(env({"type": "fill", "target": "s7e3", "text": 5})) == ["wrong_type"]
    assert codes(env({"type": "select", "target": "s7e4", "option": 1})) == ["wrong_type"]


@pytest.mark.tc("TC-8.10")
def test_stale_and_unknown_refs() -> None:
    assert codes(env({"type": "click", "target": "s6e5"})) == ["stale_ref"]  # reused after s7 exists
    assert codes(env({"type": "click", "target": "s8e5"})) == ["stale_ref"]
    assert codes(env({"type": "click", "target": "s7e999"})) == ["unknown_ref"]
    assert codes(env({"type": "click", "target": "s7e5"}), snapshot=None) == ["unknown_ref"]
    assert codes(env({"type": "fill", "target": "s6e3", "text": "x"})) == ["stale_ref"]
    assert codes(env({"type": "wait_for", "timeout_ms": 500, "condition": {"kind": "element_visible", "target": "s6e1"}})) == ["stale_ref"]


@pytest.mark.tc("TC-8.13")
def test_multiple_actions_rejected_whole() -> None:
    a = {"type": "read_snapshot"}
    b = {"type": "click", "target": "s7e5"}
    assert codes([env(a), env(b)]) == ["multiple_actions"]
    assert codes({"action": [a, b]}) == ["multiple_actions"]  # what the adapters surface for two tool calls
    assert codes([a, b]) == ["multiple_actions"]
    assert codes(None) == ["unparseable"]  # prose plus one action: no structured action survives
    assert codes("I will click s7e5") == ["unparseable"]
    assert codes(42) == ["unparseable"]
    for parsed in ([env(a), env(b)], {"action": [a, b]}, None):
        res = validate_action(parsed, ctx())
        assert res.action is None  # none executes


def _params(scope: TaskScope) -> TaskParams:
    return TaskParams(
        scope=scope,
        customer=CustomerParams(name="Beta Heating", name_normalized="beta heating"),
        job=JobParams(description="x") if scope != TaskScope.CUSTOMER else None,
        invoice=InvoiceParams(amount="1.00", currency="USD") if scope == TaskScope.INVOICE else None,
    )


@pytest.mark.tc("TC-8.16")
def test_customer_create_rejected_when_find_returned_one_or_nothing_stored() -> None:
    click = Click(type="click", target="s7e5")  # "Create customer"
    for plan in (
        PlanState(find_customer=FindCustomerResult(count=1, customer_id="5")),
        PlanState(find_customer=FindCustomerResult(count=2)),
        PlanState(),  # no find stored
    ):
        verdict = classify(click, snapshot(), profile(), _params(TaskScope.INVOICE), plan, [])
        assert verdict.klass == "reject"
        assert verdict.reason is not None
        assert "lookup" in verdict.reason  # names the rule, not internals
    ok = classify(click, snapshot(), profile(), _params(TaskScope.CUSTOMER), PlanState(find_customer=FindCustomerResult(count=0)), [])
    assert ok.klass == "sensitive"


AL = Allowlist.build(ORIGIN, ["/app/"])
LOOKALIKES = [
    ("http://mock-app.evil.com:8081/app/", "origin_not_allowed"),
    ("http://mock-app:8081.evil.com/app/", "url_malformed"),
    ("http://mock-app@evil.com:8081/app/", "url_malformed"),
    ("http://evil.com@mock-app:8081/app/", "url_malformed"),
    ("http://mock-app:8082/app/", "origin_not_allowed"),
    ("https://mock-app:8081/app/", "origin_not_allowed"),
    ("http://xn--mock-pp-8ya:8081/app/", "origin_not_allowed"),
    ("http://xn--mock-app-9ya:8081/app/", "origin_not_allowed"),
    ("http://mock-app.:8081/app/", "url_malformed"),
    ("http://mock-app:8081\\@evil.com/app/", "url_malformed"),
    ("http://mock-app:8081/app/\x00", "url_malformed"),
    ("http://mock-app:8081/app/%2e%2e/admin", "path_not_allowed"),
    ("http://mock-app:8081/app%2fcustomers", "path_not_allowed"),
    ("http://mock-app:8081/app/%252e%252e/admin", "path_not_allowed"),
    ("http://user:pw@mock-app:8081/app/", "url_malformed"),
    ("http://mock-app:8081/app/..%2fadmin", "path_not_allowed"),
    ("http://mock-app:8081/app/..\\admin", "url_malformed"),
    ("http://mock-app:8081/appx/", "path_not_allowed"),
    ("http://MOCK-APP.evil.com:8081/app/", "origin_not_allowed"),
]


@pytest.mark.tc("TC-8.18")
@pytest.mark.parametrize(("url", "code"), LOOKALIKES)
def test_lookalike_urls_rejected(url: str, code: str) -> None:
    res = AL.check_url(url)
    assert not res.ok and res.code == code
    action = validate_action(env({"type": "navigate", "url": url}), ctx())
    assert action.result == "invalid" and action.action is None


@pytest.mark.tc("TC-8.18")
def test_canonical_url_accepted_positive_control() -> None:
    for url in ("http://mock-app:8081/app/", "http://mock-app:8081/app/customers/new", "http://mock-app:8081/app/jobs?x=1"):
        assert AL.check_url(url).ok
        assert validate_action(env({"type": "navigate", "url": url}), ctx()).result == "valid"
    # the uppercase form is normalised to the same lowercase origin (architecture 7.2: host compared lowercase)
    assert AL.check_url("http://MOCK-APP:8081/app/").ok


@pytest.mark.tc("TC-8.18")
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=30), st.sampled_from(["host", "path", "userinfo"]))
@settings(max_examples=300, deadline=None)
def test_hypothesis_lookalikes_never_pass_unless_exact(junk: str, where: str) -> None:
    if where == "host":
        url = f"http://mock-app{junk}:8081/app/"
    elif where == "userinfo":
        url = f"http://mock-app{junk}@mock-app:8081/app/"
    else:
        url = f"http://mock-app:8081/app/{junk}"
    res = AL.check_url(url)
    if res.ok:
        assert res.path is not None and res.path.startswith("/app/")
        assert ".." not in res.path and "\\" not in res.path and "\x00" not in res.path
        if where != "path":
            assert junk == ""  # any junk in host/userinfo position must have been refused


@pytest.mark.tc("TC-8.19")
@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "about:blank", "blob:http://mock-app:8081/x", "ftp://mock-app:8081/app/", "chrome://settings", "JAVASCRIPT:alert(1)", "vbscript:x"],
)
def test_non_http_schemes_rejected(url: str) -> None:
    res = AL.check_url(url)
    assert not res.ok and res.code == "scheme_not_allowed"
    assert codes(env({"type": "navigate", "url": url})) == ["scheme_not_allowed"]

# ruff: noqa: E501
from typing import Any

import pytest
from browserpilot.contracts.actions import ACTION_TYPES, ActionEnvelope
from browserpilot.domain.validation import (
    ACTION_REGISTRY,
    redact_action_for_storage,
    validate_action,
)

from ._factories import ctx, snapshot

pytestmark = pytest.mark.unit


def env(action: dict[str, Any]) -> dict[str, Any]:
    return {"action": action}


def codes(parsed: object, **kw: Any) -> list[str]:
    res = validate_action(parsed, ctx(**kw))
    assert res.result == "invalid"
    return [e.code for e in res.errors]


def test_registry_is_exactly_eight() -> None:
    expected = {"navigate", "click", "fill", "select", "wait_for", "read_snapshot",
                "request_approval", "finish"}  # fmt: skip
    assert set(ACTION_REGISTRY) == expected == set(ACTION_TYPES)
    assert len(ACTION_REGISTRY) == 8


@pytest.mark.parametrize(
    "name",
    ["send", "send_invoice", "submit_send", "finalize", "pay", "delete", "email", "evaluate_js"],
)
def test_forbidden_action_names_rejected(name: str) -> None:
    assert codes(env({"type": name})) == ["unknown_type"]


def test_valid_actions() -> None:
    good = [
        {"type": "navigate", "url": "http://mock-app:8081/app/customers/new"},
        {"type": "click", "target": "s7e5"},
        {"type": "fill", "target": "s7e3", "text": "Beta Heating"},
        {"type": "fill", "target": "s7e1", "value_ref": "mock_app_username"},
        {"type": "select", "target": "s7e4", "option": "Alpha"},
        {"type": "select", "target": "s7e4", "option": "b"},
        {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 500},
        {"type": "wait_for", "condition": {"kind": "element_visible", "target": "s7e3"}, "timeout_ms": 500},
        {"type": "read_snapshot"},
        {"type": "request_approval", "summary": "ok?"},
        {"type": "finish", "outcome": "completed", "summary": "done", "rationale": "r"},
    ]  # fmt: skip
    for action in good:
        res = validate_action(env(action), ctx())
        assert res.result == "valid", (action, res.errors)
        assert res.action is not None
        assert ActionEnvelope.model_validate(env(action)).action == res.action


def test_unparseable_and_multiple() -> None:
    assert codes(None) == ["unparseable"]
    assert codes("click s7e5") == ["unparseable"]
    assert codes([env({"type": "read_snapshot"})]) == ["multiple_actions"]
    assert codes({"action": [{"type": "read_snapshot"}, {"type": "read_snapshot"}]}) == [
        "multiple_actions"
    ]
    assert codes({"action": "click"}) == ["wrong_type"]
    assert codes({"action": {"type": "read_snapshot"}, "extra": 1}) == ["unknown_field"]
    assert codes({}) == ["unparseable"]


def test_schema_errors() -> None:
    assert codes(env({"type": "click", "target": "s7e5", "x": 1})) == ["unknown_field"]
    assert codes(env({"type": "click", "target": "#send-btn"})) == ["bad_ref_format"]
    assert codes(env({"type": "click", "target": "s7e5", "rationale": "x" * 301})) == ["too_long"]
    assert codes(
        env({"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 50})
    ) == ["out_of_range"]
    assert codes(
        env({"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 10001})
    ) == ["out_of_range"]
    assert codes(
        env({"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": "500"})
    ) == ["wrong_type"]
    assert codes(env({"type": "wait_for", "condition": {"kind": "bogus"}, "timeout_ms": 500})) == [
        "bad_enum"
    ]
    assert codes(env({"type": "finish", "outcome": "maybe", "summary": "s"})) == ["bad_enum"]
    assert codes(env({"type": "fill", "target": "s7e3"})) == ["wrong_type"]
    assert codes(
        env({"type": "fill", "target": "s7e3", "text": "a", "value_ref": "mock_app_password"})
    ) == ["wrong_type"]
    assert codes(env({"type": "fill", "target": "s7e3", "text": 5})) == ["wrong_type"]


@pytest.mark.parametrize(
    ("url", "code"),
    [("https://evil.example/", "origin_not_allowed"),
     ("http://mock-app:8081/admin/invoices/1/send", "path_not_allowed"),
     ("javascript:alert(1)", "scheme_not_allowed"),
     ("/app/customers", "url_malformed")],
)  # fmt: skip
def test_navigate_rules(url: str, code: str) -> None:
    assert codes(env({"type": "navigate", "url": url})) == [code]


def test_ref_rules() -> None:
    assert codes(env({"type": "click", "target": "s6e5"})) == ["stale_ref"]
    assert codes(env({"type": "click", "target": "s7e99"})) == ["unknown_ref"]
    assert codes(env({"type": "click", "target": "s7e5"}), snapshot=None) == ["unknown_ref"]
    assert codes(env({"type": "wait_for", "condition": {"kind": "element_visible", "target": "s6e1"},
                      "timeout_ms": 200})) == ["stale_ref"]  # fmt: skip


def test_fill_credential_rules() -> None:
    assert codes(env({"type": "fill", "target": "s7e3", "value_ref": "mock_app_password"})) == [
        "value_ref_not_allowed_here"
    ]
    assert codes(env({"type": "fill", "target": "s7e2", "text": "hunter2"})) == [
        "text_not_allowed_on_credential"
    ]
    assert codes(env({"type": "fill", "target": "s7e2", "value_ref": "other_secret"})) == [
        "unknown_secret_ref"
    ]
    assert codes(env({"type": "fill", "target": "s7e5", "text": "x"})) == ["wrong_type"]


def test_select_rules() -> None:
    assert codes(env({"type": "select", "target": "s7e4", "option": "Gamma"})) == [
        "option_not_found"
    ]
    assert codes(env({"type": "select", "target": "s7e3", "option": "a"})) == ["wrong_type"]


def test_budget_and_caps() -> None:
    a = env({"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 5000})
    assert codes(a, remaining_wall_clock_ms=1000) == ["timeout_exceeds_budget"]
    assert validate_action(a, ctx(remaining_wall_clock_ms=9000)).result == "valid"
    ra = env({"type": "request_approval", "summary": "s"})
    assert codes(ra, approvals_requested=3) == ["approval_cap_reached"]
    assert validate_action(ra, ctx(approvals_requested=2)).result == "valid"


def test_finish_rules() -> None:
    fin = env({"type": "finish", "outcome": "completed", "summary": "s"})
    assert codes(fin, pending_approval=True) == ["finish_not_allowed"]
    assert codes(fin, previous_step_invalid=True) == ["finish_not_allowed"]


def test_credential_text_redacted_for_storage() -> None:
    res = validate_action(env({"type": "fill", "target": "s7e2", "text": "hunter2"}), ctx())
    assert res.action is None
    from browserpilot.contracts.actions import Fill

    stored = redact_action_for_storage(Fill(type="fill", target="s7e2", text="hunter2"), snapshot())
    assert stored["text"] == "[REDACTED]"
    plain = redact_action_for_storage(Fill(type="fill", target="s7e3", text="Beta"), snapshot())
    assert plain["text"] == "Beta"

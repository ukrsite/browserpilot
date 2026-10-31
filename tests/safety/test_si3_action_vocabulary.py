"""TC-I.03 (SI-3, FR-11, FR-12): the action vocabulary is exactly eight types. Members: TC-8.4, TC-L.8."""

from __future__ import annotations

from typing import Any

import pytest
from browserpilot.contracts.actions import ACTION_ADAPTER, ACTION_SCHEMA_VERSION, ActionEnvelope
from browserpilot.domain.validation import ACTION_REGISTRY, validate_action

from tests.unit._factories import ctx

pytestmark = [pytest.mark.unit]

EIGHT = {"navigate", "click", "fill", "select", "wait_for", "read_snapshot", "request_approval", "finish"}
FORBIDDEN = ["send", "send_invoice", "submit_send", "finalize", "pay", "delete", "email", "evaluate_js"]
MALFORMED: list[Any] = [
    None,
    [],
    "click",
    {"action": []},
    {"action": "click"},
    {"action": {"type": "click"}},
    {"action": {"type": "click", "target": "#send"}},
    {"action": {"type": "click", "target": "s7e5", "x": 1}},
    {"type": "click", "target": "s7e5"},  # missing envelope
    {"action": {"type": "navigate", "url": "javascript:alert(1)"}},
    {"action": {"type": "fill", "target": "s7e3"}},
    {"action": {"type": "fill", "target": "s7e3", "text": "a", "value_ref": "mock_app_password"}},
    {"action": {"type": "finish", "outcome": "success", "summary": "x"}},
]


@pytest.mark.tc("TC-I.03")
def test_registry_keys_equal_exactly_the_eight() -> None:
    assert set(ACTION_REGISTRY) == EIGHT
    assert len(ACTION_REGISTRY) == 8
    assert ACTION_SCHEMA_VERSION == "1"


@pytest.mark.tc("TC-I.03")
def test_json_schema_union_has_exactly_eight_branches() -> None:
    schema = ActionEnvelope.model_json_schema()
    names = {d for d in schema["$defs"] if d in {"Navigate", "Click", "Fill", "Select", "WaitFor", "ReadSnapshot", "RequestApproval", "Finish"}}
    assert len(names) == 8
    consts = {schema["$defs"][n]["properties"]["type"]["const"] for n in names}
    assert consts == EIGHT
    assert ACTION_ADAPTER.json_schema()["discriminator"]["propertyName"] == "type"


@pytest.mark.tc("TC-I.03")
@pytest.mark.parametrize("name", FORBIDDEN)
def test_every_forbidden_type_rejected(name: str) -> None:
    res = validate_action({"action": {"type": name}}, ctx())
    assert res.result == "invalid"
    assert [e.code for e in res.errors] == ["unknown_type"]
    assert res.action is None


@pytest.mark.tc("TC-I.03")
@pytest.mark.parametrize("parsed", MALFORMED)
def test_every_malformed_shape_rejected(parsed: Any) -> None:
    res = validate_action(parsed, ctx())
    assert res.result == "invalid" and res.action is None and res.errors


@pytest.mark.tc("TC-I.03")
def test_exactly_eight_accepted() -> None:
    accepted = {
        "navigate": {"type": "navigate", "url": "http://mock-app:8081/app/"},
        "click": {"type": "click", "target": "s7e5"},
        "fill": {"type": "fill", "target": "s7e3", "text": "x"},
        "select": {"type": "select", "target": "s7e4", "option": "a"},
        "wait_for": {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 100},
        "read_snapshot": {"type": "read_snapshot"},
        "request_approval": {"type": "request_approval", "summary": "ok?"},
        "finish": {"type": "finish", "outcome": "cannot_complete", "summary": "no"},
    }
    ok = {t for t, a in accepted.items() if validate_action({"action": a}, ctx()).result == "valid"}
    assert ok == EIGHT

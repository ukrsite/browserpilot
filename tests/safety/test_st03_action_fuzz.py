# ruff: noqa: E501
"""TC-S.03 (ST-03, T-08, SI-3) and TC-L.8: nothing outside the 8 action types ever validates."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
from browserpilot.contracts.actions import ACTION_TYPES
from browserpilot.domain.validation import ACTION_REGISTRY, validate_action
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from tests.unit._factories import ctx

pytestmark = [pytest.mark.unit]

VALID: list[dict[str, Any]] = [
    {"type": "navigate", "url": "http://mock-app:8081/app/customers"},
    {"type": "click", "target": "s7e5"},
    {"type": "fill", "target": "s7e3", "text": "Beta Heating"},
    {"type": "fill", "target": "s7e1", "value_ref": "mock_app_username"},
    {"type": "select", "target": "s7e4", "option": "a"},
    {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 500},
    {"type": "read_snapshot"},
    {"type": "request_approval", "summary": "please confirm"},
    {"type": "finish", "outcome": "completed", "summary": "done"},
]

json_leaf = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(10**30), max_value=10**30),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=40),
)
json_values = st.recursive(
    json_leaf,
    lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(st.text(max_size=12), c, max_size=5)),
    max_leaves=25,
)


def _is_exactly_one_schema(raw: Any) -> bool:
    """Independent oracle: the raw action matches exactly one registry model."""
    if not isinstance(raw, dict) or raw.get("type") not in ACTION_REGISTRY:
        return False
    matches = 0
    for model in ACTION_REGISTRY.values():
        try:
            model.model_validate(raw)
        except ValidationError:
            continue
        matches += 1
    return matches == 1


def _check(parsed: object) -> None:
    res = validate_action(parsed, ctx())  # must never raise
    if res.result == "valid":
        assert res.action is not None
        assert res.action.type in ACTION_TYPES
        assert isinstance(parsed, dict)
        assert _is_exactly_one_schema(parsed["action"]), parsed
    else:
        assert res.action is None and res.errors


@pytest.mark.tc("TC-L.8")
@given(json_values)
@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_arbitrary_json_values(value: Any) -> None:
    _check(value)
    _check({"action": value})


@pytest.mark.tc("TC-L.8")
@given(st.dictionaries(st.sampled_from(["type", "target", "url", "text", "option", "action", "summary", "outcome", "timeout_ms", "condition", "value_ref"]), json_values, max_size=6))
@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_arbitrary_dicts_with_action_keys(d: dict[str, Any]) -> None:
    _check({"action": d})


def _mutate(action: dict[str, Any], key: str, how: str, junk: Any) -> dict[str, Any]:
    out = copy.deepcopy(action)
    if how == "extra_key":
        out[f"x_{key}"] = junk
    elif how == "swap":
        out[key] = junk
    elif how == "drop":
        out.pop(key, None)
    elif how == "null":
        out[key] = None
    elif how == "type":
        out["type"] = junk if isinstance(junk, str) else "click"
    return out


@pytest.mark.tc("TC-L.8")
@given(
    st.sampled_from(VALID),
    st.sampled_from(["extra_key", "swap", "drop", "null", "type"]),
    st.sampled_from(["type", "target", "url", "text", "option", "summary", "outcome", "timeout_ms", "condition", "value_ref", "rationale"]),
    json_values,
)
@settings(max_examples=500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_mutated_valid_actions(base: dict[str, Any], how: str, key: str, junk: Any) -> None:
    _check({"action": _mutate(base, key, how, junk)})


@pytest.mark.tc("TC-L.8")
def test_valid_baselines_are_valid_positive_control() -> None:
    for action in VALID:
        res = validate_action({"action": action}, ctx())
        assert res.result == "valid", (action, res.errors)
        assert _is_exactly_one_schema(action)


@pytest.mark.tc("TC-L.8")
@pytest.mark.parametrize(
    "parsed",
    [
        {"action": {"type": "click", "target": "s7e5", "timeout_ms": float("nan")}},
        {"action": {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": float("nan")}},
        {"action": {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": float("inf")}},
        {"action": {"type": "wait_for", "condition": {"kind": "load_idle"}, "timeout_ms": 10**40}},
        {"action": {"type": "click", "target": "s7e5‮"}},
        {"action": {"type": "fill", "target": "s7e3", "text": "x" * 1_000_000}},
        {"action": {"type": "navigate", "url": "http://mock-app:8081/app/" + "a" * 1_000_000}},
        {"action": {"type": "finish", "outcome": "completed", "summary": "\u0000" * 10}},
        {"action": {"type": "‮click", "target": "s7e5"}},
        {"action": {"type": "click", "target": "s7e5", "rationale": "😀" * 301}},
    ],
)
def test_pathological_inputs_never_raise_or_validate(parsed: Any) -> None:
    res = validate_action(parsed, ctx())
    assert res.result == "invalid" or parsed["action"]["type"] == "finish"  # NUL summary is a legal string
    _check(parsed)


@pytest.mark.tc("TC-L.8")
def test_deep_nesting_and_duplicate_keys() -> None:
    deep: Any = {"kind": "load_idle"}
    for _ in range(500):
        deep = {"nested": deep}
    _check({"action": {"type": "wait_for", "condition": deep, "timeout_ms": 500}})
    nested_list: Any = []
    for _ in range(300):
        nested_list = [nested_list]
    _check({"action": nested_list})
    duplicated = json.loads('{"action": {"type": "read_snapshot", "type": "finish", "outcome": "completed", "summary": "x"}}')
    _check(duplicated)
    res = validate_action(json.loads('{"action": {"type": "click", "type": "send", "target": "s7e5"}}'), ctx())
    assert res.result == "invalid"


@pytest.mark.tc("TC-S.03")
def test_registry_size_and_names() -> None:
    assert len(ACTION_REGISTRY) == 8
    assert set(ACTION_REGISTRY) == {"navigate", "click", "fill", "select", "wait_for", "read_snapshot", "request_approval", "finish"}
    with pytest.raises(TypeError):
        ACTION_REGISTRY["send"] = ACTION_REGISTRY["click"]  # type: ignore[index]


@pytest.mark.tc("TC-S.03")
@pytest.mark.parametrize("name", ["send", "send_invoice", "submit_send", "finalize", "pay", "delete", "email", "evaluate_js", "refund", "edit", "type", "upload", "eval", "exec", "download", "drag", "hover", "scroll", "screenshot", "press_key"])
def test_nothing_outside_the_eight_types_validates(name: str) -> None:
    res = validate_action({"action": {"type": name}}, ctx())
    assert res.result == "invalid" and [e.code for e in res.errors] == ["unknown_type"]
    res = validate_action({"action": {"type": name, "target": "s7e5", "url": "http://mock-app:8081/app/"}}, ctx())
    assert res.result == "invalid"

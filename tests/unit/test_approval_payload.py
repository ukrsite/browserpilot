# ruff: noqa: E501
import json

import pytest
import rfc8785
from browserpilot.contracts.actions import Click
from browserpilot.domain.approval_payload import (
    ApprovalPayload,
    PayloadField,
    PayloadProfile,
    PayloadSubmits,
    PayloadTarget,
    canonical_json,
    display_dict,
    hashed_dict,
    payload_hash,
)

pytestmark = pytest.mark.unit


def make(form_id: str = "f1", name_value: str = "Beta Heating", rationale: str | None = None,
         fields_reversed: bool = False) -> ApprovalPayload:  # fmt: skip
    fields = [
        PayloadField(name="name", label="Name", type="text", hidden=False, value=name_value),
        PayloadField(
            name="csrf_token", label="", type="hidden", hidden=True, value=None, present=True
        ),
    ]
    return ApprovalPayload(
        task_id="t1", step_id="s1", approval_kind="sensitive_action",
        action=Click(type="click", target="s7e5", rationale=rationale),
        target=PayloadTarget(ref="s7e5", role="button", name="Create customer", form_id=form_id,
                             submits=PayloadSubmits(method="POST", action_path="/app/customers/new")),
        page_path="/app/customers/new", fields=fields, record_kind="customer",
        profile=PayloadProfile(id="mock_business_app", currency_default="USD"),
    )  # fmt: skip


def test_hash_is_deterministic_hex() -> None:
    h = payload_hash(make())
    assert h == payload_hash(make())
    assert len(h) == 64
    assert h == h.lower()
    int(h, 16)


def test_hash_ignores_form_id_and_rationale() -> None:
    assert payload_hash(make("f1")) == payload_hash(make("zzz", rationale="because"))


def test_hash_binds_values() -> None:
    assert payload_hash(make()) != payload_hash(make(name_value="Beta Heating "))


def test_display_includes_form_id_but_hash_dict_does_not() -> None:
    assert display_dict(make("f9"))["target"]["form_id"] == "f9"
    assert "form_id" not in hashed_dict(make("f9"))["target"]
    assert hashed_dict(make())["fields"][1] == {
        "name": "csrf_token", "label": "", "type": "hidden", "hidden": True, "value": None, "present": True,
    }  # fmt: skip


def test_agent_requested_has_no_target() -> None:
    from browserpilot.contracts.actions import RequestApproval

    p = ApprovalPayload(
        task_id="t", step_id="s", approval_kind="agent_requested",
        action=RequestApproval(type="request_approval", summary="go?"),
        profile=PayloadProfile(id="mock_business_app", currency_default="USD"),
    )  # fmt: skip
    d = hashed_dict(p)
    assert "target" not in d
    assert d["fields"] == []


@pytest.mark.parametrize(
    "obj",
    [
        {"b": 1, "a": [True, None, 'xé\n"\\\u0001'], "\U0001f600": "z", "￿": 0, "": {}},
        {"z": {"y": [], "x": {}}, "10": 1, "9": 2},
        [],
        "plain",
    ],
)
def test_canonical_json_matches_rfc8785_package(obj: object) -> None:
    assert canonical_json(obj) == rfc8785.dumps(obj)


def test_canonical_hashed_payload_matches_package() -> None:
    d = hashed_dict(make())
    assert canonical_json(d) == rfc8785.dumps(json.loads(json.dumps(d)))


def test_canonical_rejects_floats() -> None:
    with pytest.raises(TypeError):
        canonical_json({"a": 1.5})

# ruff: noqa: E501
"""Regression: policy compares the page-supplied form action path only in normalised form.

Queued security fix (same family as the base ``fail closed on unreviewed writes`` commit): a
hostile page used to be able to point a create-form at a path spelled differently from the
profile's ``record_forms`` keys (percent-encodings, dot segments, doubled slashes) and slip past
both the record-form lookup and the ``nonsensitive_form_actions`` lookup.
"""

from __future__ import annotations

import pytest
from browserpilot.contracts.actions import Click
from browserpilot.contracts.params import CustomerParams, TaskParams, TaskScope
from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.domain.policy import FindCustomerResult, PlanState, classify
from browserpilot.profiles import loader

from ._factories import profile

pytestmark = pytest.mark.unit

CUSTOMER = TaskParams(scope=TaskScope.CUSTOMER, customer=CustomerParams(name="Beta Heating", name_normalized="beta heating"))  # fmt: skip
ZERO = PlanState(find_customer=FindCustomerResult(count=0))

# Spellings a hostile page can use for /app/customers/new. Every one must hit the record-form rule.
SPOOKED = [
    "/app/customers/new",            # canonical (control)
    "/app/customers/./new",
    "/app//customers/new",
    "/app/%63ustomers/new",
    "/app/customers/new/",
    "/app/customers/../customers/new",
]


def snap_with(action_path: str, method: str = "POST") -> SanitizedSnapshot:
    return SanitizedSnapshot.model_validate(
        {
            "schema_version": "1",
            "snapshot_seq": 7,
            "untrusted_content": True,
            "page": {"path": "/app/customers/new", "title": "New customer"},
            "nodes": [
                {
                    "kind": "button",
                    "ref": "s7e1",
                    "name": "Create customer",
                    "disabled": False,
                    "submits": {"form_id": "f1", "method": method, "action_path": action_path},
                }
            ],
            "truncated": False,
            "redactions": {"count": 0},
        }
    )


@pytest.mark.parametrize("path", SPOOKED)
def test_spelled_variants_of_a_record_form_are_never_nonsensitive(path: str) -> None:
    """The attack the fix closes: misspelling a create form so it reads as an ordinary submit.

    A normalisable spelling must hit the record-form rule (sensitive + kind); an encoded-dangerous
    one fails closed to reject. Either way it is never non_sensitive and never a bare sensitive
    without a record kind.
    """
    v = classify(Click(type="click", target="s7e1"), snap_with(path), profile(), CUSTOMER, ZERO, [])
    assert v.klass == "sensitive" and v.record_kind == "customer" or v.klass == "reject"


@pytest.mark.parametrize("path", ["/app//customers", "/app/customers/./x/..", "/app/customers/"])
def test_spelled_variants_of_the_search_form_stay_nonsensitive(path: str) -> None:
    v = classify(
        Click(type="click", target="s7e1"),
        snap_with(path, method="GET"),
        profile(),
        CUSTOMER,
        ZERO,
        [],
    )
    assert v.klass == "non_sensitive"


@pytest.mark.parametrize("path", ["/app/%2E/customers", "/app/customers%2Fsearch"])
def test_encoded_dangerous_paths_in_a_GET_form_fail_closed(path: str) -> None:
    """Pre-fix these fell through to non_sensitive (GET short-circuit); now nothing bypasses the check."""
    v = classify(
        Click(type="click", target="s7e1"), snap_with(path, method="GET"), profile(), CUSTOMER, ZERO, []
    )
    assert v.klass == "reject" and v.reason == "unsafe form action"


@pytest.mark.parametrize(
    "path", ["../etc/passwd", "/%2e%2e/x", "/a/../../b", "/app/%00/customers/new", "relative/path", "/app/customers\\new", "/app/./%2E%2E/new"]
)
def test_unnormalisable_action_paths_fail_closed(path: str) -> None:
    v = classify(Click(type="click", target="s7e1"), snap_with(path), profile(), CUSTOMER, ZERO, [])
    assert v.klass == "reject"
    assert v.reason == "unsafe form action"


def test_unnormalisable_action_path_rejects_even_the_nonsensitive_lookup() -> None:
    v = classify(
        Click(type="click", target="s7e1"),
        snap_with("/app/login/../../../secret", method="POST"),
        profile(),
        CUSTOMER,
        ZERO,
        [],
    )
    assert v.klass == "reject" and v.reason == "unsafe form action"


# --------------------------------------------------------------- loader-side canonicalisation


def _yaml(record_forms: dict[str, str], nonsensitive: list[str]) -> str:
    import yaml

    return yaml.safe_dump(
        {"profiles": {"prof1": {
            "display_name": "P", "origin": "http://localhost:8081",
            "allowed_path_prefixes": ["/app/"], "login_path": "/app/login",
            "default_currency": "USD",
            "credential_ref_names": [], "nonsensitive_form_actions": nonsensitive,
            "record_forms": record_forms,
        }}}
    )


def test_loader_stores_record_form_keys_canonically() -> None:
    p = loader.parse_profiles(_yaml({"/app//customers/./new": "customer"}, ["/app/login/", "/app//customers"]), ["localhost"])["prof1"]
    assert list(p.record_forms) == ["/app/customers/new"]
    assert list(p.nonsensitive_form_actions) == ["/app/login", "/app/customers"]


def test_loader_rejects_unnormalisable_and_colliding_form_paths() -> None:
    with pytest.raises(loader.ProfileError):
        loader.parse_profiles(_yaml({"../escape": "customer"}, []), ["localhost"])
    with pytest.raises(loader.ProfileError):
        loader.parse_profiles(_yaml({"/app/customers/new": "customer", "/app//customers/new": "customer"}, []), ["localhost"])
    with pytest.raises(loader.ProfileError):
        loader.parse_profiles(_yaml({}, ["/app/%2e%2e/x"]), ["localhost"])


def test_canonicalise_helper_is_type_safe() -> None:
    base = profile()
    assert isinstance(base, BrowserProfile)
    out = loader.canonicalise_form_paths(base)
    assert out.record_forms == base.record_forms  # config is already canonical
    assert out.nonsensitive_form_actions == base.nonsensitive_form_actions

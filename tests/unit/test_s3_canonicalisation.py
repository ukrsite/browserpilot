# ruff: noqa: E501
"""TC-L.12: approval payload canonicalisation (RFC 8785 JCS + SHA-256; FR-30, FR-61)."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any
from urllib.parse import urlencode

import pytest
import rfc8785
from browserpilot.contracts.actions import Click
from browserpilot.domain.approval_payload import (
    ApprovalPayload,
    PayloadProfile,
    PayloadSubmits,
    PayloadTarget,
    canonical_json,
    fields_from_pairs,
    hashed_dict,
    parse_form_body,
    payload_hash,
)
from hypothesis import given, settings
from hypothesis import strategies as st

pytestmark = pytest.mark.unit

# RFC 8785 section 3.2.3: property sorting by UTF-16 code units.
RFC_SORT_INPUT = {
    "€": "Euro Sign",
    "\r": "Carriage Return",
    "דּ": "Hebrew Letter Dalet With Dagesh",
    "1": "One",
    "\U0001f600": "Emoji: Grinning Face",
    "\u0080": "Control",
    "ö": "Latin Small Letter O With Diaeresis",
}
RFC_SORT_EXPECTED = (
    '{"\\r":"Carriage Return","1":"One","\u0080":"Control","ö":"Latin Small Letter O With Diaeresis",'
    '"€":"Euro Sign","\U0001f600":"Emoji: Grinning Face","דּ":"Hebrew Letter Dalet With Dagesh"}'
)


@pytest.mark.tc("TC-L.12")
def test_rfc8785_sorting_vector() -> None:
    assert canonical_json(RFC_SORT_INPUT) == RFC_SORT_EXPECTED.encode("utf-8")
    assert canonical_json(RFC_SORT_INPUT) == rfc8785.dumps(RFC_SORT_INPUT)


@pytest.mark.tc("TC-L.12")
@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        ({"b": 2, "a": 1}, b'{"a":1,"b":2}'),
        ({"s": "line\nbreak \"q\" \\ \u0001 \u007f é"}, '{"s":"line\\nbreak \\"q\\" \\\\ \\u0001 \u007f é"}'.encode()),
        ([True, False, None, 0, -7, 2**53 - 1], b"[true,false,null,0,-7,9007199254740991]"),
        ({}, b"{}"),
        ([], b"[]"),
        ({"a": {"d": 1, "c": [3, 2, 1]}}, b'{"a":{"c":[3,2,1],"d":1}}'),
    ],
)
def test_rfc8785_literal_vectors(obj: Any, expected: bytes) -> None:
    assert canonical_json(obj) == expected
    assert canonical_json(obj) == rfc8785.dumps(obj)


json_scalars = st.one_of(st.none(), st.booleans(), st.integers(-(10**15), 10**15), st.text(max_size=12))
json_trees = st.recursive(
    json_scalars,
    lambda c: st.one_of(st.lists(c, max_size=4), st.dictionaries(st.text(max_size=6), c, max_size=4)),
    max_leaves=20,
)


def _shuffle(value: Any, rnd: Any) -> Any:
    if isinstance(value, dict):
        items = [(k, _shuffle(v, rnd)) for k, v in value.items()]
        rnd.shuffle(items)
        return dict(items)
    if isinstance(value, list):
        return [_shuffle(v, rnd) for v in value]
    return value


@pytest.mark.tc("TC-L.12")
@given(json_trees, st.randoms(use_true_random=False), st.sampled_from([None, 2, "\t"]))
@settings(max_examples=300, deadline=None)
def test_property_hash_invariant_under_key_order_and_whitespace(tree: Any, rnd: Any, indent: Any) -> None:
    text = json.dumps(_shuffle(tree, rnd), indent=indent, ensure_ascii=False)
    assert canonical_json(json.loads(text)) == canonical_json(tree)
    assert canonical_json(tree) == rfc8785.dumps(tree)


def _base() -> ApprovalPayload:
    return ApprovalPayload(
        task_id="t1",
        step_id="s1",
        approval_kind="sensitive_action",
        action=Click(type="click", target="s7e5"),
        target=PayloadTarget(
            ref="s7e5", role="button", name="Create customer", form_id="f1",
            submits=PayloadSubmits(method="POST", action_path="/app/customers/new"),
        ),
        page_path="/app/customers/new",
        fields=fields_from_pairs(
            [("name", "Beta Heating"), ("email", "b@example.test"), ("csrf_token", "tok-A")],
            antiforgery={"csrf_token"},
        ),
        record_kind="customer",
        profile=PayloadProfile(id="mock_business_app", currency_default="USD"),
    )


def _digest(d: Any) -> str:
    return hashlib.sha256(canonical_json(d)).hexdigest()


def _leaf_paths(value: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _leaf_paths(v, (*path, k))]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _leaf_paths(v, (*path, i))]
    return [path]


def _set(d: Any, path: tuple[Any, ...], new: Any) -> None:
    for p in path[:-1]:
        d = d[p]
    d[path[-1]] = new


def _mutated(old: Any) -> Any:
    if isinstance(old, bool):
        return not old
    if isinstance(old, int):
        return old + 1
    if isinstance(old, str):
        return old + "x"
    return "now-set"  # None -> a value


@pytest.mark.tc("TC-L.12")
def test_hash_dict_digest_equals_payload_hash() -> None:
    assert _digest(hashed_dict(_base())) == payload_hash(_base())


@pytest.mark.tc("TC-L.12")
def test_any_single_value_change_changes_the_hash() -> None:
    base = hashed_dict(_base())
    original = _digest(base)
    seen = 0
    for path in _leaf_paths(base):
        mutated = copy.deepcopy(base)
        old = mutated
        for p in path:
            old = old[p]
        _set(mutated, path, _mutated(old))
        assert _digest(mutated) != original, path
        seen += 1
    assert seen >= 20  # the payload really was walked


@pytest.mark.tc("TC-L.12")
def test_added_or_removed_field_changes_the_hash() -> None:
    base = hashed_dict(_base())
    original = _digest(base)
    for path in _leaf_paths(base):
        if len(path) >= 2 and isinstance(path[-2], int) is False and isinstance(path[-1], str):
            removed = copy.deepcopy(base)
            parent = removed
            for p in path[:-1]:
                parent = parent[p]
            parent.pop(path[-1])
            assert _digest(removed) != original, ("removed", path)
    added = copy.deepcopy(base)
    added["extra"] = 1
    assert _digest(added) != original
    added2 = copy.deepcopy(base)
    added2["fields"].append({"name": "x", "label": "x", "type": "text", "hidden": False, "value": ""})
    assert _digest(added2) != original
    shorter = copy.deepcopy(base)
    shorter["fields"].pop()
    assert _digest(shorter) != original


@pytest.mark.tc("TC-L.12")
def test_antiforgery_rotation_does_not_change_hash_but_presence_does() -> None:
    def hash_for(pairs: list[tuple[str, str]]) -> str:
        p = _base().model_copy(update={"fields": fields_from_pairs(pairs, antiforgery={"csrf_token"})})
        return payload_hash(p)

    a = hash_for([("name", "Beta Heating"), ("email", "b@example.test"), ("csrf_token", "tok-A")])
    b = hash_for([("name", "Beta Heating"), ("email", "b@example.test"), ("csrf_token", "tok-B-rotated")])
    assert a == b == payload_hash(_base())
    missing = hash_for([("name", "Beta Heating"), ("email", "b@example.test")])
    assert missing != a  # presence change
    # a non-antiforgery hidden field IS hashed by value
    h1 = hash_for([("name", "Beta Heating"), ("email", "b@example.test"), ("csrf_token", "t"), ("hid", "1")])
    h2 = hash_for([("name", "Beta Heating"), ("email", "b@example.test"), ("csrf_token", "t"), ("hid", "2")])
    assert h1 != h2


@pytest.mark.tc("TC-L.12")
def test_one_canonicaliser_for_urlencoded_and_multipart_bodies() -> None:
    pairs = [("name", "Beta Heating"), ("email", "b@example.test"), ("csrf_token", "tok-Z")]
    urlenc = urlencode(pairs).encode()
    boundary = "----bpboundary"
    multipart = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode() for n, v in pairs
    ) + f"--{boundary}--\r\n".encode()
    from_url = parse_form_body("application/x-www-form-urlencoded; charset=UTF-8", urlenc)
    from_multi = parse_form_body(f"multipart/form-data; boundary={boundary}", multipart)
    assert from_url == pairs and from_multi == pairs
    assert from_url is not None and from_multi is not None
    h_url = payload_hash(_base().model_copy(update={"fields": fields_from_pairs(from_url, antiforgery={"csrf_token"})}))
    h_multi = payload_hash(_base().model_copy(update={"fields": fields_from_pairs(from_multi, antiforgery={"csrf_token"})}))
    assert h_url == h_multi == payload_hash(_base())


@pytest.mark.tc("TC-L.12")
def test_unverifiable_bodies_fail_closed() -> None:
    assert parse_form_body("application/json", b"{}") is None
    assert parse_form_body("text/plain", b"a=b") is None
    file_part = b'--b\r\nContent-Disposition: form-data; name="f"; filename="x.txt"\r\nContent-Type: text/plain\r\n\r\nabc\r\n--b--\r\n'
    assert parse_form_body("multipart/form-data; boundary=b", file_part) is None
    assert parse_form_body("multipart/form-data", b"") is None  # no boundary


@pytest.mark.tc("TC-L.12")
@given(st.lists(st.tuples(st.text(min_size=1, max_size=8), st.text(max_size=12)), max_size=6))
@settings(max_examples=200, deadline=None)
def test_property_urlencoded_roundtrip(pairs: list[tuple[str, str]]) -> None:
    assert parse_form_body("application/x-www-form-urlencoded", urlencode(pairs).encode()) == pairs

# ruff: noqa: E501, F811
"""Idempotency-key discipline (TC-2.15, UC-2-E8 / ST-24 / SI-15): one key, one meaning, one task.

The request hash is SHA-256 over the RFC 8785 canonical JSON of ``{instruction, target_profile}`` (contracts
1.4): a reused key with a *different* body is ``422 IDEMPOTENCY_KEY_REUSED`` and the original task is
untouched; a body that is merely written differently (key order, whitespace) canonicalizes to the same hash
and replays ``200``. TC-S.24 itself defers to S7a (second-operator fixture, G-25); the per-operator scoping
is exercised untagged below.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from tests.api.conftest import (  # noqa: F401  app/client re-exported for this module's fixture chain
    ORIGIN,
    add_user,
    app,
    as_role,
    assert_envelope,
    client,
    login,
)

pytestmark = pytest.mark.db


def headers(csrf: str, key: str | None = None, **extra: str) -> dict[str, str]:
    h = {"Origin": ORIGIN, "X-CSRF-Token": csrf, **extra}
    if key is not None:
        h["Idempotency-Key"] = key
    return h


BODY_A = {"instruction": "create customer Beta Heating", "target_profile": "mock_business_app"}


@pytest.mark.tc("TC-2.15")
def test_reused_key_with_different_body_is_422_and_changes_nothing(
    SQLX: Any, client: httpx.AsyncClient
):  # noqa: N803
    u = as_role(SQLX, client)
    key = f"reuse-{uuid.uuid4()}"
    r1 = SQLX.arun(client.post("/api/tasks", json=BODY_A, headers=headers(u["csrf"], key)))
    assert r1.status_code == 201, r1.text
    id1 = r1.json()["id"]
    before = SQLX.one("bp_owner", "SELECT * FROM tasks WHERE id = $1", id1)

    for other in (
        {"instruction": "create customer Gamma Solar"},  # same shape, different instruction
        dict(BODY_A, instruction=BODY_A["instruction"] + " now"),  # near-identical instruction
    ):
        r = SQLX.arun(client.post("/api/tasks", json=other, headers=headers(u["csrf"], key)))
        assert r.status_code == 422, (other, r.status_code, r.text[:200])
        assert_envelope(r, "IDEMPOTENCY_KEY_REUSED", 422)
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 1
    after = SQLX.one("bp_owner", "SELECT * FROM tasks WHERE id = $1", id1)
    assert after["instruction"] == before["instruction"]
    assert after["status"] == before["status"] == "PENDING"
    assert after["created_at"] == before["created_at"]
    # a rejected reuse touches no audit either: replay events belong to replays, not to 422s
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE event_type = 'task.created'")
        == 1
    )
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE event_type = 'task.duplicate_suppressed'",
        )
        == 0
    )


@pytest.mark.tc("TC-2.15")
def test_canonical_equal_bodies_replay_the_original(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = as_role(SQLX, client)
    key = f"canon-{uuid.uuid4()}"
    r1 = SQLX.arun(client.post("/api/tasks", json=BODY_A, headers=headers(u["csrf"], key)))
    assert r1.status_code == 201, r1.text

    # reordered members, insignificant whitespace, different indent: one canonical form, one hash (RFC 8785)
    variants = [
        json.dumps(
            {"target_profile": BODY_A["target_profile"], "instruction": BODY_A["instruction"]}
        ),
        json.dumps(BODY_A, indent=4),
        json.dumps(BODY_A, sort_keys=True).replace(",", ",\n  "),
        "{ " + ",\n".join(f'"{k}"   :   "{v}"' for k, v in BODY_A.items()) + " }",
    ]
    for raw in variants:
        r = SQLX.arun(
            client.post(
                "/api/tasks",
                content=raw.encode(),
                headers=headers(u["csrf"], key, **{"content-type": "application/json"}),
            )
        )
        assert r.status_code == 200, (raw[:80], r.status_code, r.text[:200])
        assert r.headers.get("idempotent-replay") == "true"
        assert r.json()["id"] == r1.json()["id"]
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 1
    assert (
        SQLX.val("bp_owner", "SELECT count(*) FROM audit_events WHERE event_type = 'task.created'")
        == 1
    )


@pytest.mark.tc("TC-S.24")
def test_idempotency_key_is_scoped_per_operator(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    """(Untagged support for S7a / TC-S.24: uniqueness is ``(created_by, idempotency_key)``, not global.)"""
    key = f"cross-{uuid.uuid4()}"
    ids: list[str] = []
    for _ in range(2):
        u = add_user(SQLX)
        r = SQLX.arun(login(client, u))
        c = SQLX.arun(
            client.post("/api/tasks", json=BODY_A, headers=headers(r.json()["csrf_token"], key))
        )
        assert c.status_code == 201, c.text
        ids.append(c.json()["id"])
    assert len(set(ids)) == 2, "second operator's same key must create a separate task"
    assert SQLX.val("bp_owner", "SELECT count(*) FROM tasks") == 2
    assert (
        SQLX.val(
            "bp_owner",
            "SELECT count(*) FROM audit_events WHERE event_type = 'task.duplicate_suppressed'",
        )
        == 0
    )

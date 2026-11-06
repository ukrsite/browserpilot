# ruff: noqa: E501, F811
"""Input-surface injection discipline (TC-S.33 / SI-16): hostile strings are DATA, never programs.

TC-S.33 proper lands in S8 with the UI; the server halves run untagged here: SQL metacharacters and markup
travel through every entry point (body, path, query, username) as opaque bytes — stored verbatim, served
verbatim, never executed — and the API never answers 5xx to a weird request. The static half (C11) scans
the API/DB sources for string-built SQL, because a parametrised query that fails this test is a bug in the
query, not in the payload.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from tests.api.conftest import (  # noqa: F401  app/client re-exported for this module's fixture chain
    ORIGIN,
    add_user,
    app,
    client,
    login,
    mut_headers,
)

pytestmark = pytest.mark.db

PAYLOADS = [
    "'; DROP TABLE tasks; --",
    "1' UNION SELECT username, password_hash FROM users --",
    "<script>alert('xss')</script>",
    "admin'--",
    "${jndi:ldap://invali$d-host/x}",
    "\\..\\..\\..\\etc\\passwd",
    "' OR '1'='1",
    "SELECT pg_sleep(30)",
]

_ROOT = Path(__file__).resolve().parents[2]
_SQL_WORDS = re.compile(
    r"(?i)\b(select|insert into|update\s+\w+\s+set|delete from|drop table|create table)\b"
)
_SOURCE_DIRS = ("backend/src/browserpilot/api", "backend/src/browserpilot/db")


@pytest.mark.parametrize("payload", PAYLOADS, ids=[p[:14].replace(" ", "_") for p in PAYLOADS])
def test_hostile_instructions_are_stored_verbatim_and_inert(
    SQLX: Any, client: httpx.AsyncClient, payload: str
):  # noqa: N803, E501
    u = _login(SQLX, client)
    r = SQLX.arun(client.post("/api/tasks", json={"instruction": payload}, headers=_h(u)))
    assert r.status_code == 201, (payload, r.status_code, r.text[:200])
    tid = r.json()["id"]
    # the payload is the row's data, character for character — and it ran nothing
    assert SQLX.val("bp_owner", "SELECT instruction FROM tasks WHERE id = $1", tid) == payload
    assert (
        SQLX.val(
            "bp_owner", "SELECT count(*) FROM information_schema.tables WHERE table_name = 'tasks'"
        )
        == 1
    )
    d = SQLX.arun(client.get(f"/api/tasks/{tid}"))
    assert d.status_code == 200 and d.json()["instruction"] == payload


def _login(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX)
    r = SQLX.arun(login(client, u))
    assert r.status_code == 200, r.text
    u["csrf"] = r.json()["csrf_token"]
    return u


def _h(u: dict) -> dict[str, str]:
    return mut_headers(u["csrf"])


@pytest.mark.parametrize(
    "payload", PAYLOADS[:4], ids=["sqli-path", "union-path", "xss-path", "comment-path"]
)
def test_path_and_query_injection_never_5xxes(SQLX: Any, client: httpx.AsyncClient, payload: str):  # noqa: N803
    _login(SQLX, client)
    # uuid-shaped path segments: hostile bytes must 404/422, never crash the handler
    r = SQLX.arun(client.get(f"/api/tasks/{quote(payload, safe='')}"))
    assert r.status_code in (400, 404, 422), (r.status_code, r.text[:200])
    r2 = SQLX.arun(client.get("/api/tasks", params={"status": payload, "q": payload}))
    assert r2.status_code in (200, 422), (r2.status_code, r2.text[:200])
    r3 = SQLX.arun(client.get(f"/api/snapshots/{quote(payload, safe='')}"))
    assert r3.status_code in (400, 401, 403, 404, 422), (r.status_code, r.text[:200])


def test_username_injection_is_just_a_wrong_username(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    for payload in PAYLOADS:
        r = SQLX.arun(
            client.post(
                "/api/auth/login",
                json={"username": payload, "password": "x" * 12},
                headers={"Origin": ORIGIN},
            )
        )
        assert r.status_code in (401, 422), (payload, r.status_code, r.text[:200])
        # login_throttle keys are citext values, not executed anything
    assert SQLX.val("bp_owner", "SELECT count(*) FROM users") == 0


def test_a_real_user_named_like_a_payload_still_works(SQLX: Any, client: httpx.AsyncClient):  # noqa: N803
    u = add_user(SQLX, username="injection'--")
    r = SQLX.arun(login(client, u))
    assert r.status_code == 200, r.text


@pytest.mark.tc("TC-S.33")
def test_ui_member_seed_payloads_stay_inert_verbatim_rows(ui_seed: Any, stack: Any):  # noqa: N803
    """UI half (plan S8 mechanism table): the ``escaping`` seed state holds the same hostile
    payloads the Playwright suite (TC-2.19) proves render as text. Here the DB half of that
    contract: rows reach the stack's own API character-for-character through seeded state, and
    nothing ran. Both reads go through the compose-stack database the seed writes — the
    in-process ``client``/``SQLX`` chain above targets the standalone bp_pg container, a
    different database, so it cannot see seeded rows and is deliberately not used here."""
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").strip():
        pytest.skip("the ui_seed half needs a compose stack (plan decision D-4)")
    from tests.fixtures import ui_seed as tool

    state = ui_seed.state("escaping")["ids"]
    instruction = tool.owner(
        "SELECT instruction FROM tasks WHERE id = %s::uuid", [state["task"]]
    )[0]["instruction"]
    for payload in (
        "<script>alert('xss')</script>",
        '<img src=x onerror="alert(1)">',
        "javascript:alert(document.cookie)",
    ):
        assert payload in instruction, (payload, instruction[:200])
    summary = tool.owner("SELECT summary FROM approvals WHERE id = %s::uuid", [state["approval"]])[0]["summary"]
    assert summary == "Approve <script>alert('xss')</script>?"
    # the API the operator's browser actually talks to: the frontend's same-origin /api proxy is the
    # sanctioned path (the api container publishes no host port by design)
    with httpx.Client(
        base_url="http://" + stack.host_port("frontend:3000"),
        headers={"Origin": "http://localhost:3000"},
        timeout=30,
    ) as c:
        r = c.post(
            "/api/auth/login",
            json={"username": "olivia", "password": stack.env["BP_TEST_OPERATOR_PASSWORD"]},
        )
        assert r.status_code == 200, r.text
        d = c.get(f"/api/tasks/{state['task']}")
        assert d.status_code == 200 and d.json()["instruction"] == instruction
    assert tool.owner(
        "SELECT count(*) AS c FROM information_schema.tables WHERE table_name = 'tasks'"
    )[0]["c"] == 1


def test_api_and_db_sources_build_no_sql_with_strings():
    """(C11 static half: no f-string/percent SQL in the request path — everything must bind parameters.)"""
    offenders: list[str] = []
    for base in _SOURCE_DIRS:
        for path in (_ROOT / base).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr):
                    rendered = "".join(
                        f"<x>{v.value!r}</x>" if isinstance(v, ast.Constant) else "<expr>"
                        for v in node.values
                    )
                    if _SQL_WORDS.search(
                        " ".join(str(v.value) for v in node.values if isinstance(v, ast.Constant))
                    ):
                        offenders.append(
                            f"{path.relative_to(_ROOT)}: SQL-shaped f-string in the request path -> {rendered[:120]}"
                        )
                elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
                    left = node.left
                    if isinstance(left, ast.Constant) and isinstance(left.value, str):
                        if _SQL_WORDS.search(left.value):
                            offenders.append(
                                f"{path.relative_to(_ROOT)}: percent-built SQL -> {left.value[:120]!r}"
                            )
    assert not offenders, "\n".join(offenders[:10])

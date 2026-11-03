# ruff: noqa: E501
"""TC-25.5 + TC-S.25: temporary-object hijack defence, and the audit-chain tamper classes on the live stack.

Every SECURITY DEFINER function runs with ``search_path = pg_catalog, pg_temp``, so a temp relation named
``tasks`` / ``audit_events`` / ``audit_type_policy`` sits on its name-resolution path even across a definer
switch: clause one of TC-25.5 proves the fully ``public.``-qualified bodies ignore exactly such planted shadows
(verifier_complete still says false for a ghost id, audit_verify_chain still sees an empty chain, test_reset still
touches only public.customers, and audit_write still writes the real tables -- asserted from the bootstrap
superuser, the only login that still holds TEMPORARY; bp_owner keeps it as database owner by design, and every
granted application role -- bp_api/bp_orch/bp_verifier plus the mock rw/ro -- is refused CREATE TEMP 42501, the
first half of the clause).

TC-S.25 drives the four tamper classes of S4's st25 recipe (payload edit, middle delete, adjacent seq swap, tail
truncation) against four probe chains built with the real bp_orch ``audit_append`` path on the compose stack, pins
the blamed seq through ``bp-admin verify-audit-chain --chain`` (rc 1), and finally proves the same hijack defence
on the policy check itself: a temp ``audit_type_policy`` that would whitelisted the superuser is ignored and
``audit_append`` still refuses it with 42501. ``bp_base`` re-truncates the audit tables for the next test, so the
broken chains never leak out of this file.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from tests.fixtures.plugins.base import (
    _SQL_HELPER,
    DB_NAME,
    SqlxError,
    Stack,
    _sqlx_run,
    _to_dollar,
)

pytestmark = [pytest.mark.int]

_ENABLE_ALWAYS = (
    "DO $$ DECLARE r record; BEGIN FOR r IN SELECT c.relname, t.tgname FROM pg_trigger t "
    "JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal AND c.relname IN "
    "('audit_events', 'audit_chains') LOOP "
    "EXECUTE format('ALTER TABLE %I ENABLE ALWAYS TRIGGER %I', r.relname, r.tgname); "
    "END LOOP; END $$"
)


def _batch(stack: Stack, role: str, stmts: list[tuple[str, list[Any]]]) -> list[dict[str, Any]]:
    """Several %s-form statements as one session+transaction under a _ROLES entry."""
    return _sqlx_run(stack, role, [_to_dollar(s, p) for s, p in stmts])


def _su(stack: Stack, stmts: list[tuple[str, list[Any]]]) -> list[dict[str, Any]]:
    """Same, as the bootstrap postgres superuser (the only login that still holds TEMPORARY)."""
    dsn = f"postgresql://postgres:{stack.env['POSTGRES_PASSWORD']}@postgres:5432/{DB_NAME}"
    payload = json.dumps({"dsn": dsn, "statements": [_to_dollar(s, p) for s, p in stmts]})
    proc = stack.run("exec", "-T", "api", "python", "-c", _SQL_HELPER, input=payload, check=False)
    lines = proc.stdout.strip().splitlines()
    if proc.returncode != 0 or not lines:
        raise RuntimeError(f"su sql exec failed ({proc.returncode}): {proc.stderr[-1500:]}")
    res = json.loads(lines[-1])
    if "error" in res:
        raise SqlxError(res["error"]["sqlstate"], res["error"]["message"])
    if "fatal" in res:
        raise RuntimeError(res["fatal"])
    return res["rows"]


def _blamed(out: str, chain: uuid.UUID, seq: int) -> bool:
    """The CLI prints one line per chain; blame must land on the tampered chain and seq (st25 convention)."""
    return any(line.startswith(f"chain {chain}") and f"BROKEN at seq {seq}" in line for line in out.splitlines())


@pytest.mark.tc("TC-25.5")
def test_temp_relations_denied_for_app_roles_and_ignored_by_definers(
    stack: Stack, sqlx: Any, mock_rw: Any, mock_ro: Any, mock_super: Any
) -> None:
    # (1) denial matrix: no granted application role may create temp objects at all (both databases)
    for run in (sqlx("bp_api"), sqlx("bp_orch"), sqlx("bp_verifier")):
        with pytest.raises(SqlxError) as exc:
            run("CREATE TEMP TABLE s7a_hijack (id uuid)")
        assert exc.value.sqlstate == "42501", str(exc.value)
    for run in (mock_rw, mock_ro):
        with pytest.raises(SqlxError) as exc:
            run("CREATE TEMP TABLE s7a_hijack (id bigint)")
        assert exc.value.sqlstate == "42501", str(exc.value)

    # (2) shadows planted by the one role that can: the DEFINER bodies must ignore them entirely
    ghost = uuid.uuid4()  # "VERIFYING" only inside the temp shadow -> verifier_complete must return false
    probe = uuid.uuid4()  # a chain that exists only inside the temp shadow -> audit_verify_chain must see 0 events
    rows = _su(stack, [
        ("CREATE TEMP TABLE tasks (id uuid, status text)", []),
        ("INSERT INTO pg_temp.tasks (id, status) VALUES (%s, 'VERIFYING')", [str(ghost)]),
        ("CREATE TEMP TABLE audit_events (chain_id uuid, seq bigint)", []),
        ("INSERT INTO pg_temp.audit_events (chain_id, seq) VALUES (%s, 1), (%s, 2)", [str(probe), str(probe)]),
        (
            "SELECT (SELECT public.verifier_complete(%s, 'pass'::public.verification_overall, false,"
            " '[]'::jsonb, 's7a-temp-probe', now())) AS vc_false,"
            " (SELECT ok FROM public.audit_verify_chain(%s)) AS ok_true,"
            " (SELECT events FROM public.audit_verify_chain(%s)) AS events_seen",
            [str(ghost), str(probe), str(probe)],
        ),
    ])
    assert rows[0]["vc_false"] is False
    assert rows[0]["ok_true"] is True and int(rows[0]["events_seen"]) == 0

    # (3) audit_write from an owner session whose temp shadows could capture the write
    chain = uuid.uuid4()
    rows = _batch(stack, "owner", [
        ("CREATE TEMP TABLE audit_events (LIKE public.audit_events EXCLUDING CONSTRAINTS)", []),
        ("CREATE TEMP TABLE audit_chains (LIKE public.audit_chains EXCLUDING CONSTRAINTS)", []),
        (
            "SELECT public.audit_write(%s, NULL, NULL, 'system'::public.actor_type,"
            " 'task.state_changed'::public.audit_event_type, '{\"s7a\": \"shadow-probe\"}'::jsonb, NULL)",
            [str(chain)],
        ),
        (
            "SELECT (SELECT count(*) FROM pg_temp.audit_events) AS t_events,"
            " (SELECT count(*) FROM pg_temp.audit_chains) AS t_chains,"
            " (SELECT count(*) FROM public.audit_events WHERE chain_id = %s) AS real_events",
            [str(chain)],
        ),
    ])
    assert rows[0]["t_events"] == 0 and rows[0]["t_chains"] == 0
    assert int(rows[0]["real_events"]) == 1

    # (4) the mock test_reset path: public tables are reset, a shadowed customers temp table is untouched
    rows = mock_super.statements([
        ("CREATE TEMP TABLE customers (id bigint, name text)", []),
        ("INSERT INTO pg_temp.customers (id, name) VALUES (999999, 'ghost')", []),
        ("SELECT public.test_reset()", []),
        (
            "SELECT (SELECT count(*) FROM pg_temp.customers) AS ghost_rows,"
            " (SELECT count(*) FROM public.customers) AS real_rows,"
            " (SELECT count(*) FROM public.customers WHERE id = 999999) AS real_ghost",
            [],
        ),
    ])
    assert rows[0]["ghost_rows"] == 1 and rows[0]["real_ghost"] == 0 and int(rows[0]["real_rows"]) > 0


@pytest.mark.tc("TC-S.25")
def test_audit_tamper_classes_blamed_and_append_hijack_refused(stack: Stack) -> None:
    # four probe chains, seq 1..4 each, appended through the real bp_orch policy path
    chains = [uuid.uuid4() for _ in range(4)]
    _batch(stack, "bp_orch", [
        (
            "SELECT public.audit_append(%s, NULL, NULL, 'system'::public.actor_type,"
            " 'task.params_extracted'::public.audit_event_type, jsonb_build_object('s7a_seq', %s::int), NULL)",
            [str(c), i],
        )
        for c in chains
        for i in range(1, 5)
    ])
    proc = stack.run("run", "--rm", "--no-deps", "-T", "migrate", "bp-admin", "verify-audit-chain", check=False)
    assert proc.returncode == 0, f"clean baseline failed to verify:\n{proc.stdout}{proc.stderr}"

    # each tamper class on its own chain, in one superuser transaction around DISABLE/ENABLE TRIGGER ALL
    c_mod, c_del, c_swap, c_trunc = (str(c) for c in chains)
    _su(stack, [
        ("ALTER TABLE public.audit_events DISABLE TRIGGER ALL", []),
        ("ALTER TABLE public.audit_chains DISABLE TRIGGER ALL", []),
        ("UPDATE public.audit_events SET payload = '{\"s7a\": \"tampered\"}'::jsonb"
         " WHERE chain_id = %s AND seq = 4", [c_mod]),
        ("DELETE FROM public.audit_events WHERE chain_id = %s AND seq = 3", [c_del]),
        ("UPDATE public.audit_events SET seq = 99 WHERE chain_id = %s AND seq = 4", [c_swap]),
        ("UPDATE public.audit_events SET seq = 4 WHERE chain_id = %s AND seq = 3", [c_swap]),
        ("UPDATE public.audit_events SET seq = 3 WHERE chain_id = %s AND seq = 99", [c_swap]),
        ("DELETE FROM public.audit_events WHERE chain_id = %s AND seq = 4", [c_trunc]),
        (_ENABLE_ALWAYS, []),
    ])
    expectations = [
        (uuid.UUID(c_mod), 4),    # edited row blames itself
        (uuid.UUID(c_del), 4),    # first row after the gap is blamed
        (uuid.UUID(c_swap), 3),   # first swapped position is blamed
        (uuid.UUID(c_trunc), 4),  # truncation surfaces at the head, one past the remaining events
    ]
    for chain, blamed_seq in expectations:
        proc = stack.run(
            "run", "--rm", "--no-deps", "-T", "migrate", "bp-admin", "verify-audit-chain",
            "--chain", str(chain), check=False,
        )
        assert proc.returncode == 1, f"chain {chain} tampering not detected:\n{proc.stdout}{proc.stderr}"
        assert _blamed(proc.stdout, chain, blamed_seq), proc.stdout

    # the policy check under the same hijack: a temp whitelist for 'postgres' must be ignored -> 42501
    with pytest.raises(SqlxError) as exc:
        _su(stack, [
            ("CREATE TEMP TABLE audit_type_policy (LIKE public.audit_type_policy INCLUDING ALL)", []),
            (
                "INSERT INTO pg_temp.audit_type_policy (caller_role, event_type, actor) VALUES"
                " ('postgres', 'task.params_extracted'::public.audit_event_type, 'system'::public.actor_type)",
                [],
            ),
            (
                "SELECT public.audit_append(%s, NULL, NULL, 'system'::public.actor_type,"
                " 'task.params_extracted'::public.audit_event_type, '{}'::jsonb, NULL)",
                [str(uuid.uuid4())],
            ),
        ])
    assert exc.value.sqlstate == "42501", str(exc.value)

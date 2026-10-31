# ruff: noqa: E501
"""Migrations apply on an empty database, drift-free, and the closed sets agree (DB schema 1.1, TC-D.22).

A fresh database proves three things at once (plan S2 "empty databases from scratch" + QA TC-D.22):
(a) the migrations run to head where nothing but the cluster roles exist;
(b) ``alembic check`` sees no drift between the migrations and the SQLAlchemy models;
(c) ``contracts/reasons.py`` == the ``failure_reason``/``audit_event_type`` enums == the PRD FR-48 table and
    the design's payload-shape table, and ``contracts/actions.ACTION_TYPES`` == the ``task_steps.action_type``
    CHECK (plus ``unparseable``). The enum/policy/table parity is the S2 half of TC-6.9/TC-7.13.

The enums are read from the fixture's own database and from the fresh one; both go through the same
migration path compose's ``migrate`` service uses (``alembic upgrade head`` as bp_owner).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest
from browserpilot.contracts.actions import ACTION_TYPES
from browserpilot.contracts.reasons import AuditEventType, FailureReason

from tests.fixtures.plugins.db_roles import DB, PW, Sqlx

pytestmark = pytest.mark.db

ROOT = Path(__file__).resolve().parents[2]
BACKEND = str(ROOT / "backend")
DOCS = ROOT / "docs"
NEW_DB = "bp_d22"

# the four events that only the definer paths may write: absent from audit_type_policy on purpose
DEFINER_ONLY_EVENTS = {"approval.decided", "approval.expired", "approval.cancelled", "approval.invalid_attempt"}


def _enums(SQLX: Sqlx, dbname: str) -> dict[str, list[str]]:  # noqa: N803
    async def go() -> dict[str, list[str]]:
        c = await asyncpg.connect(
            host="127.0.0.1", port=SQLX.port, user="postgres", password=PW["postgres"], database=dbname
        )
        try:
            return {
                name: [r["v"] for r in await c.fetch(f"SELECT e::text AS v FROM unnest(enum_range(NULL::public.{name})) e")]
                for name in ("failure_reason", "audit_event_type", "task_status")
            }
        finally:
            await c.close()

    return SQLX.arun(go())


def _alembic(SQLX: Sqlx, pg_port: int, dbname: str, *args: str) -> subprocess.CompletedProcess[str]:  # noqa: N803
    env_url = f"postgresql://bp_owner:{PW['bp_owner']}@127.0.0.1:{pg_port}/{dbname}"
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        env={**os.environ, "BP_MIGRATE_DATABASE_URL": env_url},
    )


def _prd_failure_codes() -> set[str]:
    t = (DOCS / "PRD.md").read_text()
    m = re.search(r"\*\*FR-48:\*\*.*?\n((?:.*\n)*?)- \*\*FR-49", t)
    assert m, "FR-48 table not found in docs/PRD.md"
    return set(re.findall(r"^\| `([A-Z_]+)`", m.group(1), flags=re.M))


def _design_payload_table() -> dict[str, set[str]]:
    """event_type -> declared actors, from the payload-shape table (design 3.9b)."""
    t = (DOCS / "design/browserpilot-mvp_database_schema.md").read_text()
    seg = re.search(r"Audit payload shapes[^\n]*\n\s*((?:\|.*\n)+)", t)
    assert seg, "payload-shape table not found in the design doc"
    out: dict[str, set[str]] = {}
    for line in seg.group(1).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or cells[0] in ("Event type", "") or set(cells[0]) <= {"-"}:
            continue
        events = re.findall(r"`([a-z_]+\.[a-z_]+)`", cells[0])
        actors = set(re.findall(r"\b(user|system|agent|worker|verifier)\b", cells[1]))
        assert events, line
        for e in events:
            out[e] = actors
    return out


def _action_type_check(SQLX: Sqlx) -> set[str]:  # noqa: N803
    rows = SQLX.run(
        "postgres",
        "SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint "
        "WHERE conrelid = 'public.task_steps'::regclass AND contype = 'c'",
    )
    for r in rows:
        if "action_type" in r["d"]:
            return set(re.findall(r"'([a-z_]+)'", r["d"]))
    raise AssertionError("task_steps action_type CHECK not found")


@pytest.mark.tc("TC-D.22")
def test_fresh_database_migrates_and_contracts_parity(SQLX: Sqlx, bp_pg: int):
    SQLX.run("postgres", f"DROP DATABASE IF EXISTS {NEW_DB}")
    SQLX.run("postgres", f"CREATE DATABASE {NEW_DB}")
    # mirrors compose's init: the application database is owned by bp_owner, so public resolves to it
    SQLX.run("postgres", f"ALTER DATABASE {NEW_DB} OWNER TO bp_owner")
    try:
        run = _alembic(SQLX, bp_pg, NEW_DB, "upgrade", "head")
        assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
        check = _alembic(SQLX, bp_pg, NEW_DB, "check")
        assert check.returncode == 0, check.stdout[-2000:] + check.stderr[-2000:]

        fresh = _enums(SQLX, NEW_DB)
        assert set(fresh["failure_reason"]) == {f.value for f in FailureReason} == _prd_failure_codes()
        assert set(fresh["audit_event_type"]) == {a.value for a in AuditEventType}
        assert set(fresh["task_status"]) == {
            "PENDING", "RUNNING", "AWAITING_APPROVAL", "VERIFYING", "SUCCEEDED", "FAILED", "CANCELLED"
        }

        design = _design_payload_table()
        assert set(fresh["audit_event_type"]) == set(design), set(fresh["audit_event_type"]) ^ set(design)

        policy = SQLX.run("postgres", "SELECT DISTINCT event_type::text AS e, actor::text AS a FROM public.audit_type_policy")
        policy_types = {r["e"] for r in policy}
        assert policy_types | DEFINER_ONLY_EVENTS == set(fresh["audit_event_type"])
        # every (type, actor) the allowlist grants is one the design table declares
        for r in policy:
            assert r["a"] in design[r["e"]], r
        assert _action_type_check(SQLX) == set(ACTION_TYPES) | {"unparseable"}, (
            _action_type_check(SQLX) ^ (set(ACTION_TYPES) | {"unparseable"})
        )
    finally:
        SQLX.run("postgres", f"DROP DATABASE IF EXISTS {NEW_DB}")


@pytest.mark.tc("TC-D.22")
def test_session_database_contract_parity(SQLX: Sqlx, bp_pg: int):
    """The fixture database (same migration path as compose's migrate service) agrees with the contracts,
    and alembic sees no drift there either."""
    enums = _enums(SQLX, DB)
    assert set(enums["failure_reason"]) == {f.value for f in FailureReason}
    assert set(enums["audit_event_type"]) == {a.value for a in AuditEventType}
    assert re.fullmatch(r"000\d", str(SQLX.val("bp_api", "SELECT version_num FROM alembic_version")))
    check = _alembic(SQLX, bp_pg, DB, "check")
    assert check.returncode == 0, check.stdout[-2000:] + check.stderr[-2000:]

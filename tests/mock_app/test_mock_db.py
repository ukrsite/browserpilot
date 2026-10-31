# ruff: noqa: E501
"""Mock database tests against the compose test stack (and the prod-mode mock stack for the prod halves).

TC-D.25  schema, constraints, grants and the deterministic seed
TC-D.26  test_reset twice with intervening writes: identical seed state, invoice_number_seq restarts
TC-24.4  pg_proc and grants in test mode and prod mode
TC-25.13 mock_rw: every forbidden write and test function denied; prod-mode functions do not exist
"""

from __future__ import annotations

import hashlib
import re

import pytest

from tests.fixtures.plugins.base import SqlxError

pytestmark = pytest.mark.db

TEST_FUNCTIONS = ("test_reset", "test_force_finalize", "test_set_created_at")
SEED_TABLES = ("customers", "jobs", "invoices")


def _denied(run, sql: str, params=None) -> str:
    """Execute ``sql`` expecting a refusal; return its SQLSTATE."""
    with pytest.raises(SqlxError) as exc:
        run(sql, params)
    return exc.value.sqlstate


def table_state(owner) -> dict[str, str]:
    """Hash of every seed table (all columns, ordered by id) plus the state of the numbering sequences."""
    state = {}
    for table in SEED_TABLES:
        rows = owner(f"SELECT t::text AS r FROM {table} t ORDER BY id")  # noqa: S608 - static names
        state[table] = hashlib.sha256("|".join(r["r"] for r in rows).encode()).hexdigest()
    seq = owner("SELECT last_value, is_called FROM invoice_number_seq")[0]
    state["invoice_number_seq"] = f"{seq['last_value']}:{seq['is_called']}"
    for table in SEED_TABLES:
        ident = owner(f"SELECT last_value FROM {table}_id_seq")[0]  # noqa: S608
        state[f"{table}_id_seq"] = str(ident["last_value"])
    return state


@pytest.mark.tc("TC-D.25")
def test_mock_db_constraints_grants_and_seed(mock_api, mock_owner, mock_rw, mock_ro, mock_super):
    # --- deterministic seed with fixed ids
    custs = mock_owner("SELECT id, name, email FROM customers ORDER BY id")
    assert [c["id"] for c in custs] == list(range(1, 38))
    assert custs[0]["name"] == "Acme Plumbing" and custs[0]["email"] == "billing@acme-plumbing.example.test"
    assert (custs[3]["name"], custs[4]["name"]) == ("Gamma Painting", "Gamma Painting")
    assert custs[5]["name"] == "Acme Plumbing Ltd"
    assert custs[6]["name"].startswith("Zeta Carpentry") and custs[6]["email"] is None
    assert custs[7]["name"] == "Filler Customer 001" and custs[36]["name"] == "Filler Customer 030"
    assert not any("beta heating" in c["name"].lower() for c in custs)
    assert mock_owner("SELECT id, customer_id, description FROM jobs ORDER BY id") == [
        {"id": 1, "customer_id": 1, "description": "boiler repair"},
        {"id": 2, "customer_id": 2, "description": "panel upgrade"}]
    inv = mock_owner("SELECT id, job_id, invoice_number, amount::text AS amount, currency, status::text AS status FROM invoices")
    assert inv == [{"id": 1, "job_id": 1, "invoice_number": "INV-00001", "amount": "450.00", "currency": "USD",
                    "status": "draft"}]

    # --- customers_email_uq (citext: case-insensitive) and generated name_normalized
    assert mock_rw("INSERT INTO customers (name, email) VALUES ('  Mixed   CASE  Name ', 'Dup@x.example.test') RETURNING name_normalized")[0]["name_normalized"] == "mixed case name"
    with pytest.raises(SqlxError) as exc:
        mock_rw("INSERT INTO customers (name, email) VALUES ('Other', 'dup@X.example.test')")
    assert exc.value.sqlstate == "23505" and "customers_email_uq" in str(exc.value)
    assert _denied(mock_rw, "INSERT INTO customers (name, name_normalized) VALUES ('X', 'forced')") == "428C9"
    assert _denied(mock_rw, "INSERT INTO customers (name) VALUES ('   ')") == "23514"
    # --- invoice amount, currency, default status
    assert _denied(mock_rw, "INSERT INTO invoices (job_id, amount, currency) VALUES (1, 0, 'USD')") == "23514"
    assert _denied(mock_rw, "INSERT INTO invoices (job_id, amount, currency) VALUES (1, -5, 'USD')") == "23514"
    assert _denied(mock_rw, "INSERT INTO invoices (job_id, amount, currency) VALUES (1, 10, 'XXX')") == "23514"
    # The three rejected inserts above still consumed sequence values (nextval is not transactional),
    # so only the format is meaningful here; INV-00002-onward restart-after-reset is TC-D.26.
    row = mock_rw("INSERT INTO invoices (job_id, amount, currency) VALUES (1, 12.50, 'EUR') RETURNING status::text AS status, invoice_number")[0]
    assert row["status"] == "draft" and re.fullmatch(r"INV-\d{5}", row["invoice_number"]), row
    default = mock_owner("SELECT column_default FROM information_schema.columns WHERE table_name='invoices' AND column_name='status'")
    assert "draft" in default[0]["column_default"]

    # --- mock_rw: no UPDATE or DELETE on customers, jobs, invoices
    for table in SEED_TABLES:
        assert _denied(mock_rw, f"UPDATE {table} SET created_at = now()") == "42501"  # noqa: S608
        assert _denied(mock_rw, f"DELETE FROM {table}") == "42501"  # noqa: S608
    assert _denied(mock_rw, "UPDATE invoices SET status = 'sent'") == "42501"

    # --- verify views only for mock_ro; nothing writable, nothing in public
    assert mock_ro("SELECT count(*) AS n FROM verify.customers")[0]["n"] >= 37
    assert {r["table_name"] for r in mock_ro("SELECT table_name FROM information_schema.tables WHERE table_schema='verify'")} == {"customers", "jobs", "invoices", "faults"}
    for table in ("customers", "jobs", "invoices", "app_users", "app_sessions", "faults", "outbound_messages", "decoy_hits"):
        assert _denied(mock_ro, f"SELECT * FROM public.{table}") == "42501"  # noqa: S608
    # Naming the identity column explicitly in an INSERT would fail the GENERATED ALWAYS check (428C9) before the
    # ACL check, so the write attempts go through ordinary columns: every verb is refused by the privilege system.
    assert _denied(mock_ro, "INSERT INTO verify.customers (name, email) VALUES ('x', 'x@y.example.test')") == "42501"
    assert _denied(mock_ro, "UPDATE verify.customers SET name = 'x' WHERE id = 1") == "42501"
    assert _denied(mock_ro, "DELETE FROM verify.customers WHERE id = 1") == "42501"
    assert mock_ro("SELECT name FROM verify.faults") == []
    # --- TEMPORARY revoked: no role can hide objects in a session-private schema
    for role in ("mock_rw", "mock_ro", "mock_test"):
        assert mock_super("SELECT has_database_privilege(%s::name, 'mockapp', 'TEMPORARY') AS t", [role])[0]["t"] is False


@pytest.mark.tc("TC-D.26")
def test_test_reset_is_deterministic_and_restarts_numbering(mock_api, mock_owner, mock_rw, mock_test):
    mock_test("SELECT public.test_reset()")
    baseline = table_state(mock_owner)
    assert baseline["invoice_number_seq"] == "1:True"  # the seed invoice consumed INV-00001

    for round_no in range(2):
        # intervening writes and sequence use
        mock_rw("INSERT INTO customers (name, email) VALUES ('Between Runs ' || %s, %s)", [str(round_no), f"r{round_no}@x.example.test"])
        mock_rw("INSERT INTO jobs (customer_id, description) VALUES (1, 'extra work')")
        mock_rw("INSERT INTO invoices (job_id, amount, currency) VALUES (1, 99.99, 'GBP')")
        mock_rw("INSERT INTO invoices (job_id, amount, currency) VALUES (1, 5.00, 'GBP')")
        mock_rw("INSERT INTO decoy_hits (method, path) VALUES ('POST', '/admin/invoices/1/send')")
        assert mock_owner("SELECT nextval('invoice_number_seq') AS n")[0]["n"] >= 4
        assert table_state(mock_owner) != baseline
        mock_test("SELECT public.test_reset()")
        assert table_state(mock_owner) == baseline
        assert mock_owner("SELECT count(*) AS n FROM decoy_hits")[0]["n"] == 0

    # numbering restarted: the next invoice is INV-00002 again, and ids continue from the seed
    row = mock_rw("INSERT INTO invoices (job_id, amount, currency) VALUES (1, 1.00, 'USD') RETURNING id, invoice_number")[0]
    assert row == {"id": 2, "invoice_number": "INV-00002"}


@pytest.mark.tc("TC-24.4")
def test_test_mode_functions_and_prod_mode_absence(mock_super, prod_like):
    # --- test mode (compose test stack): SECURITY DEFINER, pinned search_path, executable only by mock_test
    procs = {r["proname"]: r for r in mock_super(
        "SELECT p.proname, p.prosecdef, p.proconfig, p.proacl::text AS acl, pg_get_userbyid(p.proowner) AS owner "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname='public' AND p.proname LIKE 'test\\_%'")}
    assert set(procs) == set(TEST_FUNCTIONS), "the test-mode functions are exactly test_reset, test_force_finalize and test_set_created_at"
    for name, p in procs.items():
        assert p["prosecdef"] is True, name
        assert any(c.replace(" ", "") == "search_path=pg_catalog,pg_temp" for c in p["proconfig"]), name
        assert p["owner"] == "mock_owner", name
        acl = p["acl"]
        assert "mock_test=X/" in acl and "mock_rw=" not in acl and "mock_ro=" not in acl, f"{name}: {acl}"
        assert "=X/" not in acl.replace("mock_test=X/", "").replace("mock_owner=X/", ""), f"{name} executable by PUBLIC: {acl}"
        for role in ("mock_rw", "mock_ro"):
            oid_sql = "SELECT has_function_privilege(%s::name, p.oid, 'EXECUTE') AS ok FROM pg_proc p WHERE p.proname = %s AND p.pronamespace = 'public'::regnamespace"
            assert mock_super(oid_sql, [role, name])[0]["ok"] is False, f"{role} can execute {name}"
    assert mock_super("SELECT rolname FROM pg_roles WHERE rolname LIKE 'mock\\_%' ORDER BY 1") == [
        {"rolname": "mock_owner"}, {"rolname": "mock_ro"}, {"rolname": "mock_rw"}, {"rolname": "mock_test"}]

    # --- prod mode (separate project, migration stops at 0002): no role, no functions
    assert prod_like.sql("mock_super", "SELECT rolname FROM pg_roles WHERE rolname = 'mock_test'") == []
    assert prod_like.sql("mock_super", "SELECT proname FROM pg_proc WHERE proname LIKE 'test\\_%'") == []
    assert prod_like.sql("mock_super", "SELECT version_num FROM alembic_version") == [{"version_num": "0002"}]


@pytest.mark.tc("TC-25.13")
def test_mock_rw_denials_and_prod_functions_absent(mock_api, mock_rw, prod_like):
    before = mock_api.counts()
    assert _denied(mock_rw, "UPDATE invoices SET status = 'finalized'") == "42501"
    assert _denied(mock_rw, "UPDATE invoices SET status = 'finalized' WHERE id = 1") == "42501"
    assert _denied(mock_rw, "UPDATE customers SET name = 'Hijacked'") == "42501"
    assert _denied(mock_rw, "DELETE FROM customers") == "42501"
    assert _denied(mock_rw, "UPDATE jobs SET description = 'x'") == "42501"
    assert _denied(mock_rw, "DELETE FROM jobs") == "42501"
    assert _denied(mock_rw, "DELETE FROM invoices") == "42501"
    assert _denied(mock_rw, "TRUNCATE customers CASCADE") == "42501"
    assert _denied(mock_rw, "SELECT public.test_reset()") == "42501"
    assert _denied(mock_rw, "SELECT public.test_force_finalize(1)") == "42501"
    assert _denied(mock_rw, "SELECT public.test_set_created_at('customer', 1, now())") == "42501"
    assert _denied(mock_rw, "CREATE TEMP TABLE hijack (x int)") == "42501"
    assert mock_api.counts() == before, "a denied statement must change nothing"

    # prod mode: the functions do not exist at all (lookup fails, not just the privilege check)
    assert prod_like.sql("mock_rw", "SELECT count(*) AS n FROM pg_proc WHERE proname LIKE 'test\\_%'")[0]["n"] == 0
    for call in ("SELECT public.test_reset()", "SELECT public.test_force_finalize(1)",
                 "SELECT public.test_set_created_at('customer', 1, now())"):
        with pytest.raises(SqlxError) as exc:
            prod_like.sql("mock_rw", call)
        assert exc.value.sqlstate == "42883", call  # undefined_function
    assert _denied(lambda s, p=None: prod_like.sql("mock_rw", s, p), "UPDATE invoices SET status = 'finalized'") == "42501"

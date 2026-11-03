# ruff: noqa: E501
"""TC-D.27: the revoke state on both databases -- PUBLIC holds no reachable privilege anywhere.

Checked structurally against ``pg_catalog`` instead of ``has_*_privilege('PUBLIC', ...)``: PUBLIC is not a real
role and the pseudo-role string is exactly the ambiguity this gate must not inherit, while ``aclexplode`` reads
the GRANT/REVOKE truth the init scripts and migrations wrote (``grantee = 0`` is PUBLIC's OID). The clauses:
database level -- an explicit ``REVOKE ALL ON DATABASE FROM PUBLIC`` in both init scripts leaves ``pg_database``
with an explicit ACL and zero PUBLIC entries; schema level -- ``CREATE`` on ``public`` is gone in both (mock also
lost USAGE entirely via its init script's schema-wide ``REVOKE ALL ON SCHEMA public FROM PUBLIC``; main keeps the
harmless default USAGE, which is only inert because 0003 revoked every table in the path and every non-extension
function); object level -- every table in ``public``, and every *non-extension* function, carries no explicit PUBLIC
row, and where PUBLIC can still enter the schema (main: USAGE kept, CREATE revoked) every non-extension routine
also carries a non-NULL ACL (the non-NULL half is the non-vacuity guard: a freshly created object with a default
NULL ACL *is* the leak this clause exists to catch). In the mock DB the schema itself is stripped from PUBLIC, so
the one object Alembic creates after the migrations' grants -- ``alembic_version`` -- may keep its (unreachable)
default ACL; the clause pins that set to exactly that name so any future ungranted table fails it. Extension-member
functions -- citext's helpers in both databases -- are excluded exactly as migration 0003's targeted revoke
excludes them (they must stay callable, and are pure type-support routines with no product privilege surface; the
same exclusion the db-tier catalogue encodes). Finally the behavioural probe: TEMPORARY is false for every granted application
role in both databases (``bp_verify_definer``/NOLOGIN included), with CONNECT true as the positive control that
the same query would report a granted privilege as granted. mockapp is checked from its own superuser because it
is the second reachability surface of the same product.
"""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = [pytest.mark.int]

_Q_DB = (
    "SELECT (d.datacl IS NOT NULL) AS explicit_acl,"
    " (SELECT count(*)::bigint FROM aclexplode(d.datacl) a WHERE a.grantee = 0::oid) AS pub_rows"
    " FROM pg_database d WHERE d.datname = current_database()"
)
_Q_SCHEMA = (
    "SELECT (n.nspacl IS NOT NULL) AS explicit_acl,"
    " (SELECT count(*)::bigint FROM aclexplode(n.nspacl) a WHERE a.grantee = 0::oid) AS pub_rows,"
    " (SELECT count(*)::bigint FROM aclexplode(n.nspacl) a"
    "  WHERE a.grantee = 0::oid AND a.privilege_type = 'CREATE') AS pub_create"
    " FROM pg_namespace n WHERE n.nspname = 'public'"
)
_Q_TABLES = (
    "SELECT count(DISTINCT c.oid)::bigint AS rels,"
    " count(*) FILTER (WHERE c.relacl IS NULL)::bigint AS implicit_acl,"
    " string_agg(c.relname, ',' ORDER BY c.relname) FILTER (WHERE c.relacl IS NULL) AS implicit_names,"
    " coalesce(sum((SELECT count(*) FROM aclexplode(c.relacl) a WHERE a.grantee = 0::oid)), 0)::bigint AS pub_grants"
    " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
    " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')"
)
_Q_FUNCS = (
    "SELECT count(*)::bigint AS fns,"
    " count(*) FILTER (WHERE p.proacl IS NULL)::bigint AS implicit_acl,"
    " coalesce(sum((SELECT count(*) FROM aclexplode(p.proacl) a WHERE a.grantee = 0::oid)), 0)::bigint AS pub_grants"
    " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'"
    # extension-member routines are excluded exactly as migration 0003 excludes them (citext's helpers must
    # stay callable): membership is a pg_depend row on the extension, deptype 'e' (script) or 'x' (internal)
    " AND NOT EXISTS (SELECT 1 FROM pg_depend d"
    "  WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype IN ('e', 'x'))"
)


def _check_public_stripped(run: Any, app_roles: list[str], schema_usage_to_public: bool) -> None:
    row = run(_Q_DB)[0]
    assert row["explicit_acl"] is True and int(row["pub_rows"]) == 0, f"database ACL: {row}"

    row = run(_Q_SCHEMA)[0]
    assert row["explicit_acl"] is True and int(row["pub_create"]) == 0, f"schema public: {row}"
    if schema_usage_to_public:  # browserpilot: CREATE revoked only; mock: ALL revoked
        assert int(row["pub_rows"]) > 0, f"expected residual USAGE-to-PUBLIC row: {row}"
    else:
        assert int(row["pub_rows"]) == 0, f"schema public still reachable by PUBLIC: {row}"

    row = run(_Q_TABLES)[0]
    assert int(row["rels"]) > 0 and int(row["pub_grants"]) == 0, row
    if schema_usage_to_public:
        # PUBLIC can enter the schema, so any object left at its default ACL would be reachable: zero allowed
        # (main's alembic_version got an explicit strip from 0003's blanket REVOKE, created before the first
        # migration ran).
        assert int(row["implicit_acl"]) == 0, row
    else:
        # schema public itself is stripped from PUBLIC, so a default ACL is NOT reachable here; only
        # alembic_version keeps one (Alembic creates it AFTER the per-table grants of the migrations ran) --
        # pinned exactly so any future table left without explicit grants fails this clause.
        assert (row["implicit_names"] or "") == "alembic_version", row
    row = run(_Q_FUNCS)[0]
    assert int(row["fns"]) > 0 and int(row["implicit_acl"]) == 0 and int(row["pub_grants"]) == 0, row

    listed = ", ".join(f"('{r}')" for r in app_roles)
    rows = run(
        f"SELECT r.rolname, has_database_privilege(r.rolname, current_database(), 'TEMPORARY') AS tmp,"
        f" has_database_privilege(r.rolname, current_database(), 'CONNECT') AS conn"
        f" FROM (VALUES {listed}) r(rolname)"
    )
    assert len(rows) == len(app_roles)
    for r in rows:
        assert r["tmp"] is False, f"TEMPORARY still reachable by {r['rolname']}"
    assert rows[0]["conn"] is True, f"positive control failed for {rows[0]['rolname']}"


@pytest.mark.tc("TC-D.27")
def test_public_has_no_privileges_on_either_database(sqlx: Any, mock_super: Any) -> None:
    # browserpilot: init 01-roles.sh + alembic 0003; bp_verify_definer is NOLOGIN but still a privilege subject
    _check_public_stripped(sqlx("owner"), ["bp_api", "bp_orch", "bp_verifier", "bp_verify_definer"], True)
    # mockapp: mock-db init 01-roles.sh + mock_app alembic 0001/0003
    _check_public_stripped(mock_super, ["mock_rw", "mock_ro", "mock_test"], False)

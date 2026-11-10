# ruff: noqa: E501
"""TC-D.7 (plan S9): every BrowserPilot process connects to PostgreSQL as its own least-privilege role.

Legs, all runtime: the three DB-touching services (api, orchestrator, verifier) carry exactly one
``*_DATABASE_URL`` whose username is their own role and never ``bp_owner``; a live connection opened as
each role reports that same ``current_user`` back; the browser worker carries no database URL at all
(contract C5); and the only service whose URL names ``bp_owner`` is ``migrate`` — the ``bp-admin`` CLI runs
inside that same image, so it shares its environment (the verify-audit-chain helper runs ``bp-admin`` as
``stack.run("run", ..., "migrate", "bp-admin", ...)``).
"""

from __future__ import annotations

import re
from typing import Any

import pytest

pytestmark = [pytest.mark.int, pytest.mark.tc("TC-D.7")]

_USER_RE = re.compile(r"postgresql(?:\+\w+)?://(?P<user>[^:@/]+)")

# service -> its own env var prefix (contract C10)
_EXPECTED = {"api": "BP_API", "orchestrator": "BP_ORCH", "verifier": "BP_VERIFIER"}


def _env_map(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key] = value
    return out


def _db_urls(text: str) -> dict[str, str]:
    return {k: v for k, v in _env_map(text).items() if k.endswith("_DATABASE_URL")}


def _url_user(url: str) -> str:
    m = _USER_RE.match(url)
    assert m, url
    return m.group("user")


def test_live_services_connect_as_their_own_role(stack: Any) -> None:
    for svc, prefix in _EXPECTED.items():
        urls = _db_urls(stack.run("exec", "-T", svc, "env").stdout)
        mine = {k: v for k, v in urls.items() if k.startswith(prefix + "_")}
        assert len(mine) == 1, f"{svc} database URLs: {mine}"
        user = _url_user(next(iter(mine.values())))
        assert user == "bp_" + {"api": "api", "orchestrator": "orch", "verifier": "verifier"}[svc], (svc, user)
        assert user != "bp_owner", svc


def test_worker_has_no_database_url(stack: Any) -> None:
    urls = _db_urls(stack.run("exec", "-T", "browser-worker", "env").stdout)
    assert urls == {}, urls


def test_migrate_and_bp_admin_are_the_only_bp_owner_users(stack: Any) -> None:
    # migrate's command runs alembic + sync-profiles as bp_owner; `compose run ... env` shows the same
    # environment the entrypoint would have.
    urls = _db_urls(stack.run("run", "--rm", "--no-deps", "-T", "migrate", "env", timeout=120).stdout)
    assert urls, "migrate has no *_DATABASE_URL"
    assert all(_url_user(v) == "bp_owner" for v in urls.values()), urls
    # every other BrowserPilot service must not name bp_owner anywhere in its environment
    for svc in ("api", "orchestrator", "verifier", "browser-worker"):
        text = stack.run("exec", "-T", svc, "env").stdout
        assert "bp_owner@" not in text, svc


def test_current_user_matches_the_role_under_test(sqlx: Any) -> None:
    for role, user in (("owner", "bp_owner"), ("bp_api", "bp_api"), ("bp_orch", "bp_orch"), ("bp_verifier", "bp_verifier")):
        rows = sqlx(role)("SELECT current_user AS u")
        assert rows == [{"u": user}], (role, rows)

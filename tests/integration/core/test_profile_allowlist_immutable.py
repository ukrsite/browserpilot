# ruff: noqa: E501
"""TC-D.9: the browser-profile allowlist is operator-side config, not application-writable state.

``browser_profiles`` rows decide which origins and path prefixes the worker may ever touch, so an application role
that could edit them would rewrite its own network boundary: the full INSERT / origin-UPDATE / hash-UPDATE / DELETE
matrix is refused with 42501 for both bp_api and bp_orch, while their granted SELECT still reads the real row
(the denials therefore come from write grants, not from a missing relation). The immutability half is the
``config_sha256`` stability: the hash the loader computes from ``config/profiles.yaml`` (canonical JSON, rfc8785)
is the value stored by the ``bp-admin sync-profiles`` path, and a full reload cycle -- the one legitimate writer,
run as bp_owner with the SSRF-guarded loader against a live table that already holds the row -- leaves the stored
hash byte-identical. The QA clause "unchanged after every agent scenario" holds suite-wide, not per-scenario:
``bp_base`` re-upserts the profile for every test and no granted role holds any write grant at all, so no agent
path in any other test file can have touched the table in between.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from browserpilot.profiles.loader import load_profiles, profile_config_sha256

from tests.fixtures.plugins.base import PROFILE_ID, ROOT, SqlxError, Stack

pytestmark = [pytest.mark.int]


@pytest.mark.tc("TC-D.9")
def test_browser_profiles_writes_refused_and_hash_stable_across_reload(stack: Stack, sqlx: Any) -> None:
    profile = load_profiles(ROOT / "config/profiles.yaml", {"mock-app", "localhost"})[PROFILE_ID]
    sha = profile_config_sha256(profile)
    assert len(sha) == 64

    ghost = str(uuid.uuid4())
    denials = [
        (
            "INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path,"
            " default_currency, credential_ref_names, config, config_sha256)"
            " VALUES (%s, 'rogue', 'https://evil.example', ARRAY['/'], '/login', 'USD', ARRAY['x'],"
            " '{}'::jsonb, %s)",
            ["s7a_rogue", "f" * 64],
        ),
        ("UPDATE browser_profiles SET origin = 'https://evil.example' WHERE id = %s", [PROFILE_ID]),
        ("UPDATE browser_profiles SET config_sha256 = %s WHERE id = %s", ["e" * 64, PROFILE_ID]),
        ("DELETE FROM browser_profiles WHERE id = %s", [ghost]),
    ]
    for role in ("bp_api", "bp_orch"):
        for sql, params in denials:
            with pytest.raises(SqlxError) as exc:
                sqlx(role)(sql, params)
            assert exc.value.sqlstate == "42501", f"{role}: {sql} -> {exc.value}"
        # positive control: the same roles do hold SELECT on the real row
        rows = sqlx(role)("SELECT config_sha256 FROM browser_profiles WHERE id = %s", [PROFILE_ID])
        assert [r["config_sha256"] for r in rows] == [sha]

    # the legitimate reload: bp-admin sync-profiles (bp_owner, SSRF-guarded loader) over the existing row
    proc = stack.run("run", "--rm", "--no-deps", "-T", "migrate", "bp-admin", "sync-profiles")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"{PROFILE_ID}@{sha[:8]}" in proc.stdout
    rows = sqlx("owner")("SELECT config_sha256 FROM browser_profiles WHERE id = %s", [PROFILE_ID])
    assert rows[0]["config_sha256"] == sha

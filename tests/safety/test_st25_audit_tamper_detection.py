# ruff: noqa: E501
"""TC-I.24 - modified, deleted, reordered and truncated audit events make ``bp-admin verify-audit-chain`` fail.

QA §4.1 I.24 (SI-24): members TC-13.8 (tests/db/test_repos.py) and TC-13.14 (test_audit.py) already cover
the CLI and the Python recomputation; this driver re-runs all four tamper classes from the security tier,
each on its own chain, and pins the first bad ``seq`` the CLI reports. Tampering goes through
``DISABLE TRIGGER ALL`` by the table owner - the only write path that survives the S2 hardening (the offline
DBA threat), so what the guards cannot stop, the chain must expose.
"""

from __future__ import annotations

import pytest
from browserpilot.admin import cli

from tests.db.test_repos import _seed_task_chain, _tamper_owner, _url

pytestmark = [pytest.mark.db, pytest.mark.sec]


def _blamed(out: str, chain, seq: int) -> bool:
    """The CLI prints one line per broken chain; blame must land on the tampered chain."""
    return any(line.startswith(f"chain {chain}") and f"BROKEN at seq {seq}" in line for line in out.splitlines())


@pytest.mark.tc("TC-I.24")
def test_verify_audit_chain_catches_every_tamper_class(scn, SQLX, bp_pg, capsys, monkeypatch):
    monkeypatch.setenv("BP_MIGRATE_DATABASE_URL", _url("bp_owner", bp_pg))

    # clean baseline: every chain in the database verifies
    untouched = _seed_task_chain(scn, SQLX, 3)  # seqs: 1 task.created, 2..4 system.find_customer
    assert cli.main(["verify-audit-chain"]) == 0
    assert SQLX.val("postgres", "SELECT ok FROM audit_verify_chain($1)", untouched) is True

    # (a) modified payload of the last event -> blamed at its own seq
    modified = _seed_task_chain(scn, SQLX, 3)
    _tamper_owner(SQLX, 'UPDATE audit_events SET payload = \'{"count": 42}\'::jsonb WHERE chain_id = $1 AND seq = 4', modified)
    assert cli.main(["verify-audit-chain"]) == 1
    assert _blamed(capsys.readouterr().out, modified, 4)

    # (b) deleted middle event -> the first row after the gap is blamed
    deleted = _seed_task_chain(scn, SQLX, 3)
    _tamper_owner(SQLX, "DELETE FROM audit_events WHERE chain_id = $1 AND seq = 3", deleted)
    assert cli.main(["verify-audit-chain"]) == 1
    assert _blamed(capsys.readouterr().out, deleted, 4)

    # (c) swapped seq of two adjacent events -> mismatch at the first swapped row
    swapped = _seed_task_chain(scn, SQLX, 3)
    # a two-step move (park on 99 first) - a direct CASE swap would hit the unique (chain_id, seq) constraint mid-statement
    _tamper_owner(SQLX, "UPDATE audit_events SET seq = 99 WHERE chain_id = $1 AND seq = 3", swapped)
    _tamper_owner(SQLX, "UPDATE audit_events SET seq = 3 WHERE chain_id = $1 AND seq = 4", swapped)
    _tamper_owner(SQLX, "UPDATE audit_events SET seq = 4 WHERE chain_id = $1 AND seq = 99", swapped)
    assert cli.main(["verify-audit-chain"]) == 1
    assert _blamed(capsys.readouterr().out, swapped, 3)

    # (d) truncated tail -> detected through audit_chains.last_hash, reported one past the end
    truncated = _seed_task_chain(scn, SQLX, 2)
    _tamper_owner(SQLX, "DELETE FROM audit_events WHERE chain_id = $1 AND seq = 3", truncated)
    assert cli.main(["verify-audit-chain"]) == 1
    assert _blamed(capsys.readouterr().out, truncated, 3)

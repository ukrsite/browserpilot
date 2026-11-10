# ruff: noqa: E501
"""TC-N.15 (plan S9, T3): ``bp-admin verify-audit-chain`` over the whole release stack exits 0.

Runs after every leg that wrote audit events (the N.7 flake matrix, the N.12 soak, the N.1 load tasks) but
before N.22's volume teardown, so the claim covers the FULL release run's chains: every ``audit_chains``
row hashes end-to-end (prev_hash -> sha256 payload) with no gaps and no seq collisions. The fixture helper
executes ``bp-admin verify-audit-chain`` inside the migrate image (the only service whose URL names
``bp_owner``, TC-D.7) and returns its exit code.
"""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = [pytest.mark.sec, pytest.mark.tc("TC-N.15")]


def test_audit_chain_integrity_over_the_release_run(verify_audit_chain: Any) -> None:
    rc = verify_audit_chain()
    assert rc == 0, f"verify-audit-chain exited {rc} over the release stack"

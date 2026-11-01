# ruff: noqa: E501
"""Role self-check at startup (TC-6.19 verifier half, support for S6): a verifier must not run as the wrong role.

Misconfiguration is a hard stop: nothing is claimed, nothing is written — the process refuses to start.
"""

from __future__ import annotations

from typing import Any

import pytest
from browserpilot.verifier.client import MockVerifyClient
from browserpilot.verifier.main import StartupError, VerifierService
from browserpilot.verifier.settings import VerifierSettings

from tests.verifier.conftest import VERIFY_KEY

pytestmark = pytest.mark.db


@pytest.mark.parametrize("role", ["bp_owner", "bp_api", "bp_orch"])
def test_start_refuses_wrong_database_role(SQLX: Any, role: str):  # noqa: N803, ARG001
    from tests.api.conftest import PW  # noqa: PLC0415

    settings = VerifierSettings(
        database_url=f"postgresql+asyncpg://{role}:{PW[role]}@127.0.0.1:{SQLX.port}/browserpilot",
        api_key=VERIFY_KEY,
        instance_id="verifier-misconfigured",
    )
    svc = VerifierService(settings, client=MockVerifyClient("http://mock-app:8082", VERIFY_KEY))
    try:
        with pytest.raises(StartupError) as exc:
            SQLX.arun(svc.start())
        # the message names the role it found and the role it required — and nothing was verified
        assert role in str(exc.value) and "bp_verifier" in str(exc.value)
    finally:
        SQLX.arun(svc.stop())


def test_correct_role_starts_and_beats(SQLX: Any, verifier_services, fake_store):  # noqa: N803
    import asyncio  # noqa: PLC0415

    svc = verifier_services.make(SQLX, fake_store, instance="verifier-selfcheck")
    SQLX.arun(svc.start())  # no raise as bp_verifier
    SQLX.arun(asyncio.sleep(0.12))
    SQLX.arun(svc.stop())
    assert (
        SQLX.val("bp_owner", "SELECT instance FROM service_heartbeats WHERE service = 'verifier'")
        == "verifier-selfcheck"
    )

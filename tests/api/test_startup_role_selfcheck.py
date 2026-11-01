# ruff: noqa: E501
"""API startup role self-check (TC-6.19 support): the app refuses to serve under the wrong DB role.

The privilege model is only real if a misconfigured ``BP_API_DATABASE_URL`` is caught at boot — not
silently widened or narrowed at first query.
"""

from __future__ import annotations

from typing import Any

import pytest
from browserpilot.api.app import create_app
from browserpilot.api.settings import ApiSettings

from tests.api.conftest import ORIGIN, PW

pytestmark = pytest.mark.db


@pytest.mark.parametrize("role", ["bp_owner", "bp_orch", "bp_verifier"])
def test_app_startup_refuses_wrong_database_role(SQLX: Any, role: str):  # noqa: N803
    settings = ApiSettings(
        database_url=f"postgresql+asyncpg://{role}:{PW[role]}@127.0.0.1:{SQLX.port}/browserpilot",
        public_origin=ORIGIN,
        cookie_secure=False,
    )
    app = create_app(settings)
    with pytest.raises(Exception) as exc:  # the exact class is S6's to own
        cm = app.router.lifespan_context(app)
        entered = False
        try:
            SQLX.arun(cm.__aenter__())
            entered = True
        finally:
            if (
                entered
            ):  # wrong role must have refused at startup — close the pool if it somehow ran
                SQLX.arun(cm.__aexit__(None, None, None))
    assert "bp_api" in str(exc.value), exc.value
    assert role in str(exc.value), exc.value

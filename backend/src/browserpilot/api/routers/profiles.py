# ruff: noqa: E501
"""GET /api/profiles (API contract 6.5): the enabled-profile projection for the submission form.

Read-only: profile configuration ships via ``bp-admin sync-profiles``, never through the API.
"""

from __future__ import annotations

from fastapi import APIRouter

from browserpilot.api.deps import Engine, Session
from browserpilot.db.repos import profiles as profiles_repo

router = APIRouter(prefix="/api/profiles")


@router.get("")
async def list_profiles(_sess: Session, engine: Engine):  # noqa: ANN201
    async with engine.connect() as conn:
        rows = await profiles_repo.list_enabled(conn)
    return {
        "items": [
            {
                "id": r["id"],
                "display_name": r["display_name"],
                "origin": r["origin"],
                "allowed_path_prefixes": r["allowed_path_prefixes"],
                "default_currency": r["default_currency"],
            }
            for r in rows
        ]
    }

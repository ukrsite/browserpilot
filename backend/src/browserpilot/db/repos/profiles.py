# ruff: noqa: E501
"""browser_profiles repository (DB schema 3.1).

Table-level writes belong to the schema owner only; the sole writer path is ``bp-admin sync-profiles`` (TC-7.13:
an allowlist can never change through an API or model-driven path). ``bp_api`` / ``bp_orch`` hold SELECT only.
The upsert is idempotent against the BASE fixture's seeded row: the yaml is the source of truth.
"""

from __future__ import annotations

from collections.abc import Mapping

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.db.models import BrowserProfile as ProfileRow
from browserpilot.profiles.loader import profile_config_sha256


async def upsert(conn: AsyncConnection, profile: BrowserProfile) -> None:
    """Insert or replace one profile row; ``config`` is the canonical dump, ``config_sha256`` its JCS hash."""
    dump = profile.model_dump(mode="json")
    stmt = (
        pg.insert(ProfileRow)
        .values(
            id=profile.id,
            display_name=profile.display_name,
            origin=profile.origin,
            allowed_path_prefixes=profile.allowed_path_prefixes,
            login_path=profile.login_path,
            default_currency=profile.default_currency,
            credential_ref_names=profile.credential_ref_names,
            config=dump,
            config_sha256=profile_config_sha256(profile),
            enabled=profile.enabled,
        )
        .on_conflict_do_update(
            index_elements=[ProfileRow.id],
            set_={
                "display_name": profile.display_name,
                "origin": profile.origin,
                "allowed_path_prefixes": profile.allowed_path_prefixes,
                "login_path": profile.login_path,
                "default_currency": profile.default_currency,
                "credential_ref_names": profile.credential_ref_names,
                "config": dump,
                "config_sha256": profile_config_sha256(profile),
                "enabled": profile.enabled,
                "updated_at": sa.func.now(),
            },
        )
    )
    await conn.execute(stmt)


async def get(conn: AsyncConnection, profile_id: str) -> dict[str, object] | None:
    r = await conn.execute(
        sa.select(*ProfileRow.__table__.columns).where(ProfileRow.id == profile_id)
    )
    row = r.mappings().first()
    return dict(row) if row is not None else None


async def all_ids(conn: AsyncConnection) -> Mapping[str, str]:
    """profile id -> config_sha256 for every row (the sync audit payload)."""
    r = await conn.execute(sa.select(ProfileRow.id, ProfileRow.config_sha256))
    return {row[0]: row[1] for row in r}


async def list_enabled(conn: AsyncConnection) -> list[dict[str, object]]:
    """The public projection only (API 7.2): no credentials, no config, no login path."""
    r = await conn.execute(
        sa.select(
            ProfileRow.id,
            ProfileRow.display_name,
            ProfileRow.origin,
            ProfileRow.allowed_path_prefixes,
            ProfileRow.default_currency,
        )
        .where(ProfileRow.enabled.is_(True))
        .order_by(ProfileRow.id.asc())
    )
    return [dict(x) for x in r.mappings()]

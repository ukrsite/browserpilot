# ruff: noqa: E501
"""Background expiry purge for the API-owned housekeeping tables (API contracts §5 note, NFR-10).

Every tick deletes: sessions whose absolute expiry or 7-day revoke grace has passed, and idle login-throttle
rows (never an unexpired lock). Snapshots are NOT purged here: bp_api holds no DELETE grant on snapshots
(the janitor path is owned elsewhere). A failing tick is logged and the loop continues - the DB is the
source of truth for what must be deleted, so a dropped tick only delays cleanup.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from browserpilot.db.repos import login_throttle, sessions

log = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 60.0


async def purge_loop(engine: Any, interval: float = DEFAULT_INTERVAL_SECONDS) -> None:  # noqa: ANN401
    while True:
        try:
            await asyncio.sleep(interval)
            async with engine.begin() as conn:
                await sessions.purge_expired(conn)
                await login_throttle.purge_idle(conn)
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001  (a purge tick must never bring the API down)
            log.warning("expiry purge tick failed", exc_info=True)

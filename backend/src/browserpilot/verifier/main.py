# ruff: noqa: E501
"""Verifier composition root (architecture 10): ``python -m browserpilot.verifier.main``.

Polls VERIFYING tasks (FOR UPDATE SKIP LOCKED + verify lease, no report check), reads mock-verify, computes
the customer-scope checks and calls ``verifier_complete`` (the only write path to SUCCEEDED / FAILED from
VERIFYING). The work is read-only and idempotent, so a crash mid-verification is safe.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.db.engine import current_role, make_engine
from browserpilot.db.repos import verification as verification_repo
from browserpilot.observability.redaction import configure_logging, id_scope, install_json_logging
from browserpilot.verifier.checks import run_checks
from browserpilot.verifier.client import MockVerifyClient
from browserpilot.verifier.settings import VerifierSettings

log = logging.getLogger("browserpilot.verifier")

EXPECTED_ROLE = "bp_verifier"


class StartupError(RuntimeError):
    """The process is misconfigured and must not verify anything."""


class VerifierService:
    def __init__(
        self, settings: VerifierSettings, *, client: MockVerifyClient | None = None
    ) -> None:
        self.settings = settings
        self.engine: AsyncEngine = make_engine(settings.database_url.get_secret_value())
        self.client = client or MockVerifyClient(
            settings.mock_verify_url,
            settings.api_key.get_secret_value(),
            attempts=settings.read_attempts,
            retry_seconds=settings.read_retry_seconds,
            timeout_s=settings.request_timeout_seconds,
        )
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        async with self.engine.connect() as conn:
            role = await current_role(conn)
        if role != EXPECTED_ROLE:
            raise StartupError(f"verifier connected as {role!r}, expected {EXPECTED_ROLE!r}")
        self._tasks = [
            asyncio.create_task(self._poll_forever(), name="verify-poll"),
            asyncio.create_task(self._heartbeat_forever(), name="verify-heartbeat"),
        ]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.client.aclose()
        await self.engine.dispose()

    async def _heartbeat_forever(self) -> None:
        while True:
            try:
                async with self.engine.begin() as conn:
                    await verification_repo.beat(conn, self.settings.instance_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("verifier heartbeat failed")
            await asyncio.sleep(self.settings.heartbeat_seconds)

    async def _poll_forever(self) -> None:
        while True:
            try:
                worked = await self.verify_one()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("verification tick failed")
                worked = False
            if not worked:
                await asyncio.sleep(self.settings.poll_seconds)

    async def verify_one(self) -> bool:
        """Claim one VERIFYING task, verify it and complete it. True when a task was claimed."""
        started = datetime.now(UTC)
        async with self.engine.begin() as conn:
            claimed = await verification_repo.claim_verifying(conn, self.settings.instance_id)
            # the heartbeat rides the claim transaction: an instance that only ever calls verify_one
            # (no start()) still identifies itself in service_heartbeats (TC-26.2 restart half)
            await verification_repo.beat(conn, self.settings.instance_id)
            if claimed is None:
                return False
            records = await verification_repo.record_ids(conn, claimed["id"])
        task_id = claimed["id"]
        params: dict[str, Any] = claimed["params"] or {}
        # TC-N.16: every line this verification produces carries the task/correlation id.
        with id_scope(task_id=str(task_id), correlation_id=str(task_id)):
            overall, safety, checks = await run_checks(
                self.client, params, records, skew_seconds=self.settings.freshness_skew_seconds
            )
            async with self.engine.begin() as conn:
                applied = await verification_repo.complete(
                    conn,
                    task_id=task_id,
                    overall=overall,
                    safety_violation=safety,
                    checks=checks,
                    identity=self.settings.instance_id,
                    started_at=started,
                )
            log.info("verified overall=%s applied=%s", overall, applied)
        return True


async def _amain() -> None:
    service = VerifierService(VerifierSettings.from_env())
    await service.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        await service.stop()


def main() -> None:
    settings = VerifierSettings.from_env()
    # TC-N.16: same JSON identity layer as every other process; the mock-verify key is a secret value.
    configure_logging([settings.api_key.get_secret_value()])
    install_json_logging()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_amain())


if __name__ == "__main__":
    main()

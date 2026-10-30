# ruff: noqa: E501
"""Orchestrator composition root (architecture 5.1): ``python -m browserpilot.orchestrator.main``.

Loops: intake, scheduler (+ ``run_task`` coroutines), approval expiry sweeper (5 s), janitor (30 s) and the
``orchestrator_status`` upsert (10 s). NOTIFY hints are not used yet: every loop polls, and the poll is the
correctness path. The instance id is a fresh random value at every start.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import signal
from collections.abc import Awaitable, Callable

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.db.engine import current_role, make_engine
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.orchestrator.agent_loop import AgentRunner, Scheduler
from browserpilot.orchestrator.intake import IntakeLoop
from browserpilot.orchestrator.llm.context_builder import ContextBuilder
from browserpilot.orchestrator.llm.gateway import LLMGateway
from browserpilot.orchestrator.llm.redactor import Redactor
from browserpilot.orchestrator.settings import OrchestratorSettings
from browserpilot.orchestrator.worker_client import WorkerClient
from browserpilot.profiles.loader import load_profiles, parse_host_allowlist

log = logging.getLogger("browserpilot.orchestrator")

EXPECTED_ROLE = "bp_orch"


class StartupError(RuntimeError):
    """The process is misconfigured and must not schedule tasks."""


class OrchestratorService:
    def __init__(
        self, settings: OrchestratorSettings, *, worker: WorkerClient | None = None
    ) -> None:
        self.settings = settings
        self.engine: AsyncEngine = make_engine(settings.database_url.get_secret_value())
        self.worker = worker or WorkerClient(
            settings.worker_url,
            settings.worker_rpc_token.get_secret_value(),
            timeout_s=settings.worker_timeout_seconds,
        )
        self._tasks: list[asyncio.Task[None]] = []
        self._scheduler: Scheduler | None = None

    async def start(self) -> None:
        s = self.settings
        async with self.engine.connect() as conn:
            role = await current_role(conn)
        if role != EXPECTED_ROLE:
            raise StartupError(f"orchestrator connected as {role!r}, expected {EXPECTED_ROLE!r}")
        profiles = load_profiles(s.profiles_file, parse_host_allowlist(s.profile_host_allowlist))
        redactor = Redactor(s.provider_secrets)
        gateway = LLMGateway.from_config(
            s.provider,
            s.provider_config,
            redactor,
            model_label=s.model or s.provider,
            backoff_base_s=s.gateway_backoff_base_seconds,
        )
        builder = ContextBuilder(redactor)
        intake = IntakeLoop(
            self.engine,
            gateway,
            builder,
            profiles,
            instance=s.instance_id,
            poll_s=s.poll_seconds,
            heartbeat_s=s.heartbeat_seconds,
        )
        runner = AgentRunner(
            self.engine,
            self.worker,
            gateway,
            builder,
            redactor,
            profiles,
            instance=s.instance_id,
            poll_s=s.poll_seconds,
            heartbeat_s=s.heartbeat_seconds,
            keepalive_s=s.keepalive_seconds,
        )
        scheduler = Scheduler(
            self.engine, runner, profiles, instance=s.instance_id, poll_s=s.poll_seconds
        )
        self._scheduler = scheduler

        async def sweep() -> None:
            async with self.engine.begin() as conn:
                await approvals_repo.expire_due(conn)

        async def status() -> None:
            await self._upsert_status(gateway)

        self._tasks = [
            asyncio.create_task(intake.run_forever(), name="intake"),
            asyncio.create_task(scheduler.run_forever(), name="scheduler"),
            asyncio.create_task(_every(s.sweeper_seconds, sweep, "sweeper"), name="sweeper"),
            asyncio.create_task(
                _every(s.janitor_seconds, scheduler.janitor_tick, "janitor"), name="janitor"
            ),
            asyncio.create_task(_every(s.status_seconds, status, "status"), name="status"),
        ]
        log.info("orchestrator %s started (provider=%s)", s.instance_id, s.provider)

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.worker.aclose()
        await self.engine.dispose()

    async def _upsert_status(self, gateway: LLMGateway) -> None:
        s = self.settings
        worker_ok = await self.worker.healthy()
        problems: list[str] = [] if worker_ok else ["worker_unreachable"]
        async with self.engine.begin() as conn:
            await conn.execute(
                sa.text(
                    "INSERT INTO orchestrator_status "
                    "(id, instance, provider, model, structured_mode, key_configured, problems, worker_ok, mock_app_ok, beat_at) "
                    "VALUES (1, :i, :p, :m, NULL, :k, CAST(:pr AS jsonb), :w, false, now()) "
                    "ON CONFLICT (id) DO UPDATE SET instance = EXCLUDED.instance, provider = EXCLUDED.provider, "
                    "model = EXCLUDED.model, key_configured = EXCLUDED.key_configured, problems = EXCLUDED.problems, "
                    "worker_ok = EXCLUDED.worker_ok, beat_at = now()"
                ),
                {
                    "i": s.instance_id,
                    "p": gateway.provider_name,
                    "m": gateway.model_label,
                    "k": bool(s.provider_secrets) or gateway.provider_name == "scripted",
                    "pr": json.dumps(problems),
                    "w": worker_ok,
                },
            )


async def _every(seconds: float, fn: Callable[[], Awaitable[object]], name: str) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("%s failed", name)
        await asyncio.sleep(seconds)


async def _amain() -> None:
    service = OrchestratorService(OrchestratorSettings.from_env())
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
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_amain())


if __name__ == "__main__":
    main()

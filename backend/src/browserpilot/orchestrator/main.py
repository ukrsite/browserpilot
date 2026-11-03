# ruff: noqa: E501
"""Orchestrator composition root (architecture 5.1): ``python -m browserpilot.orchestrator.main``.

Loops: intake, scheduler (+ ``run_task`` coroutines), approval expiry sweeper (5 s), janitor (30 s) and the
``orchestrator_status`` upsert (10 s, plan S7a: every beat is a full snapshot, including registry problems
and the mock-app probe, so ``/ready`` and ``/api/providers`` work against a real orchestrator). NOTIFY hints
are not used yet: every loop polls, and the poll is the correctness path. The instance id is a fresh random
value at every start.

A provider that cannot be built (unknown name, missing key, missing base URL — TC-11.16 / TC-P.19) does not
kill the process: the scheduling loops never start (tasks stay PENDING) and the status loop keeps beating
``key_configured=false`` with the problem listed, which is exactly what makes ``/ready`` answer 503 naming
``provider_config``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import sys
import traceback
from collections.abc import Awaitable, Callable

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.db.engine import current_role, make_engine
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.db.repos import status as status_repo
from browserpilot.observability.redaction import configure_logging, get_processor
from browserpilot.orchestrator import redaction_sink
from browserpilot.orchestrator.agent_loop import AgentRunner, Scheduler
from browserpilot.orchestrator.intake import IntakeLoop
from browserpilot.orchestrator.llm.context_builder import ContextBuilder
from browserpilot.orchestrator.llm.gateway import (
    LLMGateway,
    ProviderConfigError,
    UnknownProviderError,
)
from browserpilot.orchestrator.llm.redactor import Redactor
from browserpilot.orchestrator.settings import OrchestratorSettings
from browserpilot.orchestrator.worker_client import WorkerClient
from browserpilot.profiles.loader import load_profiles, parse_host_allowlist

log = logging.getLogger("browserpilot.orchestrator")

EXPECTED_ROLE = "bp_orch"
PROBE_TIMEOUT_S = 3.0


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
        self._gateway: LLMGateway | None = None
        self._provider_problem: str | None = None
        self._instance = settings.instance_id

    async def start(self) -> None:
        s = self.settings
        async with self.engine.connect() as conn:
            role = await current_role(conn)
        if role != EXPECTED_ROLE:
            raise StartupError(f"orchestrator connected as {role!r}, expected {EXPECTED_ROLE!r}")
        profiles = load_profiles(s.profiles_file, parse_host_allowlist(s.profile_host_allowlist))
        configure_logging(s.provider_secrets)
        redactor = Redactor(s.provider_secrets, on_redaction=redaction_sink.on_redaction)
        try:
            gateway = LLMGateway.from_config(
                s.provider,
                s.provider_config,
                redactor,
                model_label=s.model or s.provider,
                backoff_base_s=s.gateway_backoff_base_seconds,
            )
        except (ProviderConfigError, UnknownProviderError) as exc:
            # TC-11.16: the orchestrator refuses to schedule; the status beat carries the problem.
            gateway = None
            self._provider_problem = str(exc) or "provider_config_invalid"
            log.error("provider configuration rejected: %s", self._provider_problem)
        self._gateway = gateway
        builder = ContextBuilder(redactor)

        async def sweep() -> None:
            async with self.engine.begin() as conn:
                await approvals_repo.expire_due(conn)

        async def status() -> None:
            await self._upsert_status()

        if gateway is not None:
            intake = IntakeLoop(
                self.engine,
                gateway,
                builder,
                profiles,
                instance=s.instance_id,
                poll_s=s.poll_seconds,
                heartbeat_s=s.heartbeat_seconds,
                lease_ttl_s=s.lease_ttl_seconds,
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
                lease_ttl_s=s.lease_ttl_seconds,
            )
            scheduler = Scheduler(
                self.engine,
                runner,
                profiles,
                instance=s.instance_id,
                poll_s=s.poll_seconds,
                lease_ttl_s=s.lease_ttl_seconds,
            )
            self._scheduler = scheduler
            self._tasks = [
                asyncio.create_task(intake.run_forever(), name="intake"),
                asyncio.create_task(scheduler.run_forever(), name="scheduler"),
            ]
        else:
            self._tasks = []
        self._tasks += [
            asyncio.create_task(_every(s.sweeper_seconds, sweep, "sweeper"), name="sweeper"),
            asyncio.create_task(_every(s.status_seconds, status, "status"), name="status"),
        ]
        # one beat immediately so /ready and /api/providers see a fresh row without waiting 10 s
        await self._upsert_status()
        log.info(
            "orchestrator %s started (provider=%s%s)",
            s.instance_id,
            s.provider,
            "" if gateway is not None else ", scheduling disabled: provider config invalid",
        )

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.worker.aclose()
        await self.engine.dispose()

    async def _probe_mock_app(self) -> bool:
        url = self.settings.mock_app_url.rstrip("/") + "/healthz"
        try:
            async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_S) as client:
                r = await client.get(url)
            return bool(r.is_success)
        except Exception:
            return False

    def _key_configured(self) -> bool:
        s = self.settings
        if self._gateway is None:
            return False
        if s.provider == "scripted":
            return True
        return bool(s.provider_secrets)

    async def _upsert_status(self) -> None:
        s = self.settings
        worker_ok = await self.worker.healthy()
        mock_app_ok = await self._probe_mock_app()
        problems: list[str] = []
        if self._provider_problem is not None:
            problems.append("provider_config_invalid")
        if not worker_ok:
            problems.append("worker_unreachable")
        if not mock_app_ok:
            problems.append("mock_app_unreachable")
        structured_mode = (
            s.openai_structured_mode
            if self._gateway is not None and self._gateway.provider_name == "openai_compatible"
            else None
        )
        async with self.engine.begin() as conn:
            await status_repo.upsert_orchestrator_status(
                conn,
                instance=s.instance_id,
                provider=s.provider,
                model=s.model or s.provider,
                structured_mode=structured_mode,
                key_configured=self._key_configured(),
                problems=problems,
                worker_ok=worker_ok,
                mock_app_ok=mock_app_ok,
                overwrite=True,
            )
            # drain redactions that happened outside any task context onto the system chain
            await redaction_sink.flush(conn)


async def _every(seconds: float, fn: Callable[[], Awaitable[object]], name: str) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("%s failed", name)
        await asyncio.sleep(seconds)


class _TracebackFilter(logging.Filter):
    """Mask exact secrets and secret shapes inside rendered exception tracebacks (TC-16.4)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info and not record.exc_text:
            with contextlib.suppress(Exception):
                record.exc_text = get_processor().redact(
                    "".join(traceback.format_exception(*record.exc_info))
                )
        return True


def _install_stdout_logging() -> None:
    """The container's log surface: one stdout handler whose records pass through the processor.

    Every orchestrator module logs through stdlib ``logging``; ``configure_logging`` only drives structlog,
    so the stdlib side needs the worker's ``install_log_masking`` equivalent (message values + tracebacks).
    """
    proc = get_processor()
    factory = logging.getLogRecordFactory()
    if not getattr(factory, "_bp_orch_redacted", False):

        def redacted_factory(*args: object, **kwargs: object) -> logging.LogRecord:
            record = factory(*args, **kwargs)  # type: ignore[misc]
            with contextlib.suppress(Exception):
                record.msg = proc.redact(record.getMessage())
                record.args = None
            return record

        redacted_factory._bp_orch_redacted = True  # type: ignore[attr-defined]
        logging.setLogRecordFactory(redacted_factory)
    root = logging.getLogger()
    if not any(
        isinstance(h, logging.StreamHandler) and getattr(h.stream, "name", "") == "<stdout>"
        for h in root.handlers
    ):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        handler.addFilter(_TracebackFilter())
        root.addHandler(handler)
    root.setLevel(logging.INFO)


async def _amain() -> None:
    _install_stdout_logging()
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
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_amain())


if __name__ == "__main__":
    main()

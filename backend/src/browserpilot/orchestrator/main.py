# ruff: noqa: E501
"""Orchestrator composition root (architecture 5.1): ``python -m browserpilot.orchestrator.main``.

Loops: intake, scheduler (+ ``run_task`` coroutines), approval expiry sweeper (5 s, per-approval transaction
with audit-broken fail-close), janitor (30 s: expired leases, terminal-task contexts, verification-overdue,
stale metrics), retention (daily 03:00 UTC boundary, at-startup-if-missed) and the ``orchestrator_status``
upsert (10 s, plan S7a: every beat is a full snapshot, including registry problems and the mock-app probe, so
``/ready`` and ``/api/providers`` work against a real orchestrator). Every loop polls — that is the
correctness path; NOTIFY carries the task id only and nothing here depends on delivery (TC-D.16). The
instance id is a fresh random value at every start.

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
from collections.abc import Awaitable, Callable

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.contracts.reasons import FailureReason
from browserpilot.db.engine import current_role, make_engine
from browserpilot.db.repos import status as status_repo
from browserpilot.observability.redaction import (
    configure_logging,
    get_processor,
    install_json_logging,
)
from browserpilot.orchestrator import approvals as approvals_flow
from browserpilot.orchestrator import recovery, redaction_sink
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
        self._runner: AgentRunner | None = None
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
            # one transaction per due approval; a persistently-failing approval_expire on a LIVE database
            # (broken audit trigger, NFR-8) returns its task for AUDIT_WRITE_FAILED fail-close (TC-F.3).
            broken = await approvals_flow.sweep_expiries(self.engine)
            for tid in broken:
                if self._runner is not None:
                    await self._runner.fail_close(  # noqa: SLF001
                        tid,
                        FailureReason.AUDIT_WRITE_FAILED,
                        "The approval-expiry audit record could not be written.",
                        review="approval expiry audit could not be written",
                    )
                else:
                    await recovery.fail_close_fallback(
                        self.engine,
                        s.audit_spool_dir,
                        tid,
                        FailureReason.AUDIT_WRITE_FAILED,
                        "The approval-expiry audit record could not be written.",
                        review="approval expiry audit could not be written",
                    )

        async def janitor() -> None:
            await recovery.janitor_tick(
                self.engine,
                self.worker,
                running=self._scheduler.running if self._scheduler else frozenset(),
                verify_overdue_s=s.verify_overdue_seconds,
            )

        async def retention() -> None:
            await recovery.retention_tick(self.engine, retention_days=s.snapshot_retention_days)

        async def status() -> None:
            await self._upsert_status()

        # NFR-9 (TC-12.1): a task whose lease is ALREADY expired fails immediately at startup, even when
        # scheduling is disabled. A failure here only costs the immediate beat; the janitor loop retries.
        try:
            await recovery.startup_recovery(self.engine)
        except Exception:
            log.exception("startup_recovery failed; the janitor loop will retry the work")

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
                spool_dir=s.audit_spool_dir,
            )
            self._runner = runner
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
            self._runner = None
            self._scheduler = None
            self._tasks = []
        # janitor and retention run even when scheduling is disabled: fail-safe recovery and the purge
        # trail are state-management duties, not agent duties (plan S7b, architecture 5.1).
        self._tasks += [
            asyncio.create_task(_every(s.sweeper_seconds, sweep, "sweeper"), name="sweeper"),
            asyncio.create_task(_every(s.status_seconds, status, "status"), name="status"),
            asyncio.create_task(_every(s.janitor_seconds, janitor, "janitor"), name="janitor"),
            asyncio.create_task(_every(60.0, retention, "retention"), name="retention"),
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
        # graceful shutdown still ends its tasks (TC-N.9): a SIGTERM must not leave them RUNNING for the
        # lease TTL to expire. Capture the ids first: run_task coroutines pop themselves on cancellation.
        ids = self._scheduler.running if self._scheduler else set()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        if self._runner is not None:
            for tid in ids:
                await self._runner.fail_close(  # noqa: SLF001
                    tid,
                    FailureReason.WORKER_INTERRUPTED,
                    "The orchestrator instance shut down.",
                    review="orchestrator stopped",
                )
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
    install_json_logging()  # every line one redacted JSON object with the bound ids (TC-N.16)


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

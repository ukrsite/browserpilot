# ruff: noqa: E501
"""Intake loop: param extraction for PENDING tasks without params (architecture 5.1, 5.3).

Scope screen (pure code) -> ``ContextBuilder`` -> ``LLMGateway`` -> ``ExtractedParams`` -> deterministic
normalisation -> fenced ``params`` write. The claim is a lease (never a row lock held across the model call)
renewed by a heartbeat task; every failure write carries the same fence as the params write.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from browserpilot.contracts.params import ExtractedParams
from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.provider import ProviderRefusal
from browserpilot.contracts.reasons import FailureReason
from browserpilot.db import audit, queue
from browserpilot.db.repos import model_calls as model_calls_repo
from browserpilot.domain.allowlist import split_origin
from browserpilot.domain.params_rules import ParamsRuleError, build_task_params, scope_screen
from browserpilot.orchestrator import redaction_sink
from browserpilot.orchestrator.llm.context_builder import ContextBuilder
from browserpilot.orchestrator.llm.gateway import GatewayCall, LLMGateway

log = logging.getLogger(__name__)

PARAMS_SCHEMA_VERSION = "1"


def allowed_hosts_of(profiles: Mapping[str, BrowserProfile]) -> set[str]:
    hosts: set[str] = set()
    for p in profiles.values():
        parsed = split_origin(p.origin)
        if parsed is not None:
            hosts.add(parsed[1])
    return hosts


class IntakeLoop:
    def __init__(
        self,
        engine: AsyncEngine,
        gateway: LLMGateway,
        builder: ContextBuilder,
        profiles: Mapping[str, BrowserProfile],
        *,
        instance: str,
        poll_s: float = 1.0,
        heartbeat_s: float = queue.HEARTBEAT_SECONDS,
        lease_ttl_s: int = queue.LEASE_TTL_SECONDS,
    ) -> None:
        self._engine = engine
        self._gateway = gateway
        self._builder = builder
        self._profiles = profiles
        self._instance = instance
        self._poll = poll_s
        self._heartbeat = heartbeat_s
        self._lease_ttl = lease_ttl_s

    async def run_forever(self) -> None:
        while True:
            try:
                worked = await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("intake tick failed")
                worked = False
            if not worked:
                await asyncio.sleep(self._poll)

    async def tick(self) -> bool:
        """Claim and process one task. True when a task was claimed (loop again without sleeping)."""
        await self._fail_exhausted()
        async with self._engine.begin() as conn:
            task_id = await queue.claim_intake(conn, self._instance, ttl_seconds=self._lease_ttl)
            if task_id is None:
                return False
            row = (
                (
                    await conn.execute(
                        sa.text(
                            "SELECT instruction, target_profile, intake_attempts FROM tasks WHERE id = :id"
                        ),
                        {"id": task_id},
                    )
                )
                .mappings()
                .one()
            )
        beat = asyncio.create_task(self._beat(task_id))
        try:
            with redaction_sink.collect():
                await self._process(
                    task_id, row["instruction"], row["target_profile"], row["intake_attempts"]
                )
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat
            # any redaction the outcome transactions did not already audit reaches the chain here
            with contextlib.suppress(Exception):
                async with self._engine.begin() as conn:
                    await redaction_sink.flush(conn, task_id=task_id)
        return True

    async def _beat(self, task_id: uuid.UUID) -> None:
        while True:
            await asyncio.sleep(self._heartbeat)
            async with self._engine.begin() as conn:
                await queue.heartbeat_intake_lease(
                    conn, task_id, self._instance, ttl_seconds=self._lease_ttl
                )

    async def _process(
        self, task_id: uuid.UUID, instruction: str, profile_id: str, attempt: int
    ) -> None:
        profile = self._profiles.get(profile_id)
        if profile is None:
            await self._fail(
                task_id, FailureReason.INFRASTRUCTURE_UNAVAILABLE, "unknown target profile"
            )
            return

        screen = scope_screen(instruction, allowed_hosts_of(self._profiles))
        if screen.blocked:
            await self._fail(
                task_id,
                FailureReason.UNSUPPORTED_REQUEST,
                "The instruction asks for something outside the supported scope.",
                extra={"screen_match": screen.matched},
            )
            return

        call = await self._gateway.extract_params(self._builder.build_param_extraction(instruction))

        if call.error is not None:
            code = (
                FailureReason.UNSUPPORTED_REQUEST
                if isinstance(call.error, ProviderRefusal)
                else FailureReason.MODEL_PROVIDER_ERROR
            )
            detail = (
                "The model declined to process this instruction."
                if code is FailureReason.UNSUPPORTED_REQUEST
                else "The model provider is unavailable."
            )
            await self._fail(task_id, code, detail, call=call, attempt=attempt, provider_error=True)
            return

        extracted = self._parse(call)
        if extracted is None:
            await self._malformed(task_id, attempt, call)
            return
        try:
            params = build_task_params(extracted, profile.default_currency)
        except ParamsRuleError as exc:
            await self._fail(task_id, exc.code, exc.detail, call=call)
            return

        async with self._engine.begin() as conn:
            await self._record_call(conn, task_id, call, outcome="extraction")
            ok = await queue.write_params_fenced(
                conn,
                task_id,
                self._instance,
                params.model_dump(mode="json", exclude_none=True),
                PARAMS_SCHEMA_VERSION,
            )
            if not ok:
                log.warning("intake fence lost for task %s; params not written", task_id)
                raise _FenceLost
            await audit.append(
                conn,
                task_id=task_id,
                actor="system",
                event_type="task.params_extracted",
                payload={"scope": params.scope.value, "schema_version": PARAMS_SCHEMA_VERSION},
            )
            await redaction_sink.flush(conn, task_id=task_id)

    @staticmethod
    def _parse(call: GatewayCall) -> ExtractedParams | None:
        if call.response is None or call.response.parsed is None:
            return None
        try:
            return ExtractedParams.model_validate(call.response.parsed)
        except ValidationError:
            return None

    async def _record_call(
        self, conn: Any, task_id: uuid.UUID, call: GatewayCall, *, outcome: str
    ) -> None:
        await model_calls_repo.insert_call(
            conn,
            task_id=task_id,
            step_id=None,
            outcome=outcome,
            purpose="param_extraction",
            provider=call.provider,
            model=call.model,
            prompt_template_version=call.prompt_template_version,
            temperature=call.temperature,
            attempts=call.attempts,
            request_sha256=call.request_sha256,
            latency_ms=call.latency_ms,
            usage=call.usage,
            error_class=call.error_class,
            response_sha256=call.response_sha256,
            request_redacted=call.request_redacted,
            response_redacted=call.response_redacted,
        )
        await audit.append(
            conn,
            task_id=task_id,
            actor="agent",
            event_type="model.called",
            payload={
                "purpose": "param_extraction",
                "provider": call.provider,
                "model": call.model,
                "attempts": call.attempts,
                "outcome": outcome,
                "request_sha256": call.request_sha256,
            },
        )

    async def _malformed(self, task_id: uuid.UUID, attempt: int, call: GatewayCall) -> None:
        if attempt >= queue.INTAKE_MAX_ATTEMPTS:
            await self._fail(
                task_id,
                FailureReason.INSUFFICIENT_TASK_DETAILS,
                "Parameters could not be extracted.",
                call=call,
                attempt=attempt,
            )
            return
        async with self._engine.begin() as conn:
            await self._record_call(conn, task_id, call, outcome="extraction")
            await queue.release_intake_malformed(conn, task_id, self._instance, attempt)
            await redaction_sink.flush(conn, task_id=task_id)

    async def _fail(
        self,
        task_id: uuid.UUID,
        code: FailureReason,
        detail: str,
        *,
        call: GatewayCall | None = None,
        attempt: int | None = None,
        provider_error: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """PENDING -> FAILED, fenced with the intake lease, with its audit events in the same transaction."""
        async with self._engine.begin() as conn:
            if call is not None:
                await self._record_call(
                    conn,
                    task_id,
                    call,
                    outcome="provider_error" if provider_error else "extraction",
                )
            if provider_error and attempt is not None:
                await queue.record_intake_provider_error(conn, task_id, self._instance, attempt)
            r = await conn.execute(
                sa.text(
                    "UPDATE tasks SET status = 'FAILED', failure_reason = CAST(:code AS failure_reason), "
                    "failure_detail = :detail, intake_lease_owner = NULL, intake_lease_expires_at = NULL "
                    "WHERE id = :id AND status = 'PENDING' AND params IS NULL "
                    "AND intake_lease_owner = :me AND intake_lease_expires_at > now() RETURNING id"
                ),
                {"id": task_id, "code": code.value, "detail": detail, "me": self._instance},
            )
            if r.first() is None:
                raise _FenceLost
            await audit.append(
                conn,
                task_id=task_id,
                actor="system",
                event_type="task.state_changed",
                payload={
                    "from": "PENDING",
                    "to": "FAILED",
                    "reason_code": code.value,
                    "trigger": "intake",
                    **(extra or {}),
                },
            )
            await redaction_sink.flush(conn, task_id=task_id)

    async def _fail_exhausted(self) -> None:
        """3 attempts used and the lease is gone: fail the task (INFRASTRUCTURE_UNAVAILABLE if no error recorded)."""
        async with self._engine.begin() as conn:
            rows = (
                await conn.execute(
                    sa.text(
                        "SELECT id, intake_last_error FROM tasks WHERE status = 'PENDING' AND params IS NULL "
                        "AND intake_attempts >= :n AND (intake_lease_expires_at IS NULL "
                        "OR intake_lease_expires_at < now()) ORDER BY created_at, id"
                    ),
                    {"n": queue.INTAKE_MAX_ATTEMPTS},
                )
            ).all()
            for task_id, last_error in rows:
                code = {
                    "malformed": FailureReason.INSUFFICIENT_TASK_DETAILS,
                    "provider": FailureReason.MODEL_PROVIDER_ERROR,
                }.get(last_error or "", FailureReason.INFRASTRUCTURE_UNAVAILABLE)
                await conn.execute(
                    sa.text(
                        "UPDATE tasks SET status = 'FAILED', failure_reason = CAST(:code AS failure_reason), "
                        "failure_detail = 'Parameter extraction did not complete.' "
                        "WHERE id = :id AND status = 'PENDING' AND params IS NULL"
                    ),
                    {"id": task_id, "code": code.value},
                )
                await audit.append(
                    conn,
                    task_id=task_id,
                    actor="system",
                    event_type="task.state_changed",
                    payload={
                        "from": "PENDING",
                        "to": "FAILED",
                        "reason_code": code.value,
                        "trigger": "intake_exhausted",
                    },
                )


class _FenceLost(Exception):
    """The intake lease was lost: the whole transaction is rolled back, a later claim re-runs it."""

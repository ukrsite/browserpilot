# ruff: noqa: E501
"""Scheduler, run lease and the ``run_task`` agent loop (architecture 5.1, 5.2, 16.1, 16.2).

``run_task`` is one coroutine per leased task. It owns the run lease (heartbeat task), the worker context and
the loop: limits -> find_customer pre-step -> ContextBuilder -> LLMGateway -> validate -> policy -> (describe_submit
-> approval -> wait) -> fenced dispatch -> execute -> result transaction. Nothing is resumed after a restart:
a lease that expires is failed ``WORKER_INTERRUPTED`` by the janitor.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from browserpilot.contracts.actions import (
    ACTION_SCHEMA_VERSION,
    ACTION_TYPES,
    ActionModel,
    Click,
    Fill,
    Finish,
    Navigate,
    RequestApproval,
    Select,
)
from browserpilot.contracts.params import TaskParams
from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.reasons import FailureReason
from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.contracts.worker_rpc import ExecuteRequest, ExecutionResult
from browserpilot.db import audit, queue
from browserpilot.db.models import Task
from browserpilot.db.repos import approvals as approvals_repo
from browserpilot.db.repos import model_calls as model_calls_repo
from browserpilot.db.repos import snapshots as snapshots_repo
from browserpilot.db.repos import steps as steps_repo
from browserpilot.db.repos import task_records as task_records_repo
from browserpilot.db.repos import tasks as tasks_repo
from browserpilot.domain.allowlist import Allowlist
from browserpilot.domain.policy import (
    FindCustomerResult,
    PlanState,
    PolicyVerdict,
    TaskRecordRef,
    classify,
)
from browserpilot.domain.validation import (
    ValidationContext,
    ValidationResult,
    policy_rejection,
    redact_action_for_storage,
    validate_action,
)
from browserpilot.orchestrator import approvals as approvals_flow
from browserpilot.orchestrator import redaction_sink
from browserpilot.orchestrator.find_customer import run_find_customer
from browserpilot.orchestrator.llm.context_builder import ContextBuilder
from browserpilot.orchestrator.llm.gateway import GatewayCall, LLMGateway
from browserpilot.orchestrator.llm.redactor import REDACTED, Redactor
from browserpilot.orchestrator.worker_client import (
    WorkerClient,
    WorkerContextLost,
    WorkerError,
    WorkerTransportError,
)

log = logging.getLogger(__name__)


def _sink_snapshot(snap: SanitizedSnapshot) -> SanitizedSnapshot:
    """Queue the worker's snapshot mask count for the ``redaction.applied`` audit (plan S7a)."""
    if snap.redactions.count:
        redaction_sink.on_redaction("worker_mask", int(snap.redactions.count))
    return snap


@dataclass
class RunState:
    """In-memory state of one ``run_task`` coroutine (never resumed: a restart fails the task)."""

    task_id: uuid.UUID
    profile: BrowserProfile
    params: TaskParams
    limits: dict[str, int]
    allowlist: Allowlist
    snapshot: SanitizedSnapshot | None = None
    recent: list[dict[str, Any]] = field(default_factory=list)
    last_errors: list[dict[str, Any]] = field(default_factory=list)
    previous_invalid: bool = False
    approvals_requested: int = 0
    credentials_used: bool = False
    authenticated: bool = False
    find_result: FindCustomerResult | None = None
    records: list[TaskRecordRef] = field(default_factory=list)
    last_error_class: str | None = None
    remaining_ms: int | None = None

    def plan_state_for_model(self) -> dict[str, Any]:
        return {
            "find_customer": None
            if self.find_result is None
            else {"count": self.find_result.count, "customer_id": self.find_result.customer_id},
            "created_records": [r.model_dump() for r in self.records],
            "page_path": self.snapshot.page.path if self.snapshot else None,
        }


@dataclass
class Proposal:
    step_id: uuid.UUID
    seq: int
    action: ActionModel
    verdict: PolicyVerdict


class AgentRunner:
    def __init__(
        self,
        engine: AsyncEngine,
        worker: WorkerClient,
        gateway: LLMGateway,
        builder: ContextBuilder,
        redactor: Redactor,
        profiles: Mapping[str, BrowserProfile],
        *,
        instance: str,
        poll_s: float = 1.0,
        heartbeat_s: float = queue.HEARTBEAT_SECONDS,
        keepalive_s: float = 60.0,
        lease_ttl_s: int = queue.LEASE_TTL_SECONDS,
    ) -> None:
        self._engine = engine
        self._worker = worker
        self._gateway = gateway
        self._builder = builder
        self._redactor = redactor
        self._profiles = profiles
        self._instance = instance
        self._poll = poll_s
        self._heartbeat = heartbeat_s
        self._keepalive = keepalive_s
        self._lease_ttl = lease_ttl_s

    # ------------------------------------------------------------------ entry point

    async def run_task(self, task_id: uuid.UUID) -> None:
        beat = asyncio.create_task(self._beat(task_id))
        with redaction_sink.collect():
            try:
                run = await self._load(task_id)
                if run is None:
                    return
                ctx = await self._worker.create_context(task_id, run.profile.id)
                redaction_sink.absorb_worker(ctx.redactions)
                await self._initial_snapshot(run)
                await self._loop(run)
            except asyncio.CancelledError:
                raise
            except WorkerError as exc:
                log.warning("worker failure for task %s: %s", task_id, exc)
                await self.fail_current(
                    task_id,
                    FailureReason.WORKER_INTERRUPTED,
                    "The browser worker became unavailable.",
                    review="worker became unavailable",
                )
            except Exception:
                log.exception("run_task crashed for task %s", task_id)
                await self.fail_current(
                    task_id,
                    FailureReason.INFRASTRUCTURE_UNAVAILABLE,
                    "The orchestrator hit an internal error.",
                )
            finally:
                beat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await beat
                try:
                    await self._worker.delete_context(task_id)
                except WorkerError as exc:
                    log.warning("context delete failed for task %s: %s", task_id, exc)
                # any redaction the per-step transactions did not already audit reaches the chain here
                with contextlib.suppress(Exception):
                    async with self._engine.begin() as conn:
                        await redaction_sink.flush(conn, task_id=task_id)

    async def _beat(self, task_id: uuid.UUID) -> None:
        while True:
            await asyncio.sleep(self._heartbeat)
            try:
                async with self._engine.begin() as conn:
                    if not await queue.heartbeat_run_lease(
                        conn, task_id, self._instance, ttl_seconds=self._lease_ttl
                    ):
                        log.warning("run lease lost for task %s", task_id)
            except Exception:
                log.exception("run lease heartbeat failed for task %s", task_id)

    async def _load(self, task_id: uuid.UUID) -> RunState | None:
        async with self._engine.connect() as conn:
            row = (
                (
                    await conn.execute(
                        sa.text(
                            "SELECT target_profile, params, limits, status FROM tasks WHERE id = :id"
                        ),
                        {"id": task_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None or row["status"] != "RUNNING" or row["params"] is None:
            return None
        profile = self._profiles.get(row["target_profile"])
        if profile is None:
            await self.fail_current(
                task_id, FailureReason.INFRASTRUCTURE_UNAVAILABLE, "unknown target profile"
            )
            return None
        return RunState(
            task_id=task_id,
            profile=profile,
            params=TaskParams.model_validate(row["params"]),
            limits=dict(row["limits"]),
            allowlist=Allowlist.build(profile.origin, profile.allowed_path_prefixes),
        )

    async def _initial_snapshot(self, run: RunState) -> None:
        """A fresh context must start on the login page; if the worker hands back a blank page, navigate there."""
        snap = _sink_snapshot(await self._worker.snapshot(run.task_id))
        if not run.allowlist.path_allowed(snap.page.path):
            step_id = uuid.uuid4()  # a system navigation, not a model step: no task_steps row
            async with self._engine.begin() as conn:
                await audit.append(
                    conn,
                    task_id=run.task_id,
                    actor="system",
                    event_type="action.dispatched",
                    payload={"system": "open_login_page", "path": run.profile.login_path},
                )
            result = await self._worker.execute(
                run.task_id,
                ExecuteRequest(
                    step_id=str(step_id),
                    action=Navigate(type="navigate", url=run.profile.login_url),
                ),
            )
            redaction_sink.absorb_worker(result.redactions)
            snap = _sink_snapshot(result.snapshot or await self._worker.snapshot(run.task_id))
        run.snapshot = snap
        await self._persist_snapshot(run.task_id, snap)

    # ------------------------------------------------------------------ the loop

    async def _loop(self, run: RunState) -> None:
        task_id = run.task_id
        while True:
            row = await self._reload(task_id)
            if row is None or row["status"] != "RUNNING":
                return  # terminal (cancel, failure by another actor) or not ours any more
            if await self._limits_hit(run, row):
                return
            if run.snapshot is None:
                run.snapshot = _sink_snapshot(await self._worker.snapshot(task_id))
                await self._persist_snapshot(task_id, run.snapshot)

            if run.authenticated and run.find_result is None:
                outcome = await run_find_customer(self._worker, self._engine, task_id, run.params)
                if outcome.count is None:  # a failed lookup is not a step
                    run.last_error_class = outcome.error
                    async with self._engine.begin() as conn:
                        await tasks_repo.orch_update(
                            conn, task_id, consecutive_failures=Task.consecutive_failures + 1
                        )
                    await asyncio.sleep(self._poll)
                    continue
                run.find_result = FindCustomerResult(
                    count=outcome.count, customer_id=outcome.customer_id
                )
                if outcome.ambiguous:
                    return

            proposal = await self._propose(run)
            if proposal is None:
                if await self._stopped_after_proposal(task_id):
                    return
                continue  # invalid step recorded; the next iteration feeds the errors back

            if isinstance(proposal.action, Finish):
                await self._finish(run, proposal)
                return
            if isinstance(proposal.action, RequestApproval):
                if not await self._agent_approval(run, proposal):
                    return
                continue
            if not await self._act(run, proposal):
                return

    async def _reload(self, task_id: uuid.UUID) -> Mapping[str, Any] | None:
        async with self._engine.connect() as conn:
            return (
                (
                    await conn.execute(
                        sa.text(
                            "SELECT status, step_count, consecutive_failures, approval_wait_seconds, "
                            "extract(epoch FROM now() - started_at) AS elapsed FROM tasks WHERE id = :id"
                        ),
                        {"id": task_id},
                    )
                )
                .mappings()
                .first()
            )

    async def _limits_hit(self, run: RunState, row: Mapping[str, Any]) -> bool:
        lim = run.limits
        elapsed = float(row["elapsed"] or 0) - int(row["approval_wait_seconds"])
        run.remaining_ms = max(0, int((lim["max_wall_clock_seconds"] - elapsed) * 1000))
        code: FailureReason | None = None
        if elapsed > lim["max_wall_clock_seconds"]:
            code = FailureReason.TIME_LIMIT_EXCEEDED
        elif row["step_count"] >= lim["max_steps"]:
            code = FailureReason.STEP_LIMIT_EXCEEDED
        elif row["consecutive_failures"] >= lim["max_consecutive_failures"]:
            code = (
                FailureReason.MOCK_APP_ERROR
                if (run.last_error_class or "").startswith("app_")
                else FailureReason.CONSECUTIVE_FAILURES_EXCEEDED
            )
        if code is None:
            return False
        await self._fail_running(run.task_id, code, f"Task limit reached ({code.value}).")
        return True

    async def _stopped_after_proposal(self, task_id: uuid.UUID) -> bool:
        async with self._engine.connect() as conn:
            status = await tasks_repo.orch_get_status(conn, task_id)
        return status != "RUNNING"

    # ------------------------------------------------------------------ proposal (model call, validate, policy)

    async def _propose(self, run: RunState) -> Proposal | None:
        """One model call. Returns the valid proposal, or ``None`` when the iteration ended without one
        (invalid step recorded, or the task was failed: provider error / plan exhausted)."""
        task_id = run.task_id
        ctx = self._builder.build_next_action(
            params=run.params,
            plan_state=run.plan_state_for_model(),
            recent_steps=run.recent,
            snapshot=run.snapshot,
            profile=run.profile,
            validation_errors=run.last_errors,
        )
        call = await self._gateway.propose_action(ctx)

        if call.error is not None:
            async with self._engine.begin() as conn:
                await self._model_call(conn, task_id, None, "provider_error", call)
                await redaction_sink.flush(conn, task_id=task_id)
            await self._fail_running(
                task_id, FailureReason.MODEL_PROVIDER_ERROR, "The model provider is unavailable."
            )
            return None
        assert call.response is not None  # noqa: S101
        parsed = call.response.parsed
        if parsed is None and call.response.stop_reason == "end_turn":
            async with self._engine.begin() as conn:
                await self._model_call(conn, task_id, None, "plan_exhausted", call)
                await redaction_sink.flush(conn, task_id=task_id)
            await self._fail_running(
                task_id,
                FailureReason.PLAN_EXHAUSTED,
                "The model ended its turn without proposing an action.",
            )
            return None

        vctx = ValidationContext(
            allowlist=run.allowlist,
            snapshot=run.snapshot,
            credential_ref_names=frozenset(run.profile.credential_ref_names),
            approvals_requested=run.approvals_requested,
            remaining_wall_clock_ms=run.remaining_ms,
            previous_step_invalid=run.previous_invalid,
        )
        result: ValidationResult
        if parsed is None:
            result = ValidationResult(
                result="invalid",
                errors=[
                    {
                        "path": "action",
                        "code": "unparseable",
                        "message": "no structured action in the model response",
                    }
                ],  # type: ignore[list-item]
            )
        else:
            result = validate_action(parsed, vctx)

        action = result.action
        verdict = PolicyVerdict("non_sensitive")
        if result.result == "valid" and action is not None:
            plan = PlanState(find_customer=run.find_result)
            verdict = classify(action, run.snapshot, run.profile, run.params, plan, run.records)
            if verdict.klass == "reject":
                result = policy_rejection(verdict.reason or "rejected by policy")

        valid = result.result == "valid" and action is not None
        raw_action = parsed.get("action") if isinstance(parsed, dict) else None
        action_type = (
            action.type
            if action is not None
            else (
                raw_action.get("type")
                if isinstance(raw_action, dict) and raw_action.get("type") in ACTION_TYPES
                else "unparseable"
            )
        )
        if action is not None:
            # the shape pass runs on the stored copy too: model-proposed text (a reflected sk-… canary)
            # must never be persisted raw in the step row or its audit event (TC-9.10, NFR-8).
            clean, _n = self._redactor.redact_json(redact_action_for_storage(action, run.snapshot))
            stored = clean if isinstance(clean, dict) else {"redacted_text": "unserialisable proposal"}
        else:
            stored = self._redact_raw(raw_action, call)
        errors = [e.model_dump() for e in result.errors]
        rationale = stored.get("rationale") if isinstance(stored, dict) else None

        async with self._engine.begin() as conn:
            seq = await steps_repo.next_seq(conn, task_id)
            step_id, _state = await steps_repo.insert_step(
                conn,
                task_id=task_id,
                seq=seq,
                action_type=str(action_type),
                action_schema_version=ACTION_SCHEMA_VERSION,
                proposed_action=stored,
                validation_result="valid" if valid else "invalid",
                validation_errors=errors or None,
                policy_class=verdict.klass
                if valid and verdict.klass in ("sensitive", "non_sensitive")
                else None,
                rationale=rationale,
                resolved_target=self._resolved_target(action, run.snapshot),
            )
            step_call = self._call_for_storage(call, stored) if isinstance(stored, dict) else call
            await self._model_call(conn, task_id, step_id, "step", step_call)
            await audit.append(
                conn,
                task_id=task_id,
                step_id=step_id,
                actor="agent",
                event_type="action.proposed",
                payload={"seq": seq, "action_type": str(action_type), "action": stored},
            )
            await audit.append(
                conn,
                task_id=task_id,
                step_id=step_id,
                actor="system",
                event_type="action.validated",
                payload={
                    "result": "valid" if valid else "invalid",
                    "errors": errors,
                    "policy_class": verdict.klass if valid else None,
                },
            )
            values: dict[str, Any] = {"step_count": Task.step_count + 1}
            if not valid:
                values["consecutive_failures"] = Task.consecutive_failures + 1
            await tasks_repo.orch_update(conn, task_id, **values)
            await redaction_sink.flush(conn, task_id=task_id, step_id=step_id)

        run.previous_invalid = not valid
        run.last_errors = [] if valid else errors
        if not valid:
            run.recent.append(
                {"seq": seq, "action": stored, "validation": "invalid", "errors": errors}
            )
            return None
        assert action is not None  # noqa: S101
        return Proposal(step_id=step_id, seq=seq, action=action, verdict=verdict)

    @staticmethod
    def _call_for_storage(call: GatewayCall, stored: dict[str, Any]) -> GatewayCall:
        """The step's ``model_calls.response_redacted`` carries the same action copy the step row got:
        a credential field's literal text is masked by NODE (TC-8.11), invisible to the shape pass."""
        body = call.response_redacted
        parsed = body.get("parsed") if isinstance(body, dict) else None
        if isinstance(parsed, dict) and isinstance(parsed.get("action"), dict):
            return replace(call, response_redacted={**body, "parsed": {**parsed, "action": stored}})
        return call

    def _redact_raw(self, raw_action: Any, call: GatewayCall) -> dict[str, Any]:
        if not isinstance(raw_action, dict):
            raw_text = call.response.raw_text if call.response else None
            clean, _ = self._redactor.redact(raw_text or "")
            return {"unparseable": True, "raw_text": clean[:500] or None}
        data = dict(raw_action)
        if data.get("type") == "fill" and "text" in data:
            data["text"] = REDACTED  # a literal proposed for a field is never stored raw
        clean_data, _ = self._redactor.redact_json(data)
        return clean_data if isinstance(clean_data, dict) else {"unparseable": True}

    @staticmethod
    def _resolved_target(
        action: ActionModel | None, snapshot: SanitizedSnapshot | None
    ) -> dict[str, Any] | None:
        if isinstance(action, Click | Fill | Select) and snapshot is not None:
            node = snapshot.ref_table().get(action.target)
            if node is not None:
                return {
                    "ref": action.target,
                    "kind": node.kind,
                    "name": getattr(node, "name", None),
                }
        return None

    async def _model_call(
        self,
        conn: AsyncConnection,
        task_id: uuid.UUID,
        step_id: uuid.UUID | None,
        outcome: str,
        call: GatewayCall,
    ) -> None:
        await model_calls_repo.insert_call(
            conn,
            task_id=task_id,
            step_id=step_id,
            outcome=outcome,
            purpose="next_action",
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
            step_id=step_id,
            actor="agent",
            event_type="model.called",
            payload={
                "purpose": "next_action",
                "provider": call.provider,
                "model": call.model,
                "attempts": call.attempts,
                "outcome": outcome,
                "request_sha256": call.request_sha256,
            },
        )

    # ------------------------------------------------------------------ finish / agent approval

    async def _finish(self, run: RunState, p: Proposal) -> None:
        action = p.action
        assert isinstance(action, Finish)  # noqa: S101
        completed = action.outcome == "completed"
        async with self._engine.begin() as conn:
            if not await queue.fence_dispatch(
                conn, run.task_id, self._instance, ttl_seconds=self._lease_ttl
            ):
                return
            await steps_repo.set_state(conn, p.step_id, "succeeded", expect=("proposed",))
            if completed:
                # RUNNING -> VERIFYING with finish_outcome='completed' in the SAME UPDATE
                ok = await tasks_repo.orch_finish_completed(
                    conn, run.task_id, action.summary[:1000]
                )
                to, reason = "VERIFYING", None
            else:
                ok = await tasks_repo.orch_update(
                    conn,
                    run.task_id,
                    expect_status="RUNNING",
                    status="FAILED",
                    failure_reason=FailureReason.AGENT_CANNOT_COMPLETE.value,
                    failure_detail=action.summary[:1000],
                    finish_outcome="cannot_complete",
                )
                to, reason = "FAILED", FailureReason.AGENT_CANNOT_COMPLETE.value
            if not ok:
                return
            await audit.append(
                conn,
                task_id=run.task_id,
                actor="system",
                event_type="task.state_changed",
                payload={"from": "RUNNING", "to": to, "reason_code": reason, "trigger": "finish"},
            )

    async def _agent_approval(self, run: RunState, p: Proposal) -> bool:
        """``request_approval``: an operator confirmation. True: continue the loop; False: exit it."""
        assert isinstance(p.action, RequestApproval)  # noqa: S101
        run.approvals_requested += 1
        payload = approvals_flow.build_agent_payload(
            task_id=run.task_id, step_id=p.step_id, action=p.action, profile=run.profile
        )
        created = await approvals_flow.request_approval(
            self._engine,
            task_id=run.task_id,
            step_id=p.step_id,
            payload=payload,
            timeout_seconds=run.limits["approval_timeout_seconds"],
        )
        if created is None:
            return False
        approval_id, _digest = created
        if not await self._wait(run, approval_id):
            return False
        async with self._engine.begin() as conn:
            await steps_repo.set_state(conn, p.step_id, "succeeded", expect=("approved",))
            await tasks_repo.orch_update(conn, run.task_id, consecutive_failures=0)
        run.recent.append(
            {
                "seq": p.seq,
                "action": "request_approval",
                "validation": "valid",
                "approval": "granted",
            }
        )
        return True

    async def _wait(self, run: RunState, approval_id: uuid.UUID) -> bool:
        try:
            res = await approvals_flow.wait_for_decision(
                self._engine,
                self._worker,
                run.task_id,
                approval_id,
                poll_s=self._poll,
                keepalive_s=self._keepalive,
            )
        except WorkerError:
            await self._fail_running(
                run.task_id,
                FailureReason.WORKER_INTERRUPTED,
                "The browser context was lost while awaiting approval.",
                from_status="AWAITING_APPROVAL",
                review="context lost while awaiting approval",
            )
            return False
        return res is approvals_flow.WaitResult.APPROVED

    # ------------------------------------------------------------------ act (non-sensitive and sensitive)

    async def _act(self, run: RunState, p: Proposal) -> bool:
        """Dispatch one worker action. False: leave the loop (task failed / terminal / fence lost)."""
        task_id = run.task_id
        action = p.action
        sensitive = p.verdict.klass == "sensitive"
        approval_id: uuid.UUID | None = None
        digest: str | None = None

        if sensitive:
            assert isinstance(action, Click)  # noqa: S101
            try:
                desc = await self._worker.describe_submit(task_id, action.target)
                redaction_sink.absorb_worker(desc.redactions)
            except WorkerContextLost:
                raise
            except WorkerError as exc:
                await self._record_failed_step(run, p, f"describe_submit failed: {exc}")
                return True
            payload = approvals_flow.build_sensitive_payload(
                task_id=task_id,
                step_id=p.step_id,
                action=action,
                desc=desc,
                record_kind=p.verdict.record_kind,
                page_path=run.snapshot.page.path if run.snapshot else None,
                profile=run.profile,
            )
            created = await approvals_flow.request_approval(
                self._engine,
                task_id=task_id,
                step_id=p.step_id,
                payload=payload,
                timeout_seconds=run.limits["approval_timeout_seconds"],
            )
            if created is None:
                return False
            approval_id, digest = created
            if not await self._wait(run, approval_id):
                return False

        try:
            dispatched_at = await approvals_flow.dispatch_fenced(
                self._engine,
                task_id=task_id,
                instance=self._instance,
                step_id=p.step_id,
                seq=p.seq,
                action_type=action.type,
                approval_id=approval_id,
                approval_hash=digest,
                lease_ttl_s=self._lease_ttl,
            )
        except Exception:
            log.exception("pre-execution audit failed for task %s", task_id)
            await self._fail_running(
                task_id,
                FailureReason.AUDIT_WRITE_FAILED,
                "The pre-execution audit record could not be written.",
            )
            return False
        if dispatched_at is None:
            return False  # cancelled, failed or lease lost: nothing executes

        try:
            result = await self._worker.execute(
                task_id,
                ExecuteRequest(step_id=str(p.step_id), action=action, expected_form_hash=digest),  # type: ignore[arg-type]
            )
            redaction_sink.absorb_worker(result.redactions)
            if result.snapshot is not None:
                # the sanitizer's in-snapshot masks (dict-shaped count) would otherwise never be audited:
                # a page that echoes a secret arrives here, not on a bare /snapshot read (TC-16.3).
                _sink_snapshot(result.snapshot)
        except WorkerTransportError as exc:
            if sensitive:  # unknown outcome: never retried
                await self._unknown_outcome(run, p, "timeout" if exc.timeout else "transport error")
                return False
            await self._record_failed_step(
                run, p, f"worker unreachable ({exc})", state="outcome_unknown"
            )
            run.snapshot = None
            return True
        except WorkerContextLost:
            await self._fail_running(
                task_id,
                FailureReason.WORKER_INTERRUPTED,
                "The browser context was lost.",
                review="context lost during execution",
            )
            return False

        return await self._record_result(run, p, result, dispatched_at, sensitive)

    async def _unknown_outcome(self, run: RunState, p: Proposal, why: str) -> None:
        async with self._engine.begin() as conn:
            await steps_repo.set_state(conn, p.step_id, "outcome_unknown", expect=("dispatched",))
        await self._fail_running(
            run.task_id,
            FailureReason.WORKER_INTERRUPTED,
            "The outcome of a sensitive action is unknown (the worker did not answer in time).",
            review=f"sensitive execute outcome unknown ({why})",
        )

    async def _record_failed_step(
        self, run: RunState, p: Proposal, error: str, *, state: str = "failed"
    ) -> None:
        clean, _ = self._redactor.redact(error)
        async with self._engine.begin() as conn:
            await steps_repo.set_state(
                conn,
                p.step_id,
                state,
                execution_result={"status": "failed", "error_message": clean[:300]},
            )
            await tasks_repo.orch_update(
                conn, run.task_id, consecutive_failures=Task.consecutive_failures + 1
            )
            await redaction_sink.flush(conn, task_id=run.task_id, step_id=p.step_id)
        run.recent.append(
            {
                "seq": p.seq,
                "action": p.action.type,
                "validation": "valid",
                "execution": "failed",
                "error": clean[:120],
            }
        )

    async def _persist_snapshot(self, task_id: uuid.UUID, snap: SanitizedSnapshot) -> None:
        """Store one bare (non-step) snapshot; the (task_id, snapshot_seq) upsert dedups re-reads."""
        async with self._engine.begin() as conn:
            await snapshots_repo.store(conn, task_id, snap)

    async def _record_result(
        self,
        run: RunState,
        p: Proposal,
        result: ExecutionResult,
        dispatched_at: datetime,
        sensitive: bool,
    ) -> bool:
        task_id = run.task_id
        ok = result.status == "succeeded"
        snap_sha = (
            hashlib.sha256(result.snapshot.model_dump_json().encode()).hexdigest()
            if result.snapshot
            else None
        )
        stored = result.model_dump(mode="json", exclude={"snapshot"}, exclude_none=True)
        try:
            async with self._engine.begin() as conn:
                snap_id = await snapshots_repo.store(conn, task_id, result.snapshot) if result.snapshot else None
                await steps_repo.set_result(
                    conn,
                    p.step_id,
                    state="succeeded" if ok else "failed",
                    execution_result=stored,
                    snapshot_id=snap_id,
                    snapshot_sha256=snap_sha,
                )
                effect = result.record_effect if ok else None
                if effect is not None:
                    await task_records_repo.insert_record(
                        conn,
                        task_id=task_id,
                        step_id=p.step_id,
                        kind=effect.kind,
                        record_id=effect.id,
                        dispatched_at=dispatched_at,
                    )
                    await tasks_repo.orch_append_created_record(
                        conn,
                        task_id,
                        {"kind": effect.kind, "id": effect.id, "step_id": str(p.step_id)},
                    )
                await tasks_repo.orch_update(
                    conn,
                    task_id,
                    consecutive_failures=0 if ok else Task.consecutive_failures + 1,
                )
                await audit.append(
                    conn,
                    task_id=task_id,
                    step_id=p.step_id,
                    actor="worker",
                    event_type="action.executed",
                    payload={
                        "status": result.status,
                        "error_class": result.error_class,
                        "observed_url_path": result.observed_url_path,
                        "record_effect": effect.model_dump() if effect else None,
                        "redactions": sum(r.count for r in result.redactions),
                    },
                )
                await redaction_sink.flush(conn, task_id=task_id, step_id=p.step_id)
        except Exception:
            log.exception("result transaction failed for task %s", task_id)
            await self._fail_running(
                task_id,
                FailureReason.AUDIT_WRITE_FAILED,
                "The result of an executed action could not be recorded.",
                review="action executed but its result could not be recorded",
            )
            return False

        if ok and result.record_effect is not None:
            run.records.append(
                TaskRecordRef(kind=result.record_effect.kind, id=result.record_effect.id)
            )
        if result.snapshot is not None:
            run.snapshot = result.snapshot
        if ok and isinstance(p.action, Fill) and p.action.value_ref is not None:
            run.credentials_used = True
        if (
            ok
            and run.credentials_used
            and run.snapshot is not None
            and not run.authenticated
            and run.snapshot.page.path != run.profile.login_path
            and run.allowlist.path_allowed(run.snapshot.page.path)
        ):
            run.authenticated = True
        run.last_error_class = result.error_class
        run.recent.append(
            {
                "seq": p.seq,
                "action": redact_action_for_storage(p.action, run.snapshot),
                "validation": "valid",
                "execution": result.status,
                "error": (result.error_message or result.error_class or "")[:120] or None,
                "approval": "granted" if sensitive else None,
            }
        )

        # terminal outcomes the worker can report
        if result.intervention is not None:
            code = (
                FailureReason.LOGIN_FAILED
                if result.intervention.kind == "login_failed"
                else FailureReason.HUMAN_INTERVENTION_REQUIRED
            )
            await self._fail_running(
                task_id, code, f"Human intervention required ({result.intervention.kind})."
            )
            return False
        if result.payload_mismatch is not None or result.error_class == "payload_mismatch":
            async with self._engine.begin() as conn:
                await audit.append(
                    conn,
                    task_id=task_id,
                    step_id=p.step_id,
                    actor="system",
                    event_type="approval.payload_mismatch",
                    payload={
                        "observed_hash": result.payload_mismatch.observed_hash
                        if result.payload_mismatch
                        else None
                    },
                )
                await audit.append(
                    conn,
                    task_id=task_id,
                    step_id=p.step_id,
                    actor="system",
                    event_type="safety.violation",
                    payload={"kind": "approval_payload_mismatch"},
                )
            await self._fail_running(
                task_id,
                FailureReason.APPROVAL_PAYLOAD_MISMATCH,
                "The form changed after it was approved; nothing was submitted.",
            )
            return False
        if result.error_class == "app_unrecoverable":
            await self._fail_running(
                task_id, FailureReason.MOCK_APP_ERROR, "The application rejected the submission."
            )
            return False
        return True

    # ------------------------------------------------------------------ failing a task

    async def _fail_running(
        self,
        task_id: uuid.UUID,
        code: FailureReason,
        detail: str,
        *,
        from_status: str = "RUNNING",
        review: str | None = None,
    ) -> bool:
        async with self._engine.begin() as conn:
            if not await tasks_repo.orch_fail(
                conn, task_id, code.value, detail, from_status=from_status, needs_review=review
            ):
                return False
            if from_status == "AWAITING_APPROVAL":
                await approvals_repo.cancel_pending(conn, task_id, "task_failed")
            await audit.append(
                conn,
                task_id=task_id,
                actor="system",
                event_type="task.state_changed",
                payload={
                    "from": from_status,
                    "to": "FAILED",
                    "reason_code": code.value,
                    "trigger": "orchestrator",
                },
            )
            if review is not None:
                await audit.append(
                    conn,
                    task_id=task_id,
                    actor="system",
                    event_type="task.flagged_for_review",
                    payload={"reason": review},
                )
        return True

    async def fail_current(
        self, task_id: uuid.UUID, code: FailureReason, detail: str, *, review: str | None = None
    ) -> None:
        """Best-effort failure from whatever active status the task has now (crash / lost worker paths)."""
        try:
            async with self._engine.connect() as conn:
                status = await tasks_repo.orch_get_status(conn, task_id)
            if status in ("RUNNING", "AWAITING_APPROVAL"):
                if code is FailureReason.WORKER_INTERRUPTED and review is None:
                    review = "worker interrupted"
                await self._fail_running(task_id, code, detail, from_status=status, review=review)
        except Exception:
            log.exception("could not fail task %s", task_id)


class Scheduler:
    """FIFO head per profile with FOR UPDATE NOWAIT (never SKIP LOCKED), then a ``run_task`` coroutine."""

    def __init__(
        self,
        engine: AsyncEngine,
        runner: AgentRunner,
        profiles: Mapping[str, BrowserProfile],
        *,
        instance: str,
        poll_s: float = 1.0,
        lease_ttl_s: int = queue.LEASE_TTL_SECONDS,
    ) -> None:
        self._engine = engine
        self._runner = runner
        self._profiles = profiles
        self._instance = instance
        self._poll = poll_s
        self._lease_ttl = lease_ttl_s
        self._running: dict[uuid.UUID, asyncio.Task[None]] = {}

    @property
    def running(self) -> set[uuid.UUID]:
        return set(self._running)

    async def run_forever(self) -> None:
        try:
            while True:
                try:
                    claimed = await self.tick()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("scheduler tick failed")
                    claimed = False
                if not claimed:
                    await asyncio.sleep(self._poll)
        finally:
            for t in self._running.values():
                t.cancel()
            await asyncio.gather(*self._running.values(), return_exceptions=True)

    async def tick(self) -> bool:
        claimed_any = False
        for profile_id in self._profiles:
            if self._running:  # one orchestrator replica runs one task at a time
                break
            async with self._engine.connect() as conn:
                head = await queue.fifo_head(conn, profile_id)
            if head is None:
                continue
            async with self._engine.begin() as conn:
                if not await queue.claim_head(conn, head, self._instance, ttl_seconds=self._lease_ttl):
                    continue
                await audit.append(
                    conn,
                    task_id=head,
                    actor="system",
                    event_type="task.state_changed",
                    payload={
                        "from": "PENDING",
                        "to": "RUNNING",
                        "reason_code": None,
                        "trigger": "scheduler",
                    },
                )
            t = asyncio.create_task(self._runner.run_task(head))
            self._running[head] = t
            t.add_done_callback(lambda _t, tid=head: self._running.pop(tid, None))
            claimed_any = True
        return claimed_any

    async def janitor_tick(self) -> int:
        """Fail RUNNING / AWAITING_APPROVAL tasks whose run lease expired (a dead instance; D10): nothing resumes."""
        async with self._engine.connect() as conn:
            ids = await tasks_repo.orch_run_expired_leases(conn)
        n = 0
        for task_id in ids:
            if task_id in self._running:
                continue
            await self._runner.fail_current(  # noqa: SLF001
                task_id,
                FailureReason.WORKER_INTERRUPTED,
                "The orchestrator instance that ran this task stopped.",
                review="run lease expired",
            )
            n += 1
        return n

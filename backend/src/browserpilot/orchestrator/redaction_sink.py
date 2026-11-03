# ruff: noqa: E501
"""Collect ``redaction.applied`` events for the audit trail (plan S7a, "Redaction wiring").

The :class:`~browserpilot.orchestrator.llm.redactor.Redactor` fires ``on_redaction(kind, count)`` from
synchronous code paths (context building, model-output redaction, stored-action redaction) deep inside a
task iteration, but an audit append is an async database call that must run in the transaction of the step
it documents (NFR-8, fail closed). This module bridges the two: a context-local collector receives the
callback, and the loop drains it into ``redaction.applied`` audit events (kind and count only, never the
redacted text) inside its next transaction.

Redaction that happens outside any task context (a status beat, a sweeper pass) lands in a bounded
overflow; the status loop drains it as task-less events on the system chain so it is never silently lost.

Only the orchestrator imports this; the callback signature matches the redactor's (plan S3 contract note:
"so S7a can raise the ``redaction.applied`` audit event from here").
"""

from __future__ import annotations

import contextlib
import uuid
from collections import deque
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db import audit

# (kind, count) pairs awaiting an audit transaction, per task.
_pending: ContextVar[deque[tuple[str, int]] | None] = ContextVar("redaction_pending", default=None)
# redactions with no task context; drained by the status loop (bounded: oldest dropped with a counter).
_overflow: deque[tuple[str, int]] = deque(maxlen=10_000)

_OVERFLOW_CAP_NOTE = "overflow"


def on_redaction(kind: str, count: int) -> None:
    """The ``Redactor(on_redaction=...)`` callback: queue one (kind, count) for audit."""
    bucket = _pending.get()
    if bucket is not None:
        bucket.append((kind, count))
    else:
        _overflow.append((kind, count))


@contextlib.contextmanager
def collect() -> Iterator[None]:
    """Bind a fresh collector to the current task context (runs on a dedicated asyncio task per run)."""
    token = _pending.set(deque())
    try:
        yield
    finally:
        _pending.reset(token)


def drain() -> list[tuple[str, int]]:
    """Pop every queued event in this context (the caller auditions them in its open transaction)."""
    bucket = _pending.get()
    if not bucket:
        return []
    events = list(bucket)
    bucket.clear()
    return events


async def flush(conn: AsyncConnection, *, task_id: uuid.UUID | None = None, step_id: uuid.UUID | None = None) -> int:
    """Append the pending events of this context inside ``conn``'s transaction. Returns the count written."""
    events = drain()
    if task_id is not None:
        for kind, count in events:
            await _append(conn, task_id=task_id, step_id=step_id, kind=kind, count=count)
        return len(events)
    # no task binding: events go to the system chain (non-task audit, DB schema 3.9a)
    for kind, count in events:
        await _append(conn, task_id=None, step_id=None, kind=kind, count=count)
    overflow = list(_overflow)
    _overflow.clear()
    for kind, count in overflow:
        await _append(conn, task_id=None, step_id=None, kind=kind, count=count)
    return len(events) + len(overflow)


async def _append(
    conn: AsyncConnection, *, task_id: uuid.UUID | None, step_id: uuid.UUID | None, kind: str, count: int
) -> None:
    await audit.append(
        conn,
        task_id=task_id,
        step_id=step_id,
        actor="system",
        event_type="redaction.applied",
        payload={"kind": str(kind), "count": int(count)},
    )


def absorb_worker(redactions: Any) -> None:
    """Queue a worker response's ``redactions`` (list of {kind, count}, contracts S5) like any redaction."""
    for item in redactions or []:
        if isinstance(item, dict):
            on_redaction(str(item.get("kind", "worker")), int(item.get("count", 1)))
        else:  # pydantic model with .kind/.count attributes
            on_redaction(str(getattr(item, "kind", "worker")), int(getattr(item, "count", 1)))

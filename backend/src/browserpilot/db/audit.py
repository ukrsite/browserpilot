# ruff: noqa: E501
"""Audit append through the role-callable `audit_append` function (DB schema 3.9, 3.9a), plus the Python
recomputation of the hash chain.

The application never writes audit_events directly (it has no privilege to). `append` must run in the SAME
transaction as the state change it records (fail closed, NFR-8): if the function raises (for example because the
event type is not allowed for the calling role), the whole transaction rolls back.

Usage by role: bp_api (user/system API events), bp_orch (orchestrator events, NULL actor user). bp_verifier cannot
call it; verification events are written inside verifier_complete, approval decisions inside approval_decide.
The chain helpers (`chain_hash`, `verify_chain_rows`) are pure and run in any process (bp-admin, tests, exports).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncConnection

from browserpilot.db.models import SYSTEM_CHAIN_ID, actor_type_t, audit_event_type_t

_APPEND = sa.text(
    "SELECT audit_append(:chain, :task, :step, :actor, :etype, :payload, :usr)"
).bindparams(
    sa.bindparam("chain", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("task", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("step", type_=pg.UUID(as_uuid=True)),
    sa.bindparam("actor", type_=actor_type_t),
    sa.bindparam("etype", type_=audit_event_type_t),
    sa.bindparam("payload", type_=pg.JSONB),
    sa.bindparam("usr", type_=pg.UUID(as_uuid=True)),
)


async def append(
    conn: AsyncConnection,
    *,
    task_id: uuid.UUID | None,
    actor: str,
    event_type: str,
    payload: dict[str, Any],
    step_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> int:
    """Append one event. Task events use chain = task id; non-task events use the fixed system chain."""
    chain = task_id if task_id is not None else SYSTEM_CHAIN_ID
    res = await conn.execute(
        _APPEND,
        {
            "chain": chain,
            "task": task_id,
            "step": step_id,
            "actor": actor,
            "etype": event_type,
            "payload": payload,
            "usr": actor_user_id,
        },
    )
    return int(res.scalar_one())


# ------------------------------------------------------------------ audit spool (S7b, architecture 678)
#
# When the POST-EXECUTION result transaction cannot be committed even after retries, the task is failed
# AUDIT_WRITE_FAILED with needs_operator_review and the events that the lost transaction would have written
# are spooled to ``<spool_dir>/<task_id>.jsonl`` so the operator can replay them. Writing the spool must never
# raise: a full/detached volume cannot be allowed to replace a fail-closed FAILED transition with a crash.


def spool_event(
    spool_dir: str,
    *,
    task_id: uuid.UUID | None,
    actor: str,
    event_type: str,
    payload: dict[str, Any],
    step_id: uuid.UUID | None = None,
) -> bool:
    """Append one event as a JSON line; True on success, False when the spool is unwritable (never raises)."""
    record = {
        "task_id": None if task_id is None else str(task_id),
        "step_id": None if step_id is None else str(step_id),
        "actor": actor,
        "event_type": event_type,
        "payload": payload,
        "spooled_at": datetime.now(UTC).isoformat(),
    }
    try:
        target = Path(spool_dir)
        target.mkdir(parents=True, exist_ok=True)
        name = str(task_id) if task_id is not None else "system"
        with (target / f"{name}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ hash chain, recomputed in Python (TC-13.14, SI-24)
#
# The chain hash is `sha256(prev_hash || utf8(jsonb_build_array(chain, seq, task, step, actor, type, user, payload,
# created_at_utc)::text))` (audit_write, DB schema 3.9). The helpers below reproduce that exactly so `bp-admin
# verify-audit-chain` and an exported log can be checked without trusting the database function.

GENESIS_HASH = bytes(32)


def _jsonb_string(s: str) -> str:
    # PostgreSQL escape_json: \" \\ \b \f \n \r \t, other control characters as \u00xx; everything else verbatim
    return json.dumps(s, ensure_ascii=False)


def jsonb_text(value: Any) -> str:
    """Render a JSON value exactly as ``jsonb::text``: sorted keys (length, then bytes), ``", "`` and ``": "``."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, float):
        return format(Decimal(repr(value)), "f")
    if isinstance(value, str):
        return _jsonb_string(value)
    if isinstance(value, Mapping):
        keys = sorted(value, key=lambda k: (len(k.encode("utf-8")), k.encode("utf-8")))
        return "{" + ", ".join(f"{_jsonb_string(k)}: {jsonb_text(value[k])}" for k in keys) + "}"
    if isinstance(value, Sequence):
        return "[" + ", ".join(jsonb_text(v) for v in value) + "]"
    raise TypeError(f"not a JSON value: {type(value).__name__}")


def parse_jsonb_text(text: str) -> Any:
    """Parse ``jsonb::text`` keeping numeric scale (``1.50`` stays ``Decimal('1.50')``)."""
    return json.loads(text, parse_float=Decimal, parse_int=int)


def _ts(created_at: datetime) -> str:
    return created_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _opt_uuid(v: uuid.UUID | str | None) -> str | None:
    return None if v is None else str(v)


def chain_hash(
    prev_hash: bytes,
    *,
    chain_id: uuid.UUID | str,
    seq: int,
    task_id: uuid.UUID | str | None,
    step_id: uuid.UUID | str | None,
    actor: str,
    event_type: str,
    actor_user_id: uuid.UUID | str | None,
    payload: Any,
    created_at: datetime,
) -> bytes:
    arr = [
        str(chain_id),
        seq,
        _opt_uuid(task_id),
        _opt_uuid(step_id),
        actor,
        event_type,
        _opt_uuid(actor_user_id),
        payload,
        _ts(created_at),
    ]
    return hashlib.sha256(prev_hash + jsonb_text(arr).encode("utf-8")).digest()


@dataclass(frozen=True)
class ChainCheck:
    ok: bool
    events: int
    first_bad_seq: int | None


def verify_chain_rows(
    rows: Iterable[Mapping[str, Any]], *, head_hash: bytes | None, head_seq: int | None = None
) -> ChainCheck:
    """Recompute one chain from its rows (ordered by seq). ``head_*`` come from audit_chains; a missing tail shows
    as a head mismatch and is reported at ``events + 1``. Mirrors audit_verify_chain."""
    prev = GENESIS_HASH
    n = 0
    for r in rows:
        n += 1
        expect = chain_hash(
            prev,
            chain_id=r["chain_id"],
            seq=r["seq"],
            task_id=r["task_id"],
            step_id=r["step_id"],
            actor=r["actor"],
            event_type=r["event_type"],
            actor_user_id=r["actor_user_id"],
            payload=r["payload"],
            created_at=r["created_at"],
        )
        if r["seq"] != n or bytes(r["prev_hash"]) != prev or bytes(r["hash"]) != expect:
            return ChainCheck(False, n, int(r["seq"]))
        prev = bytes(r["hash"])
    if n > 0 and head_hash is not None and prev != head_hash:
        return ChainCheck(False, n, n + 1)
    if head_seq is not None and n > 0 and head_seq != n:
        return ChainCheck(False, n, n + 1)
    return ChainCheck(True, n, None)

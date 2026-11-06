"""Log redaction: a structlog processor plus the single ``configure_logging()`` every process calls.

Third leaf of the import graph (C1): stdlib, ``structlog`` and ``domain.redaction_patterns`` only.
The processor runs over every string at every depth of the event dict, and over rendered exception
text, using the process's own secret registry plus the shape catalogue.

S7b (TC-N.16) adds the structured-log identity layer: four context vars every process binds for the
duration of a unit of work, and ``install_json_logging()``, which routes *stdlib* logging (what
every module here actually calls) through the same redaction processor as one JSON object per line.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import sys
import threading
import traceback
from collections.abc import Iterable, Iterator, MutableMapping
from datetime import UTC, datetime
from typing import IO, Any

import structlog

from browserpilot.domain.redaction_patterns import REDACTED, redact_text

MIN_SECRET_LEN = 6


class RedactionProcessor:
    """structlog processor: exact secret values first, then secret shapes."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._lock = threading.Lock()
        self._secrets: tuple[str, ...] = ()
        for s in secrets:
            self.register_secret(s)

    def register_secret(self, value: str) -> None:
        if len(value) < MIN_SECRET_LEN:
            return
        with self._lock:
            if value not in self._secrets:
                self._secrets = tuple(sorted((*self._secrets, value), key=len, reverse=True))

    def redact(self, text: str) -> str:
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, REDACTED)
        clean, _ = redact_text(text)
        return clean

    def _walk(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, dict):
            return {
                (self._walk(k) if isinstance(k, str) else k): self._walk(v)
                for k, v in value.items()
            }
        if isinstance(value, list | tuple):
            return [self._walk(v) for v in value]
        return value

    def __call__(
        self, logger: Any, method_name: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        for key in list(event_dict):
            event_dict[key] = self._walk(event_dict[key])
        return event_dict


_PROCESSOR = RedactionProcessor()


def get_processor() -> RedactionProcessor:
    return _PROCESSOR


def register_secret(value: str) -> None:
    """Add a secret value to the process-wide log redaction registry."""
    _PROCESSOR.register_secret(value)


def configure_logging(
    secrets: Iterable[str] = (), *, level: int = logging.INFO, stream: IO[str] | None = None
) -> RedactionProcessor:
    """Install JSON structlog logging with redaction. Idempotent; once per process."""
    for s in secrets:
        _PROCESSOR.register_secret(s)
    out = stream if stream is not None else sys.stdout
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,  # render first, so exception text is redacted too
            _PROCESSOR,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=out),
        cache_logger_on_first_use=False,
    )
    return _PROCESSOR


# -------------------------------------------------------------------------- log identity (N.16)

_task_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("bp_task_id", default=None)
_step_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("bp_step_id", default=None)
_correlation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "bp_correlation_id", default=None
)
_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "bp_request_id", default=None
)

_ID_VARS: dict[str, contextvars.ContextVar[str | None]] = {
    "task_id": _task_id,
    "step_id": _step_id,
    "correlation_id": _correlation_id,
    "request_id": _request_id,
}

# keys a caller may attach to one record with ``extra=`` (values are redacted at format time)
_EXTRA_KEYS = frozenset({"detail", "code", "kind", "reason", "path", "attempts", "service"})


def ids_dict() -> dict[str, str]:
    """The identity fields bound in the current context (TC-N.16): task/step/correlation/request."""
    out: dict[str, str] = {}
    for key, var in _ID_VARS.items():
        v = var.get()
        if v:
            out[key] = v
    return out


@contextlib.contextmanager
def id_scope(**ids: str | None) -> Iterator[None]:
    """Bind identity fields for the duration of the block (contextvar-scoped, nest-safe)."""
    tokens = [
        (var, var.set(str(value)))
        for key, value in ids.items()
        if value is not None and (var := _ID_VARS.get(key)) is not None
    ]
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


class JsonLogFormatter(logging.Formatter):
    """One JSON object per stdlib record, redacted like every other log surface (TC-N.16)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "event": record.getMessage(),
            "level": record.levelname,
            "logger": record.name,
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
        }
        payload.update(ids_dict())
        for key in _EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        exc = record.exc_info
        if exc is not None and exc[0] is not None and exc[1] is not None:
            payload["exception"] = "".join(traceback.format_exception(*exc))
        elif record.exc_text:
            payload["exception"] = record.exc_text
        return json.dumps(
            {k: _PROCESSOR.redact(v) if isinstance(v, str) else v for k, v in payload.items()},
            default=str,
        )


def install_json_logging(level: int = logging.INFO) -> None:
    """Route stdlib logging (uvicorn included) to stdout as JSON with redaction. Idempotent."""
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    root = logging.getLogger()
    if not any(isinstance(h.formatter, JsonLogFormatter) for h in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonLogFormatter())
        root.addHandler(handler)
    root.setLevel(level)

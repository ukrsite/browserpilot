"""Log redaction: a structlog processor plus the single ``configure_logging()`` every process calls.

Third leaf of the import graph (C1): stdlib, ``structlog`` and ``domain.redaction_patterns`` only.
The processor runs over every string at every depth of the event dict, and over rendered exception
text, using the process's own secret registry plus the shape catalogue.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Iterable, MutableMapping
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

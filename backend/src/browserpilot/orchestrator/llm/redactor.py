# ruff: noqa: E501
"""Outbound pattern redaction (architecture 9.3, NFR-2/NFR-13).

Pattern pass plus the orchestrator's own provider keys. Exact-value masking of mock-app credentials is the
worker's job (it is the only process that knows them); this pass is the second, independent layer. The
shape catalogue lives in ``domain.redaction_patterns`` (one source for worker mask, log processor and
this pass); every replacement is reported to ``on_redaction(kind, count)`` — kinds and counts, never
values — so S7a can raise the ``redaction.applied`` audit event from here.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from browserpilot.domain.redaction_patterns import redact_text

REDACTED = "[REDACTED]"


class Redactor:
    def __init__(
        self,
        secrets: Iterable[str] = (),
        *,
        on_redaction: Callable[[str, int], None] | None = None,
    ) -> None:
        self._secrets = tuple(s for s in secrets if len(s) >= 6)
        self._on_redaction = on_redaction

    def _report(self, counts: dict[str, int]) -> None:
        if self._on_redaction is not None:
            for kind, n in counts.items():
                self._on_redaction(kind, n)

    def redact(self, text: str) -> tuple[str, int]:
        """Return ``(clean_text, replacements)``. Exact configured secrets go first, then shapes."""
        total = 0
        for secret in self._secrets:
            n = text.count(secret)
            if n:
                text = text.replace(secret, REDACTED)
                total += n
                self._report({"secret_value": n})
        text, shape_counts = redact_text(text)
        total += sum(shape_counts.values())
        self._report(shape_counts)
        return text, total

    def redact_json(self, value: Any) -> tuple[Any, int]:
        """Redact every string of a JSON-able value (round trip through its serialisation)."""
        clean, n = self.redact(json.dumps(value, ensure_ascii=False))
        try:
            return json.loads(clean), n
        except (
            ValueError
        ):  # a replacement broke the JSON structure: store the redacted text instead
            return {"redacted_text": clean}, n

# ruff: noqa: E501
"""Outbound pattern redaction (architecture 9.3, NFR-2/NFR-13).

Pattern pass plus the orchestrator's own provider keys. Exact-value masking of mock-app credentials is the
worker's job (it is the only process that knows them); this pass is the second, independent layer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

REDACTED = "[REDACTED]"

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),  # provider-style API keys
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*\S{4,}"),
)


class Redactor:
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = tuple(s for s in secrets if len(s) >= 6)

    def redact(self, text: str) -> tuple[str, int]:
        """Return ``(clean_text, replacements)``."""
        count = 0
        for secret in self._secrets:
            n = text.count(secret)
            if n:
                text = text.replace(secret, REDACTED)
                count += n
        for pattern in _PATTERNS:
            text, n = pattern.subn(REDACTED, text)
            count += n
        return text, count

    def redact_json(self, value: Any) -> tuple[Any, int]:
        """Redact every string of a JSON-able value (round trip through its serialisation)."""
        clean, n = self.redact(json.dumps(value, ensure_ascii=False))
        try:
            return json.loads(clean), n
        except (
            ValueError
        ):  # a replacement broke the JSON structure: store the redacted text instead
            return {"redacted_text": clean}, n

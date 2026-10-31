"""Secret-shape catalogue (architecture 6.6 item 8, 14): pattern-based redaction only.

Pure and stdlib-only: shared by the worker mask, the orchestrator redactor and the log processor.
Exact-value matching of known secrets is each caller's own job; this module only knows *shapes*.
Every match is replaced by ``[REDACTED]`` and reported by *kind* and count, never by value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REDACTED = "[REDACTED]"


@dataclass(frozen=True)
class RedactionPattern:
    kind: str
    regex: re.Pattern[str]


def _p(kind: str, pattern: str, flags: int = 0) -> RedactionPattern:
    return RedactionPattern(kind, re.compile(pattern, flags))


# Order matters: more specific shapes first, so a JWT is not re-reported as long base64.
PATTERNS: tuple[RedactionPattern, ...] = (
    _p("private_key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    _p("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    _p("api_key", r"\bsk-[A-Za-z0-9_-]{16,}"),
    _p("aws_access_key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    _p("bearer_token", r"\bBearer\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
    _p("cookie", r"(?i)\b(?:set-cookie|cookie)\s*:\s*[^\r\n]+"),
    _p(
        "secret_assignment",
        r"(?i)\b(?:password|passwd|secret|api[_-]?key|token)\b\s*[:=]\s*\S{4,}",
    ),
    _p("long_hex", r"\b[0-9a-fA-F]{32,}\b"),
    # 32+ base64-alphabet characters that mix letters and digits (plain words, paths and ids do not)
    _p(
        "long_base64",
        r"(?<![A-Za-z0-9+=])(?=[A-Za-z0-9+]*[0-9])(?=[A-Za-z0-9+]*[A-Za-z])"
        r"[A-Za-z0-9+]{32,}={0,2}(?![A-Za-z0-9+=])",
    ),
    # bare ``name=value;`` cookie pairs (the value must be long enough to be a token)
    _p("cookie_pair", r"\b[A-Za-z_][\w.-]{1,40}=[A-Za-z0-9%._~+/-]{16,};"),
)

KINDS: tuple[str, ...] = tuple(p.kind for p in PATTERNS)


def redact_text(text: str) -> tuple[str, dict[str, int]]:
    """Replace every secret-shaped substring; return the clean text and ``{kind: count}``."""
    counts: dict[str, int] = {}
    for pattern in PATTERNS:
        text, n = pattern.regex.subn(REDACTED, text)
        if n:
            counts[pattern.kind] = counts.get(pattern.kind, 0) + n
    return text, counts

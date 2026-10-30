"""Exact-value and pattern masking (architecture 6.5 rule 8, 6.6).

``Masker`` replaces every occurrence of a registered worker secret, in its raw, URL-encoded,
base64 and HTML-escaped forms, with ``[REDACTED]``. Values of at least ``MIN_SUBSTRING_LEN``
characters are matched anywhere; shorter values are matched only as whole words (word
boundaries), so a 3-character secret does not shred unrelated text. Pattern masking covers
API-key shapes that were never registered (``sk-...``, ``AKIA...``, JWTs, bearer tokens, long
hex or base64 runs, cookie shapes).
"""

from __future__ import annotations

import base64
import html
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote, quote_plus

REPLACEMENT = "[REDACTED]"
MIN_SUBSTRING_LEN = 4

# Local pattern set (the shared ``domain.redaction_patterns`` module is not part of S1).
SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,}(?![0-9A-Fa-f])"),
    re.compile(
        r"(?<![A-Za-z0-9+/_=-])(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[A-Za-z])"
        r"[A-Za-z0-9+/_-]{40,}={0,2}"
    ),
    re.compile(r"\b[A-Za-z_][\w.-]{1,40}=[^;\s]{16,};"),
)


@dataclass(frozen=True)
class MaskResult:
    text: str
    exact: int
    pattern: int


def _variants(value: str) -> set[str]:
    raw = value.encode("utf-8")
    out = {
        value,
        quote(value, safe=""),
        quote_plus(value),
        html.escape(value, quote=True),
        html.escape(value, quote=False),
        base64.b64encode(raw).decode("ascii"),
        base64.urlsafe_b64encode(raw).decode("ascii"),
        base64.b64encode(raw).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="),
    }
    return {v for v in out if v}


class Masker:
    """Thread-safe registry of exact secret values plus the pattern masker."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._lock = threading.Lock()
        self._values: set[str] = set()
        self._regex: re.Pattern[str] | None = None
        for s in secrets:
            self.register(s)

    def register(self, value: str) -> None:
        if not value:
            return
        with self._lock:
            if value in self._values:
                return
            self._values.add(value)
            self._regex = None  # rebuilt lazily

    def _compiled(self) -> re.Pattern[str] | None:
        with self._lock:
            if self._regex is not None or not self._values:
                return self._regex
            long_forms: set[str] = set()
            short_forms: set[str] = set()
            for value in self._values:
                for v in _variants(value):
                    # Length is judged on the registered value, not on its encoded form.
                    if len(value) >= MIN_SUBSTRING_LEN:
                        long_forms.add(v)
                    else:
                        short_forms.add(v)
            parts: list[str] = [re.escape(v) for v in sorted(long_forms, key=len, reverse=True)]
            parts += [
                rf"(?<!\w){re.escape(v)}(?!\w)" for v in sorted(short_forms, key=len, reverse=True)
            ]
            self._regex = re.compile("|".join(parts))
            return self._regex

    def mask(self, text: str, *, patterns: bool = True) -> MaskResult:
        """Return the masked text with the number of exact and pattern replacements."""
        if not text:
            return MaskResult(text, 0, 0)
        exact = 0
        regex = self._compiled()
        if regex is not None:
            text, exact = regex.subn(REPLACEMENT, text)
        pattern = 0
        for pat in SECRET_PATTERNS if patterns else ():
            text, n = pat.subn(REPLACEMENT, text)
            pattern += n
        return MaskResult(text, exact, pattern)

    def mask_text(self, text: str) -> str:
        return self.mask(text).text

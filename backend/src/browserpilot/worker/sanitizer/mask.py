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
import math
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote, quote_plus

from browserpilot.domain.redaction_patterns import PATTERNS as _DOMAIN_PATTERNS

REPLACEMENT = "[REDACTED]"
MIN_SUBSTRING_LEN = 4

# The worker's pattern set is a superset of the shared shape catalogue (architecture 6.6 item 8):
# the local additions are kept for their tighter boundaries, the domain ones catch shapes the
# local file missed (short Bearer runs, key=value assignments, private key blocks).
SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,}(?![0-9A-Fa-f])"),
    # 40+ base64url runs with all three classes (upper, lower, digit). A random secret encoded
    # this way misses uppercase with probability ~(37/64)^40 ≈ 4e-10, while kebab-case ids,
    # slugs and task names (lowercase + digits + hyphens) never carry uppercase — and the
    # hyphen-inclusive class would otherwise shred them.
    re.compile(
        r"(?<![A-Za-z0-9+/_=-])(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[a-z])"
        r"(?=[A-Za-z0-9+/_-]*[A-Z])[A-Za-z0-9+/_-]{40,}={0,2}"
    ),
    re.compile(r"\b[A-Za-z_][\w.-]{1,40}=[^;\s]{16,};"),
    *(p.regex for p in _DOMAIN_PATTERNS),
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
        value.replace("&", "&#38;")
        .replace("<", "&#60;")
        .replace(">", "&#62;")
        .replace('"', "&#34;")
        .replace("'", "&#39;"),
        base64.b64encode(raw).decode("ascii"),
        base64.urlsafe_b64encode(raw).decode("ascii"),
        base64.b64encode(raw).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="),
    }
    # Base64 windows at every byte alignment: a secret carried inside a larger base64 blob
    # (JSON wrapped whole) surfaces as a shift-1 or shift-2 slice, not the plain encoding. The
    # shift-0 core is the plain encoding minus its quantum tail — shorter than the padding-stripped
    # form when the value length is 2 mod 3, so it must be registered in its own right.
    for shift in (0, 1, 2):
        padded = b"\x00" * shift + raw
        start, end = math.ceil(shift * 8 / 6), ((shift + len(raw)) * 8) // 6
        out.add(base64.b64encode(padded).decode("ascii")[start:end])
        out.add(base64.urlsafe_b64encode(padded).decode("ascii")[start:end])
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

"""Sanitizer rules shared by the extraction script and its Python post-processing (6.5)."""

from __future__ import annotations

# Elements never emitted and never descended into (rule 1).
DROP_TAGS: tuple[str, ...] = (
    "script",
    "style",
    "noscript",
    "template",
    "iframe",
    "object",
    "embed",
    "head",
    "svg",
    "canvas",
    "audio",
    "video",
)

# Attributes the extraction function may read (rule 3). Documentation and a test pin; the
# JavaScript reads nothing else.
ATTR_WHITELIST: tuple[str, ...] = (
    "role",
    "name",
    "type",
    "placeholder",
    "required",
    "disabled",
    "checked",
    "value",
    "href",
    "selected",
)

# ``autocomplete`` tokens that mark a credential field (rule 4).
CREDENTIAL_AUTOCOMPLETE: tuple[str, ...] = (
    "username",
    "current-password",
    "new-password",
    "one-time-code",
)

CREDENTIAL_MASK = "***"

MAX_NODES = 400
MAX_DEPTH = 12
MAX_TOTAL_CHARS = 20_000
MAX_TEXT = 500
MAX_OPTIONS = 100
MAX_TABLE_COLS = 12
MAX_TABLE_ROWS = 50
MAX_QUERY_ITEMS = 5

INPUT_TYPES: frozenset[str] = frozenset(
    {
        "text",
        "email",
        "number",
        "password",
        "search",
        "tel",
        "url",
        "textarea",
        "checkbox",
        "radio",
    }
)


def clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def normalize_input_type(raw: str) -> str:
    """Map any HTML input type onto the contract's closed set (unknown types read as text)."""
    raw = (raw or "text").lower()
    return raw if raw in INPUT_TYPES else "text"

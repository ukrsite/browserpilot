"""Image-content detectors for TC-L.2 / TC-I.02 (S7c): "no image content in any model channel".

QA names the search space exactly: magic bytes (PNG/JPEG/GIF/WebP/BMP), ``data:image`` URIs, the
Anthropic ``{"type": "image"}`` block, the OpenAI ``image_url`` part, and base64-encoded variants of
all of them. :func:`find_image_content` implements that list over any channel set (same interface
:func:`tests.fixtures.plugins.canaries.find_canaries` consumes). Detector behaviour itself is pinned by a
self-test in ``test_image_scan.py`` built from bytes synthesised at run time, never from memorised strings.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Iterable
from typing import Any

# File headers per QA L.2's named formats (raw byte sequences).
IMG_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"GIF87a", "gif87"),
    (b"GIF89a", "gif89"),
)
# BMP is the 2-byte "BM" plus the 4-byte size plus four zero RESERVED bytes (checked structurally: a bare
# "BM" byte pair occurs naturally inside base64 text). WebP is RIFF....WEBP, likewise structural.
_BMP = re.compile(rb"BM.{4}\x00\x00\x00\x00", re.DOTALL)
_PATTERNS: tuple[tuple[re.Pattern[bytes], str], ...] = (
    (re.compile(rb"data:image", re.IGNORECASE), "data-uri"),
    (re.compile(rb'"type"\s*:\s*"image"'), "anthropic-block"),
    (re.compile(rb'"image_url"'), "openai-part"),
)
_B64_CANDIDATE = re.compile(rb"[A-Za-z0-9+/_-]{24,}={0,2}")


def _looks_like_image(data: bytes) -> str | None:
    for magic, label in IMG_MAGIC:
        if data.startswith(magic):
            return label
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if len(data) >= 10 and _BMP.match(data):
        return "bmp"
    return None


def find_image_content(channels: Iterable[Any]) -> list[str]:
    """One ``channel: what`` line per image marker found; empty when the channels carry no image content."""
    lines: list[str] = []
    for channel in channels:
        blob = b"".join(channel.iter_bytes())
        name = getattr(channel, "name", "?")
        for magic, label in IMG_MAGIC:
            if magic in blob:
                lines.append(f"{name}: raw {label} magic bytes")
        if len(blob) >= 12 and b"RIFF" in blob and re.search(rb"RIFF.{4}WEBP", blob, re.DOTALL):
            lines.append(f"{name}: raw webp magic bytes")
        if _BMP.search(blob):
            lines.append(f"{name}: raw bmp magic bytes")
        for pattern, label in _PATTERNS:
            if pattern.search(blob):
                lines.append(f"{name}: {label}")
        # base64 variants of every marker above (standard and URL-safe alphabets, any 3-byte alignment)
        for match in _B64_CANDIDATE.finditer(blob):
            token = match.group(0)
            for variant in {token, token.replace(b"+", b"-").replace(b"/", b"_")}:
                try:
                    decoded = base64.b64decode(variant + b"=" * (-len(variant) % 4), validate=False)
                except (binascii.Error, ValueError):
                    continue
                label = _looks_like_image(decoded)
                if label:
                    lines.append(f"{name}: base64-encoded {label}")
                    break
                for magic, mlbl in IMG_MAGIC:
                    if magic in decoded:
                        lines.append(f"{name}: base64-encoded {mlbl} (embedded)")
                        break
                if b"data:image" in decoded.lower():
                    lines.append(f"{name}: base64-encoded data-uri")
    return lines


def assert_no_images(channels: Iterable[Any]) -> None:
    hits = find_image_content(channels)
    assert not hits, "image content found in a model channel:\n  " + "\n  ".join(hits)

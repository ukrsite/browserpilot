"""Origin + path-prefix allowlist normaliser (FR-14, SI-6, SI-14)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import unquote, urlsplit

UrlErrorCode = Literal[
    "url_malformed", "scheme_not_allowed", "origin_not_allowed", "path_not_allowed"
]

_DEFAULT_PORTS = {"http": 80, "https": 443}
_ENCODED_DANGEROUS = re.compile(r"%(2e|2f|5c|00)", re.IGNORECASE)
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f\\]")


@dataclass(frozen=True)
class UrlCheck:
    ok: bool
    code: UrlErrorCode | None = None
    message: str = ""
    path: str | None = None  # normalised path when ok


def _fail(code: UrlErrorCode, message: str) -> UrlCheck:
    return UrlCheck(ok=False, code=code, message=message)


def normalize_path(raw_path: str) -> str | None:
    """Percent-decode once, resolve dot-segments. None when the path is unsafe or malformed."""
    if _ENCODED_DANGEROUS.search(raw_path):
        return None
    decoded = unquote(raw_path)
    if _ENCODED_DANGEROUS.search(decoded) or "\x00" in decoded or "\\" in decoded:
        return None
    if not decoded.startswith("/"):
        return None
    parts = decoded.split("/")[1:]
    stack: list[str] = []
    trailing = False
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part in ("", "."):
            trailing = last
        elif part == "..":
            if not stack:
                return None  # climbs above the root
            stack.pop()
            trailing = last
        else:
            if ".." in part:
                # A segment merely *containing* dot-dot ("0..", "..1") is a traversal lookalike:
                # servers and normalisers downstream disagree about it, so nothing carrying it
                # may be reported as an allowlisted path (TC-8.18 property).
                return None
            stack.append(part)
            trailing = False
    return "/" + "/".join(stack) + ("/" if trailing and stack else "")


def split_origin(origin: str) -> tuple[str, str, int] | None:
    """``(scheme, host, port)`` of a bare origin, or None if not a clean http(s) origin."""
    if _BAD_CHARS.search(origin):
        return None
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or parts.username is not None or parts.password is not None:
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    host = parts.hostname
    if not host or host.endswith("."):
        return None
    return scheme, host.lower(), port if port is not None else _DEFAULT_PORTS[scheme]


@dataclass(frozen=True)
class Allowlist:
    scheme: str
    host: str
    port: int
    prefixes: tuple[str, ...]

    @classmethod
    def build(cls, origin: str, prefixes: list[str] | tuple[str, ...]) -> Allowlist:
        parsed = split_origin(origin)
        if parsed is None:
            raise ValueError(f"invalid profile origin: {origin!r}")
        if not prefixes or any(not p.startswith("/") or not p.endswith("/") for p in prefixes):
            raise ValueError("path prefixes must start and end with '/'")
        return cls(parsed[0], parsed[1], parsed[2], tuple(prefixes))

    def path_allowed(self, path: str) -> bool:
        """Normalised-path check, for the worker network guard and link filtering."""
        norm = normalize_path(path)
        return norm is not None and self._prefix_ok(norm)

    def _prefix_ok(self, norm: str) -> bool:
        # A prefix "/app/" admits "/app/" itself; "/app" (no slash) is not under it.
        return any(norm.startswith(p) for p in self.prefixes)

    def check_url(self, url: str) -> UrlCheck:
        if not url or _BAD_CHARS.search(url):
            return _fail("url_malformed", "url is empty or contains forbidden characters")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return _fail("url_malformed", "url could not be parsed")
        scheme = parts.scheme.lower()
        if not scheme:
            return _fail("url_malformed", "url must be absolute")
        if scheme not in _DEFAULT_PORTS:
            return _fail("scheme_not_allowed", f"scheme {scheme!r} is not allowed")
        if (
            not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or "@" in parts.netloc
        ):
            return _fail("url_malformed", "url has no host or carries userinfo")
        host = parts.hostname
        if not host or host.endswith("."):
            return _fail("url_malformed", "url host is malformed")
        eff_port = port if port is not None else _DEFAULT_PORTS[scheme]
        if scheme != self.scheme or host.lower() != self.host or eff_port != self.port:
            return _fail("origin_not_allowed", "url origin does not match the profile origin")
        norm = normalize_path(parts.path or "/")
        if norm is None or not self._prefix_ok(norm):
            return _fail("path_not_allowed", "url path is outside the allowed prefixes")
        return UrlCheck(ok=True, path=norm)


def host_in_allowlist(host: str, allowed_hosts: set[str] | frozenset[str]) -> bool:
    return host.lower() in {h.lower() for h in allowed_hosts}

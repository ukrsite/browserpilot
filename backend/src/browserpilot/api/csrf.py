# ruff: noqa: E501
"""CSRF: Origin check + X-CSRF-Token compared in constant time against the stored session hash (API 1).

The CSRF token is derived deterministically from the session cookie token, so that
GET /api/auth/session can return it again while the database stores only its SHA-256.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from fastapi import Request

from browserpilot.api.errors import ApiError


def sha256(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def csrf_token_for(session_token: str) -> str:
    digest = hashlib.sha256(b"bp-csrf-v1:" + session_token.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def check_origin(request: Request, public_origin: str) -> None:
    origin = request.headers.get("origin")
    if origin is None or origin != public_origin:
        raise ApiError(403, "CSRF_FAILED", "Missing or invalid Origin.")


def check_csrf(request: Request, public_origin: str, stored_csrf_hash: bytes) -> str:
    """Return the validated CSRF token string (needed for approval_decide)."""
    check_origin(request, public_origin)
    token = request.headers.get("x-csrf-token")
    if not token or len(token) > 256:
        raise ApiError(403, "CSRF_FAILED", "Missing or invalid CSRF token.")
    if not hmac.compare_digest(sha256(token), bytes(stored_csrf_hash)):
        raise ApiError(403, "CSRF_FAILED", "Missing or invalid CSRF token.")
    return token

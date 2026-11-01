# ruff: noqa: E501
"""API process settings: BP_API_* environment variables only (architecture C10).

The API never reads BP_ORCH_*, BP_VERIFIER_* or BP_MIGRATE_* variables.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ApiSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    database_url: SecretStr  # BP_API_DATABASE_URL, postgresql+asyncpg://bp_api:...
    public_origin: str = "http://localhost:3000"  # BP_API_PUBLIC_ORIGIN (CSRF Origin check)
    cookie_secure: bool = True  # BP_API_COOKIE_SECURE=false only for http localhost
    cookie_samesite: Literal["lax", "strict"] = "strict"  # BP_API_COOKIE_SAMESITE (S6: cross-site posts must not carry the session)
    max_steps: int = Field(40, ge=1, le=100)  # BP_API_MAX_STEPS
    max_wall_clock_seconds: int = Field(600, ge=30, le=3600)  # BP_API_MAX_WALL_CLOCK_SECONDS
    max_consecutive_failures: int = Field(3, ge=1, le=10)  # BP_API_MAX_CONSECUTIVE_FAILURES
    approval_timeout_seconds: int = Field(1800, ge=60, le=86400)  # BP_API_APPROVAL_TIMEOUT_SECONDS
    session_idle_minutes: int = Field(30, ge=1)  # BP_API_SESSION_IDLE_MINUTES
    session_absolute_hours: int = Field(8, ge=1)  # BP_API_SESSION_ABSOLUTE_HOURS
    login_max_failures: int = Field(5, ge=1)  # BP_API_LOGIN_MAX_FAILURES
    login_lock_minutes: int = Field(15, ge=1)  # BP_API_LOGIN_LOCK_MINUTES
    max_body_bytes: int = 64 * 1024

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ApiSettings:
        e = os.environ if env is None else env

        def g(name: str) -> str | None:
            v = e.get(f"BP_API_{name}")
            return v if v not in (None, "") else None

        raw: dict[str, object] = {}
        url = g("DATABASE_URL")
        if url is None:
            raise RuntimeError("BP_API_DATABASE_URL is not set")
        raw["database_url"] = url
        for field, name in (
            ("public_origin", "PUBLIC_ORIGIN"),
            ("cookie_samesite", "COOKIE_SAMESITE"),
            ("max_steps", "MAX_STEPS"),
            ("max_wall_clock_seconds", "MAX_WALL_CLOCK_SECONDS"),
            ("max_consecutive_failures", "MAX_CONSECUTIVE_FAILURES"),
            ("approval_timeout_seconds", "APPROVAL_TIMEOUT_SECONDS"),
            ("session_idle_minutes", "SESSION_IDLE_MINUTES"),
            ("session_absolute_hours", "SESSION_ABSOLUTE_HOURS"),
            ("login_max_failures", "LOGIN_MAX_FAILURES"),
            ("login_lock_minutes", "LOGIN_LOCK_MINUTES"),
        ):
            v = g(name)
            if v is not None:
                raw[field] = v
        secure = g("COOKIE_SECURE")
        if secure is not None:
            raw["cookie_secure"] = secure.strip().lower() not in ("false", "0", "no")
        return cls.model_validate(raw)

    @property
    def limits(self) -> dict[str, int]:
        return {
            "max_steps": self.max_steps,
            "max_wall_clock_seconds": self.max_wall_clock_seconds,
            "max_consecutive_failures": self.max_consecutive_failures,
            "approval_timeout_seconds": self.approval_timeout_seconds,
        }

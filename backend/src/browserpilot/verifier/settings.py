# ruff: noqa: E501
"""Verifier settings: BP_VERIFIER_* environment variables (architecture 10, 13.1).

No worker token, no provider key, no UI credentials. Secrets are ``SecretStr``.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr

PREFIX = "BP_VERIFIER_"


class VerifierSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    database_url: SecretStr
    api_key: SecretStr
    mock_verify_url: str = "http://mock-verify:8082"
    freshness_skew_seconds: float = 5.0
    instance_id: str = Field(default_factory=lambda: f"verifier-{uuid.uuid4()}")
    poll_seconds: float = 1.0
    heartbeat_seconds: float = 10.0
    read_attempts: int = 3
    read_retry_seconds: float = 2.0
    request_timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> VerifierSettings:
        src = os.environ if env is None else env

        def get(name: str) -> str | None:
            value = src.get(PREFIX + name)
            return value if value not in (None, "") else None

        url, key = get("DATABASE_URL"), get("API_KEY")
        if url is None:
            raise ValueError("BP_VERIFIER_DATABASE_URL is required")
        if key is None:
            raise ValueError("BP_VERIFIER_API_KEY is required")
        values: dict[str, object] = {"database_url": SecretStr(url), "api_key": SecretStr(key)}
        if (v := get("MOCK_VERIFY_URL")) is not None:
            values["mock_verify_url"] = v
        if (v := get("INSTANCE_ID")) is not None:
            values["instance_id"] = v
        floats = {
            "FRESHNESS_SKEW_SECONDS": "freshness_skew_seconds",
            "POLL_SECONDS": "poll_seconds",
            "HEARTBEAT_SECONDS": "heartbeat_seconds",
            "READ_RETRY_SECONDS": "read_retry_seconds",
            "REQUEST_TIMEOUT_SECONDS": "request_timeout_seconds",
        }
        for env_name, field in floats.items():
            if (v := get(env_name)) is not None:
                values[field] = float(v)
        if (v := get("READ_ATTEMPTS")) is not None:
            values["read_attempts"] = int(v)
        return cls(**values)  # type: ignore[arg-type]

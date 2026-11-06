# ruff: noqa: E501
"""Orchestrator settings: BP_ORCH_* environment variables (architecture 13.1, C10).

Plain pydantic model read once at startup; every secret is a ``SecretStr``. The model never sees the
database URL, the worker token or any provider key: the settings object stays inside the process.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr

PREFIX = "BP_ORCH_"


class OrchestratorSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    database_url: SecretStr
    worker_url: str = "http://browser-worker:9000"
    worker_rpc_token: SecretStr = SecretStr("")
    provider: str = "scripted"
    model: str | None = None
    script_path: str | None = None
    anthropic_api_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    anthropic_base_url: str | None = None
    openai_base_url: str | None = None
    openai_structured_mode: str = "tools"
    profiles_file: str = "/config/profiles.yaml"
    profile_host_allowlist: str = "mock-app,localhost"
    mock_app_url: str = "http://mock-app:8081"
    instance_label: str | None = None
    instance_id: str = Field(default_factory=lambda: f"orch-{uuid.uuid4()}")
    # S7b (architecture 13.1): retention window, the audit spool directory and the verification-overdue
    # threshold. The janitor marks a VERIFYING task overdue only when the elapsed time is STRICTLY
    # greater than verify_overdue_seconds; needs_operator_review is never set by it.
    snapshot_retention_days: int = 30
    audit_spool_dir: str = "/var/lib/browserpilot/audit_spool"
    verify_overdue_seconds: float = 120.0
    # cadences (seconds); the defaults are the architecture values, tests shorten the polls.
    # QA 2.5 names: BP_ORCH_POLL_MS / BP_ORCH_SWEEP_SECONDS override BP_ORCH_POLL_SECONDS /
    # BP_ORCH_SWEEPER_SECONDS when both are present.
    poll_seconds: float = 1.0
    heartbeat_seconds: float = 10.0
    status_seconds: float = 10.0
    sweeper_seconds: float = 5.0
    janitor_seconds: float = 30.0
    keepalive_seconds: float = 60.0
    worker_timeout_seconds: float = 60.0
    gateway_backoff_base_seconds: float = 1.0
    lease_ttl_seconds: int = 30

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> OrchestratorSettings:
        src = os.environ if env is None else env

        def get(name: str) -> str | None:
            value = src.get(PREFIX + name)
            return value if value not in (None, "") else None

        values: dict[str, object] = {}
        url = get("DATABASE_URL")
        if url is None:
            raise ValueError("BP_ORCH_DATABASE_URL is required")
        values["database_url"] = SecretStr(url)
        simple = {
            "WORKER_URL": "worker_url",
            "PROVIDER": "provider",
            "MODEL": "model",
            "SCRIPT_PATH": "script_path",
            "PROFILES_FILE": "profiles_file",
            "PROFILE_HOST_ALLOWLIST": "profile_host_allowlist",
            "INSTANCE_ID": "instance_label",
            "ANTHROPIC_BASE_URL": "anthropic_base_url",
            "OPENAI_BASE_URL": "openai_base_url",
            "OPENAI_STRUCTURED_MODE": "openai_structured_mode",
            "MOCK_APP_URL": "mock_app_url",
            "AUDIT_SPOOL_DIR": "audit_spool_dir",
        }
        for env_name, field in simple.items():
            if (v := get(env_name)) is not None:
                values[field] = v
        secrets = {
            "WORKER_RPC_TOKEN": "worker_rpc_token",
            "ANTHROPIC_API_KEY": "anthropic_api_key",
            "OPENAI_API_KEY": "openai_api_key",
        }
        for env_name, field in secrets.items():
            if (v := get(env_name)) is not None:
                values[field] = SecretStr(v)
        floats = {
            "POLL_SECONDS": "poll_seconds",
            "HEARTBEAT_SECONDS": "heartbeat_seconds",
            "STATUS_SECONDS": "status_seconds",
            "SWEEPER_SECONDS": "sweeper_seconds",
            "JANITOR_SECONDS": "janitor_seconds",
            "KEEPALIVE_SECONDS": "keepalive_seconds",
            "WORKER_TIMEOUT_SECONDS": "worker_timeout_seconds",
            "GATEWAY_BACKOFF_SECONDS": "gateway_backoff_base_seconds",
        }
        for env_name, field in floats.items():
            if (v := get(env_name)) is not None:
                values[field] = float(v)
        if (v := get("LEASE_TTL_SECONDS")) is not None:
            values["lease_ttl_seconds"] = int(v)
        if (v := get("SNAPSHOT_RETENTION_DAYS")) is not None:
            values["snapshot_retention_days"] = int(v)
        if (v := get("VERIFY_OVERDUE_SECONDS")) is not None:
            values["verify_overdue_seconds"] = float(v)
        # QA 2.5 names take precedence over the earlier *_SECONDS spellings.
        if (v := get("POLL_MS")) is not None:
            values["poll_seconds"] = float(v) / 1000.0
        if (v := get("SWEEP_SECONDS")) is not None:
            values["sweeper_seconds"] = float(v)
        return cls(**values)  # type: ignore[arg-type]

    @property
    def provider_config(self) -> dict[str, object]:
        """Factory arguments for ``providers.registry`` (secrets unwrapped only here)."""
        return {
            "script_path": self.script_path,
            "model": self.model,
            "anthropic_api_key": self.anthropic_api_key.get_secret_value() or None,
            "openai_api_key": self.openai_api_key.get_secret_value() or None,
            "anthropic_base_url": self.anthropic_base_url,
            "openai_base_url": self.openai_base_url,
            "openai_structured_mode": self.openai_structured_mode,
        }

    @property
    def provider_secrets(self) -> list[str]:
        """Provider keys the outbound redactor also scans for."""
        return [
            s
            for s in (
                self.anthropic_api_key.get_secret_value(),
                self.openai_api_key.get_secret_value(),
            )
            if s
        ]

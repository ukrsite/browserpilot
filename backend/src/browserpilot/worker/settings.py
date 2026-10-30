"""Worker settings from ``BP_WORKER_*`` environment variables (architecture 13.1).

Imported only by ``worker.main`` (everything except the credential fields) and
``worker.secrets`` (the only reader of ``credentials``): import-linter contract C4.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr

SECRET_PREFIX = "BP_WORKER_SECRET__"  # noqa: S105 - env var name prefix, not a secret
MIN_TOKEN_LEN = 16


class WorkerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rpc_token: SecretStr = Field(min_length=MIN_TOKEN_LEN)
    profiles_file: str = "/config/profiles.yaml"
    profile_host_allowlist: str = "mock-app,localhost"
    context_idle_seconds: int = Field(default=900, ge=1)
    host: str = "0.0.0.0"  # noqa: S104 - container-internal network only
    port: int = Field(default=9000, ge=1, le=65535)
    headless: bool = True
    no_sandbox: bool = False  # documented dev fallback, inside the internal-only container
    # Credential values by lowercase ref name (``BP_WORKER_SECRET__MOCK_APP_USERNAME`` ->
    # ``mock_app_username``). Read only by ``worker.secrets``.
    credentials: dict[str, SecretStr] = Field(default_factory=dict)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> WorkerSettings:
        env = os.environ if env is None else env
        creds = {
            k[len(SECRET_PREFIX) :].lower(): SecretStr(v)
            for k, v in env.items()
            if k.startswith(SECRET_PREFIX) and v
        }
        kwargs: dict[str, object] = {
            "rpc_token": env.get("BP_WORKER_RPC_TOKEN", ""),
            "credentials": creds,
        }
        mapping = {
            "BP_WORKER_PROFILES_FILE": "profiles_file",
            "BP_WORKER_PROFILE_HOST_ALLOWLIST": "profile_host_allowlist",
            "BP_WORKER_CONTEXT_IDLE_SECONDS": "context_idle_seconds",
            "BP_WORKER_HOST": "host",
            "BP_WORKER_PORT": "port",
            "BP_WORKER_HEADLESS": "headless",
            "BP_WORKER_NO_SANDBOX": "no_sandbox",
        }
        for var, field in mapping.items():
            if var in env:
                kwargs[field] = env[var]
        return cls.model_validate(kwargs)

# ruff: noqa: E501
"""compose-prod-like fixture (plan S4, QA 2.1): a separate compose project with ``MOCK_APP_MODE=prod`` and WITHOUT
``docker-compose.test.yml``, Docker-assigned host ports, torn down at the end of the session.

Only the mock app and what it needs (``mock-db``, ``mock-migrate``) are started: that is the surface the prod-mode
checks (TC-24.4, TC-24.5, TC-25.13, TC-S.39) exercise. ``mock-migrate`` stops at revision 0002 in prod mode, so the
``mock_test`` role and every ``test_*`` function must not exist. The test token and test password are blanked, as they
are in a real deployment. Built once here; S9 and later slices only import it.

Fixture ``prod_like`` -> ``ProdLike`` with ``.url`` (mock UI), ``.run(...)`` (compose passthrough), ``.env`` and the
helper ``.sql(role, sql, params)`` that runs SQL as a mock role inside the prod-mode ``mock-app`` container.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest

from tests.fixtures.plugins.base import ENV_FILE, ROOT, Stack
from tests.fixtures.plugins.mock_app import mock_runner

PROD_ENV = {"MOCK_APP_MODE": "prod", "MOCK_TEST_TOKEN": "", "MOCK_TEST_PASSWORD": ""}
_PORTS_OVERRIDE = """services:
  mock-app:
    ports: !override
      - "127.0.0.1::8081"
"""


class ProdLike(Stack):
    """A ``Stack`` over the prod-mode project: only ``docker-compose.yml``, prod environment, own project name."""

    def __init__(self, project: str, override_file: Path) -> None:  # noqa: D107 - see class docstring
        self.project = project
        from tests.fixtures.plugins.base import _env_file

        self.env = _env_file()
        self.base = [
            "docker", "compose", "-p", project, "--env-file", str(ENV_FILE),
            "-f", str(ROOT / "docker-compose.yml"), "-f", str(override_file),
        ]
        self.process_env = {**os.environ, **PROD_ENV}

    def run(self, *args: str, input: str | None = None, timeout: int = 120, check: bool = True):  # noqa: A002
        proc = subprocess.run([*self.base, *args], input=input, capture_output=True, text=True, cwd=ROOT,
                              timeout=timeout, env=self.process_env)
        if check and proc.returncode != 0:
            raise RuntimeError(f"docker compose {' '.join(args)} failed ({proc.returncode}): {proc.stderr[-2000:]}")
        return proc

    def up(self) -> None:
        self.run("up", "-d", "--build", "--wait", "mock-app", timeout=900)

    def down(self) -> None:
        self.run("down", "-v", "--remove-orphans", check=False, timeout=180)

    @property
    def url(self) -> str:
        return "http://" + self.host_port("mock-app:8081")

    def sql(self, role: str, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        return mock_runner(self, role)(sql, params)


@pytest.fixture(scope="session")
def prod_like(stack: Stack):
    """Bring the prod-mode mock stack up on first use; always tear it down."""
    tmp = tempfile.TemporaryDirectory(prefix="bp-prod-like-")
    override = Path(tmp.name) / "ports.override.yml"
    override.write_text(_PORTS_OVERRIDE)
    pl = ProdLike(f"{stack.project}-prod", override)
    try:
        pl.up()
        yield pl
    finally:
        pl.down()
        tmp.cleanup()

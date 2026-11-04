# ruff: noqa: E501
"""TC-L.4 (S7c): exception, startup/shutdown and fault-injection logs are clean, and debug plumbing is absent.

QA L.4 names four log classes to sweep — exception logs, startup/shutdown lines, fault-injection
sessions, plus the assertion that no Playwright debug environment survives into the worker. The run
leg drives: a scripted NEW run whose pages carry canaries (pattern-masking paths), a wire-mocked run
with armed HTTP 5xx provider faults (SDK exception + retry logs), a mock-app 5xx run (worker failure
handling logs), and a stop/start cycle of the browser-worker and orchestrator (clean startup/shutdown
lines). Then every BrowserPilot container log is canary-scanned; Playwright debug markers must not
appear in the logs or in the worker's resolved compose environment.
"""

from __future__ import annotations

import contextlib

import httpx
import pytest

from tests.fixtures.plugins.base import Stack
from tests.fixtures.plugins.canaries import Canary, ContainerLogsChannel, assert_no_canary
from tests.fixtures.plugins.net import Net
from tests.integration.core.test_redaction_audit import _shape_text
from tests.integration.scan import runner

pytestmark = [pytest.mark.int, pytest.mark.sec]

# the S7a LOG_SERVICES list, extended with the two helper services L.4 sweeps ("every container")
LOG_SERVICES = ("api", "orchestrator", "browser-worker", "verifier", "migrate", "mock-verify")
_PW_DEBUG_NEEDLES = (b"DEBUG=pw", b"PWDEBUG", b"pw:api", b"pw:protocol", b"playwright:trace")


@pytest.mark.tc("TC-L.4")
def test_l4_exception_startup_and_fault_logs_are_clean(
    operator_client: httpx.Client, sqlx, sp, mock_api, stack: Stack, net: Net, canaries: list[Canary]
):
    """QA L.4: after exception, startup/shutdown and fault-injection traffic, no canary appears in any
    service log; no Playwright debug marker appears in logs or in the worker's environment."""
    # (1) leak run: masking paths emit log lines around every redaction
    sp.use("NEW")
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))
    runner.run_new(operator_client)

    # (2) wire run with armed provider faults: SDK raises -> exception + retry logging on the error path
    sp.wire("anthropic")
    sp.wire_fault("status", code=500, times=3)
    with contextlib.suppress(Exception):  # a fully-failing provider must not break the log sweep
        runner.run_new(operator_client, approve=False)
    sp.wire_fault_clear()

    # (3) mock-app 5xx: worker-side failure handling logs
    sp.use("NEW")
    mock_api.set_fault("http_5xx", path_prefix="/app/", status=502)
    runner.cancel_live(operator_client, sqlx)
    runner.run_new(operator_client, approve=False)
    mock_api.clear_fault("http_5xx")

    # (4) startup/shutdown: stop and start the two long-lived engine processes
    stack.run("stop", "-t", "5", "browser-worker", "orchestrator", check=False, timeout=120)
    stack.run("start", "browser-worker", "orchestrator", check=False, timeout=120)
    stack.run("up", "-d", "--no-deps", "--wait", "browser-worker", "orchestrator", timeout=240, check=False)

    chans = [ContainerLogsChannel(stack, s) for s in LOG_SERVICES]
    assert_no_canary(chans, canaries)
    for ch in chans:
        blob = b"".join(ch.iter_bytes())
        for needle in _PW_DEBUG_NEEDLES:
            assert needle not in blob, f"{ch.name} carries Playwright debug marker {needle!r}"

    # the worker's resolved compose environment names no debug/trace plumbing (values not printed here:
    # `compose config` interpolates secrets, so only key NAMES are inspected)
    env_cfg = net.service_config("browser-worker").get("environment") or {}
    names = list(env_cfg) if isinstance(env_cfg, dict) else [str(e).split("=", 1)[0] for e in env_cfg]
    for banned in ("PWDEBUG", "DEBUG", "PLAYWRIGHT_DEBUG", "PLAYWRIGHT_TRACING", "BROWSERTACLE"):
        assert banned not in names, f"worker env carries {banned}"

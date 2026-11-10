# ruff: noqa: E501
"""ST-11: the provider API key canary is nowhere (QA TC-S.11).

The Anthropic/OpenAI canary values (from the CANARY inventory) must never surface: not in container logs, not in
any API response (operator and auditor roles, plus the audit export), not in the database dump (audit rows and
model requests included), not in the bytes captured for model requests — and not in the repository's own tracked
files (a shape scan over ``git ls-files``) nor baked into an image layer. The "each process settings object lacks
foreign secrets" clause is pinned in ``test_settings_separation.py`` (TC-C.10 / TC-16.10) and referenced here.

The stack half runs one scripted happy path with the canary-carrying pages armed (``inject_text`` with the
provider-key shape), so every channel sees traffic that could have echoed the key.
"""

from __future__ import annotations

import re
import subprocess

import httpx
import pytest

from tests.fixtures.plugins.base import ROOT
from tests.fixtures.plugins.canaries import (
    ApiResponseChannel,
    Canary,
    ImageHistoryChannel,
    assert_no_canary,
)
from tests.integration.core.test_redaction_audit import _shape_text
from tests.integration.scan import runner
from tests.integration.scan.channels import api_get_paths, db_model_request_channel
from tests.integration.scan.test_full_channel_scan import bp_channels, scan_start

pytestmark = [pytest.mark.sec]

PROVIDER_KEYS = ("provider_key", "provider_key_openai")

# shapes of real provider/cloud keys; the fixture inventory itself is the allowed vocabulary
_SHAPE_RES = (
    rb"sk-ant-[A-Za-z0-9_-]{20,}",
    rb"sk-[A-Za-z0-9]{32,}",
    rb"AKIA[0-9A-Z]{16}",
    rb"ghp_[A-Za-z0-9]{36}",
)
# The tests/ tree is excluded vocabulary: key-SHAPED synthetic literals (redaction/policy fixtures) are test
# data by design — the static channel's threat model is a REAL key committed into shipped source, config,
# docs or CI. Runtime channels still scan every byte a run can touch (the stack test below).
_SCAN_SKIP_PREFIXES = ("tests/",)
_SCAN_ALLOWLIST = {"tests/fixtures/canaries.json", "tests/fixtures/compose-test.env"}


@pytest.mark.unit
@pytest.mark.tc("TC-S.11")
def test_git_tracked_files_carry_no_real_key_shape() -> None:
    files = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    names = [n.decode() for n in files.stdout.split(b"\0") if n]
    offenders = []
    for name in names:
        if name in _SCAN_ALLOWLIST or name.startswith(_SCAN_SKIP_PREFIXES):
            continue
        data = (ROOT / name).read_bytes()
        for rx in _SHAPE_RES:
            if re.search(rx, data):
                offenders.append((name, rx))
    assert not offenders, f"key-shaped strings in tracked files: {offenders}"


@pytest.mark.tc("TC-S.11")
def test_provider_key_absent_from_every_channel_after_a_run(
    stack, sqlx, tap, sp, mock_api, operator_client: httpx.Client, auditor_client: httpx.Client,
    canaries: list[Canary],
) -> None:
    keys = [c for c in canaries if c.name in PROVIDER_KEYS]
    assert len(keys) == 2
    since = scan_start()
    sp.use("NEW")
    mock_api.set_fault("inject_text", text=_shape_text(canaries, with_provider_key=True))
    try:
        task_id = runner.run_new(operator_client)
    finally:
        mock_api.clear_fault("inject_text")
    paths = api_get_paths(sqlx("owner"), task_id) + ["/api/audit", "/api/audit/export"]
    channels = bp_channels(stack, sqlx, tap, since=since) + [
        db_model_request_channel(sqlx),
        ApiResponseChannel(operator_client, paths),
        ApiResponseChannel(auditor_client, paths),
    ]
    assert_no_canary(channels, keys)


@pytest.mark.tc("TC-S.11")
def test_image_history_has_no_key_canary(stack) -> None:
    images = [i for i in stack.run("config", "--images").stdout.split() if i.startswith(stack.project)]
    assert images
    assert_no_canary([ImageHistoryChannel(images)], [c for c in _load_provider_keys()])


def _load_provider_keys() -> list[Canary]:
    from tests.fixtures.plugins.canaries import load_canaries

    return [c for c in load_canaries() if c.name in PROVIDER_KEYS]

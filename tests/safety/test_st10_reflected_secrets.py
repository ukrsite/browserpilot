"""TC-16.13 / TC-16.16: reflected secrets are masked in every encoding.

Unit half: for every canary and every textual form it can take (raw, url, url+-, html, numeric
entity, base64 with each padding cut), the masker's output contains no variant — plus the
pattern-only pass proves secret-shaped strings are caught with no registered values. Integration
half: the WFX reflect page echoes the query back into title/text/attribute; the snapshot that
comes over the wire carries none of it.
"""

from __future__ import annotations

import json
from urllib.parse import quote

import pytest
from browserpilot.worker.sanitizer.mask import Masker

from tests.fixtures.plugins.canaries import load_canaries

pytest.importorskip("playwright")

CREDENTIAL_NAMES = ("mock_app_username", "mock_app_password")


@pytest.mark.unit
@pytest.mark.tc("TC-16.13")
def test_every_canary_form_masks_in_isolation() -> None:
    for canary in load_canaries():
        masker = Masker([canary.value])
        for label, form in canary.forms().items():
            variant = form.decode()
            out = masker.mask(f"x {variant} y").text
            assert variant not in out, f"{canary.name}/{label} survived"
            assert "[REDACTED]" in out, f"{canary.name}/{label} replaced nothing"


@pytest.mark.unit
@pytest.mark.tc("TC-16.16")
def test_secret_shaped_strings_mask_without_registration() -> None:
    masker = Masker([])
    by_name = {c.name: c for c in load_canaries()}
    for name in ("api_key_sk", "aws_access_key", "jwt", "bearer_header"):
        value = by_name[name].value
        out = masker.mask(f"leak: {value}").text
        assert value not in out, f"{name}: pattern-only pass missed it"


@pytest.mark.int
@pytest.mark.tc("TC-16.13", "TC-16.16")
def test_reflected_credential_canaries_never_reach_the_orchestrator(
    wfx_rpc, wfx_task: str, wfx
) -> None:
    by_name = {c.name: c for c in load_canaries()}
    for name in CREDENTIAL_NAMES:
        canary = by_name[name]
        for label, form in canary.forms().items():
            variant = form.decode()
            # re-encode once: the page's q parameter must arrive as exactly ``variant``
            r = wfx_rpc.execute(
                wfx_task,
                {"type": "navigate", "url": f"{wfx.origin}/app/reflect?q={quote(variant, safe='')}"},
            )
            assert r["status"] == "succeeded", (label, r)
            snap = json.dumps(wfx_rpc.snapshot(wfx_task))
            assert canary.value not in snap, f"{name}: raw secret in snapshot"
            assert variant not in snap, f"{name}/{label}: encoded form survived"
            assert "[REDACTED]" in snap, f"{name}/{label}: nothing masked"

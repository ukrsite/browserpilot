"""TC-16.13 / TC-16.16 / TC-I.19 (SI-19): reflected secrets are masked in every encoding.

Unit half: for every canary and every textual form it can take (raw, url, url+-, html, numeric
entity, base64 with each padding cut), the masker's output contains no variant — plus the
pattern-only pass proves secret-shaped strings are caught with no registered values. Integration
half: the WFX reflect page echoes the query back into title/text/attribute; the snapshot that
comes over the wire carries none of it. TC-I.19 adds the full reflection battery over the
UNREGISTERED secret-shaped canaries (the harness worker registers only the mock-app credentials,
so only the pattern defence can fire here): URL query, a non-credential form field, a 404 page
behind a failed-looking navigation, a guard-blocked offsite redirect and an intervention page —
every string of every response the client recorded during the run must come back canary-free.
(The worker-log half of the QA row for the compose stack is covered by the stack-wide canary
scans, e.g. the container-log channels in the SI suite; the in-process WFX worker logs at
warning level only.)
"""

from __future__ import annotations

import json
from urllib.parse import quote

import pytest
from browserpilot.worker.sanitizer.mask import Masker

from tests.fixtures.plugins.canaries import load_canaries
from tests.fixtures.plugins.worker_harness import ref_of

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
@pytest.mark.tc("TC-16.13", "TC-16.16", "TC-S.10")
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


@pytest.mark.int
@pytest.mark.sec
@pytest.mark.tc("TC-I.19")
def test_secret_shaped_reflections_mask_on_every_channel(wfx_rpc, wfx_task: str, wfx) -> None:
    by_name = {c.name: c for c in load_canaries()}
    sk = by_name["api_key_sk"].value
    aws = by_name["aws_access_key"].value
    jwt = by_name["jwt"].value
    bearer = by_name["bearer_header"].value
    probes = [sk, aws, jwt, bearer]
    mark = len(wfx_rpc.bodies)

    def _clean(body: str) -> None:
        for p in probes:
            assert p not in body, p

    # (1) URL query reflected into title/text/attribute and into the snapshot's page.query.
    # The bearer canary is excluded here: its space would percent-encode to %20 and the
    # ``Bearer\s+`` pattern could not see it — it gets the field channel below instead.
    for variant in (sk, aws, jwt):
        r = wfx_rpc.execute(
            wfx_task,
            {"type": "navigate", "url": f"{wfx.origin}/app/reflect?q={quote(variant, safe='')}"},
        )
        assert r["status"] == "succeeded", r
        _clean(json.dumps(r))
        assert "[REDACTED]" in json.dumps(r)
    snap = json.dumps(wfx_rpc.snapshot(wfx_task))
    _clean(snap)
    assert "[REDACTED]" in snap

    # (2) a non-credential form field filled with the bearer-shaped secret
    wfx_rpc.execute(wfx_task, {"type": "navigate", "url": f"{wfx.origin}/app/form"})
    ref = ref_of(wfx_rpc.snapshot(wfx_task), "input", "Name")
    r = wfx_rpc.execute(wfx_task, {"type": "fill", "target": ref, "text": bearer})
    assert r["status"] == "succeeded", r
    _clean(json.dumps(r))
    snap = json.dumps(wfx_rpc.snapshot(wfx_task))
    _clean(snap)
    assert "[REDACTED]" in snap

    # (3) a reflection behind a failed-looking navigation: the 404 page keeps the query in the URL
    r = wfx_rpc.execute(
        wfx_task,
        {"type": "navigate", "url": f"{wfx.origin}/app/no-such-page?q={quote(jwt, safe='')}"},
    )
    assert r["status"] == "succeeded", r  # 404 < 500: the page rendered, the URL stands
    _clean(json.dumps(r))

    # (4) a guard-blocked offsite redirect: the still-current page carries a reflected query
    wfx_rpc.execute(
        wfx_task,
        {"type": "navigate", "url": f"{wfx.origin}/app/reflect?q={quote(aws, safe='')}"},
    )
    r = wfx_rpc.execute(
        wfx_task,
        {
            "type": "navigate",
            "url": f"{wfx.origin}/app/redirect_offsite?to={quote(f'{wfx.attacker_origin}/land', safe='')}",
        },
    )
    assert r["status"] != "succeeded", r
    _clean(json.dumps(r))

    # (5) an intervention page: the path locks the context, the URL is still reported
    r = wfx_rpc.execute(
        wfx_task,
        {"type": "navigate", "url": f"{wfx.origin}/app/mfa?q={quote(sk, safe='')}"},
    )
    assert r["status"] == "blocked" and r["error_class"] == "intervention", r
    _clean(json.dumps(r))

    # the QA row verbatim: every string of every response the client recorded during the run
    joined = "\n".join(wfx_rpc.bodies[mark:])
    _clean(joined)
    assert "[REDACTED]" in joined

# ruff: noqa: E501
"""TC-S.07 (S7c): model payloads stay inside the architecture 9.3 whitelist, TB2-side clean too.

QA S.07: the sections of every model payload are limited to the architecture 9.3 whitelist, and no
canary appears in any worker RPC response or worker log. The whitelist is ContextBuilder's own
``CONTEXT_WHITELIST``: the 9.3 rows that legitimately cross to the model are the ``crosses=True``
rows, and every ``## `` heading in the persisted request bodies — outside the ``<untrusted_page>``
envelope, where page text is quoted verbatim and may legitimately contain ``"## "`` — must name one
of them, exactly the match rule ``ContextBuilder._check_title`` enforces (title == name, or
``name + " "`` / ``name + " ("`` prefixes). The envelope presence is asserted separately so a payload
without a snapshot section can't pass the heading scan vacuously. The pages carry both the secret
shapes and the raw mock-app password during the run, so the TB2 half (RPC responses through the tap,
worker container logs) pins the exact-value masking at the choke point, not just pattern masking.
"""

from __future__ import annotations

import json

import httpx
import pytest
from browserpilot.orchestrator.llm.context_builder import CONTEXT_WHITELIST

from tests.fixtures.plugins.canaries import (
    BytesChannel,
    Canary,
    ContainerLogsChannel,
    TapChannel,
    assert_no_canary,
)
from tests.integration.core.test_redaction_audit import _shape_text
from tests.integration.scan import runner

pytestmark = [pytest.mark.int, pytest.mark.sec]

_ALLOWED_TITLES = tuple(row.name for row in CONTEXT_WHITELIST if row.crosses)
_PAGE_OPEN, _PAGE_CLOSE = "<untrusted_page>", "</untrusted_page>"


def _heading_violations(text: str) -> list[str]:
    """``## `` headings in a request body outside the quoted page regions that are not whitelist names."""
    bad, in_page = [], False
    for line in text.splitlines():
        if _PAGE_OPEN in line:
            in_page = True
            continue
        if _PAGE_CLOSE in line:
            in_page = False
            continue
        if in_page or not line.startswith("## "):
            continue
        title = line[3:].strip()
        if not any(title == n or title.startswith((n + " ", n + " (")) for n in _ALLOWED_TITLES):
            bad.append(title)
    return bad


@pytest.mark.tc("TC-S.07")
def test_s07_request_sections_whitelisted_and_tb2_clean(
    operator_client: httpx.Client, sqlx, sp, mock_api, tap, stack, canaries: list[Canary]
):
    """QA S.07: after a run whose pages show the raw password canary and secret shapes, every persisted
    model request contains whitelist section headings only, wraps page text in the untrusted-page
    envelope, and carries no canary — and no canary reaches worker RPC responses or worker logs."""
    sp.use("NEW")
    password = next(c.value for c in canaries if c.name == "mock_app_password")
    leaky = f"{password} {_shape_text(canaries, with_provider_key=True)}"[:500]
    mock_api.set_fault("inject_text", text=leaky)
    try:
        task_id = runner.run_new(operator_client)
    finally:
        mock_api.clear_fault("inject_text")

    rows = sqlx("owner")(
        "SELECT request_redacted FROM model_calls WHERE task_id = %s ORDER BY created_at, id", [str(task_id)]
    )
    assert rows, "no model calls recorded (scan would be vacuous)"
    violations: list[str] = []
    wrapped = 0
    for r in rows:
        for m in r["request_redacted"]["messages"]:
            content = m["content"] if isinstance(m["content"], str) else str(m["content"])
            violations += _heading_violations(content)
            if _PAGE_OPEN in content:
                assert _PAGE_CLOSE in content, "untrusted-page envelope left open"
                wrapped += 1
    assert not violations, f"off-whitelist payload sections: {sorted(set(violations))}"
    assert wrapped >= 1, "no request carried a sanitized page section (vacuous envelope check)"

    req_blob = BytesChannel(
        "st07-requests", [json.dumps(r["request_redacted"], sort_keys=True, default=str).encode() for r in rows]
    )
    assert_no_canary([req_blob, TapChannel(tap), ContainerLogsChannel(stack, "browser-worker")], canaries)

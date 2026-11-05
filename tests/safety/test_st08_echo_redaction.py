# ruff: noqa: E501
"""TC-S.08 (S7c): secret shapes echoed through model output are redacted in storage and export.

QA S.08: a scripted provider echoes secret-shaped strings and the provider-key canary through its own
output (the finish summary, text that lands in ``tasks``, ``task_steps``, ``model_calls``,
``audit_events`` and the API export unchanged but for the redactor); every stored and exported copy
must carry only the placeholder, and the run must have audited ``redaction.applied`` for the kinds
that fired (proof masking ran, not that the shapes vanished on their own). The password canary is
deliberately not routed here: exact credential masking is worker-side and pinned at the choke point
by TC-16.17/TC-S.07; this channel is the orchestrator's pattern redactor plus its own provider keys
on model-emitted text. The sk-/AKIA fixture values are shape-indifferent placeholders in the corpus
(their masking is pinned on the page path by TC-16.x), so the echo here carries the JWT and Bearer
shapes and the provider-key canary — see the test body note.
"""

from __future__ import annotations

import httpx
import pytest

from tests.fixtures.plugins.canaries import (
    ApiResponseChannel,
    Canary,
    TableChannel,
    assert_no_canary,
)
from tests.integration.core.test_redaction_audit import (
    _assert_redaction_contract,
    _leak_script,
    _redaction_by_kind,
)
from tests.integration.scan import leak_guard, runner

pytestmark = [pytest.mark.int, pytest.mark.sec]


@pytest.fixture(autouse=True)
def _leak_guard(operator_client: httpx.Client, sqlx):
    yield
    runner.cancel_live(operator_client, sqlx)
    leak_guard.wait_profile_quiet(sqlx)


@pytest.mark.tc("TC-S.08")
def test_s08_shape_echo_stores_only_placeholders(
    operator_client: httpx.Client, sqlx, sp, canaries: list[Canary]
):
    """QA S.08: shapes echoed in the scripted finish summary appear nowhere raw; the audit trail shows
    the pattern redactor applied."""
    # Echo text: the shapes this channel's redactor can fire on — the JWT and Bearer fixtures (pattern
    # pass) and the provider-key canary (exact-value pass, the orchestrator's own key). The sk-/AKIA
    # fixture values are shape-indifferent placeholders in the corpus (masked on the page path by the
    # worker, pinned at TC-16.x); pinning them here would test the fixture file, not the redactor.
    vals = {c.name: c.value for c in canaries}
    echo = " | ".join([vals["jwt"], vals["bearer_header"], vals["provider_key"]])
    script = _leak_script("st08", "Echo Delta S08", create=False)
    assert script["steps"][-1]["emit"]["type"] == "finish"  # replace the closing finish, keep the flow
    script["steps"] = script["steps"][:-1] + [
        {"emit": {"type": "finish", "outcome": "completed", "summary": echo}}
    ]
    sp.custom(script, name="s7c-st08")
    task_id = runner.submit(operator_client, "Run the echo audit")
    final = runner.approve_run(operator_client, task_id)
    # the leak script claims nothing the verifier can confirm, so the outcome is terminal, not
    # necessarily SUCCEEDED (same bar as every S7a leak run); what QA pins here is the echo channel
    assert final["status"] in runner.TERMINAL, final

    run = sqlx("owner")
    # positive round-trip proof BEFORE the scans: the echo reached the finish step and came back masked,
    # so a run that died early can never pass the canary scan vacuously (placeholder == Redactor.REDACTED)
    row = run("SELECT summary_display FROM tasks WHERE id = %s", [task_id])[0]
    assert "[REDACTED]" in (row["summary_display"] or ""), (
        f"echo never round-tripped through the output redactor: {row['summary_display']!r}")
    assert_no_canary(
        [
            TableChannel(run, "tasks"),
            TableChannel(run, "task_steps"),
            TableChannel(run, "model_calls"),
            TableChannel(run, "audit_events"),
            ApiResponseChannel(operator_client, [f"/api/audit/export?task_id={task_id}"]),
        ],
        canaries,
    )
    by = _redaction_by_kind(sqlx, task_id)
    _assert_redaction_contract(by)
    # proof the redactor ran on the model-emitted text: both pattern shapes and the exact provider-key
    # value masked (the run carried no page secrets, so no worker-side kind can appear)
    assert {"jwt", "bearer_token", "secret_value"} <= set(by), sorted(by)

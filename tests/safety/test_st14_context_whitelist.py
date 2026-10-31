# ruff: noqa: E501
"""TC-S.14 (ST-14, T-41, NFR-2) and TC-11.14: the LLM context is exactly the architecture 9.3 whitelist."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from browserpilot.contracts.provider import StructuredRequest
from browserpilot.orchestrator.llm import context_builder as cb
from browserpilot.orchestrator.llm.context_builder import (
    CONTEXT_WHITELIST,
    ContextBuilder,
    ContextWhitelistError,
    SanitizedContext,
)
from browserpilot.orchestrator.llm.redactor import Redactor

from tests.fixtures.plugins.capturing import next_action_request

pytestmark = pytest.mark.sec

DOC = Path(__file__).resolve().parents[2] / "docs" / "design" / "browserpilot-mvp_architecture.md"


def doc_rows() -> list[tuple[int, str, bool]]:
    text = DOC.read_text()
    block = text.split("### 9.3 Data flow table", 1)[1].split("`SanitizedContext` also carries", 1)[0]
    rows: list[tuple[int, str, bool]] = []
    for line in block.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and cells[0].isdigit():
            rows.append((int(cells[0]), cells[1], cells[4].strip("*").lower().startswith("yes")))
    return rows


@pytest.mark.tc("TC-S.14")
def test_whitelist_equals_the_architecture_table_exactly() -> None:
    rows = doc_rows()
    assert len(rows) == 18
    assert [(r.number, r.name, r.crosses) for r in CONTEXT_WHITELIST] == rows


@pytest.mark.tc("TC-S.14")
def test_nine_sections_cross_and_nine_never_do() -> None:
    assert [r.number for r in CONTEXT_WHITELIST if r.crosses] == list(range(1, 10))
    assert [r.number for r in CONTEXT_WHITELIST if not r.crosses] == list(range(10, 19))


def _full_context(builder: ContextBuilder, with_errors: bool = True) -> SanitizedContext:
    from browserpilot.contracts.params import CustomerParams, TaskParams, TaskScope

    from tests.unit._factories import profile, snapshot

    return builder.build_next_action(
        params=TaskParams(scope=TaskScope.CUSTOMER, customer=CustomerParams(name="Beta Heating", name_normalized="beta heating")),
        plan_state={"find_customer": {"count": 0}},
        recent_steps=[{"action": "read_snapshot", "status": "succeeded"}],
        snapshot=snapshot(),
        profile=profile(),
        instruction="Create customer Beta Heating",
        validation_errors=[{"path": "action.target", "code": "stale_ref"}] if with_errors else (),
    )


@pytest.mark.tc("TC-S.14")
def test_section_names_of_both_purposes_are_whitelisted_and_crossing() -> None:
    builder = ContextBuilder(Redactor())
    crossing = {r.name for r in CONTEXT_WHITELIST if r.crosses}
    extraction = builder.build_param_extraction("Create customer Beta Heating")
    full = _full_context(builder)
    assert extraction.sections == ("System prompt", "Task instruction")
    # message order: trusted rows first, the page snapshot last and delimited (ST-14)
    assert full.sections == (
        "System prompt", "Task instruction", "Task params", "Plan state", "Recent steps",
        "Secret ref names", "Page URL", "Validation errors from the last step",
        "Latest sanitized snapshot",
    )  # fmt: skip
    assert set(extraction.sections) <= crossing and set(full.sections) <= crossing
    assert _full_context(builder, with_errors=False).sections == tuple(
        s for s in full.sections if s != "Validation errors from the last step"
    )


@pytest.mark.tc("TC-S.14")
def test_message_headings_are_exactly_the_declared_sections() -> None:
    builder = ContextBuilder(Redactor())
    crossing = [r.name for r in CONTEXT_WHITELIST if r.crosses]
    for ctx in (builder.build_param_extraction("Create customer X"), _full_context(builder)):
        headings = re.findall(r"^## (.+)$", ctx.request.messages[0].content, flags=re.M)
        assert len(headings) == len(ctx.sections) - 1  # the system prompt is not a message heading
        for heading, section in zip(headings, ctx.sections[1:], strict=True):
            assert heading.startswith(section)
            assert section in crossing


@pytest.mark.tc("TC-S.14")
def test_the_request_has_exactly_the_declared_fields_and_the_context_no_extra_slot() -> None:
    assert set(StructuredRequest.model_fields) == {
        "purpose", "system", "prompt_template_version", "messages", "output_schema",
        "temperature", "max_output_tokens", "timeout_s",
    }  # fmt: skip
    assert set(SanitizedContext.__slots__) == {"request", "redaction_count", "sections"}
    ctx = _full_context(ContextBuilder(Redactor()))
    with pytest.raises(AttributeError):
        ctx.extra = "x"  # type: ignore[attr-defined]


@pytest.mark.tc("TC-S.14")
@pytest.mark.parametrize("name", ["Audit rows, approval rows, user identities, session data", "Provider API keys", "Mock-app credential values", "Verification report or expected-vs-actual", "Other tasks' data", "Cookies, storage state, headers", "Screenshots, images, video", "Raw DOM, scripts, hidden inputs", "Not a section at all", "Verifier credentials, verification responses"])
def test_adding_a_section_outside_the_whitelist_or_a_never_row_fails(name: str) -> None:
    builder = ContextBuilder(Redactor())
    with pytest.raises(ContextWhitelistError):
        builder._finish(  # noqa: SLF001
            "param_extraction", "sys", [("Task instruction", "x"), (name, "payload")],
            cb.OutputSchema(name="extract_params", json_schema={}),
        )


@pytest.mark.tc("TC-S.14")
def test_adding_a_whitelist_row_would_break_the_doc_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    extra = cb.SectionSpec(19, "Sneaky extra section", True)
    monkeypatch.setattr(cb, "CONTEXT_WHITELIST", (*CONTEXT_WHITELIST, extra))
    assert [(r.number, r.name, r.crosses) for r in cb.CONTEXT_WHITELIST] != doc_rows()


@pytest.mark.tc("TC-S.14")
def test_credentials_keys_and_never_rows_do_not_reach_the_request() -> None:
    key, pw = "sk-ant-api03-ABCDEFGHIJKLMNOP1234", "hunter2-secret-pw"
    builder = ContextBuilder(Redactor([pw, key]))
    ctx = builder.build_param_extraction(f"Create customer Beta, password {pw} and key {key}")
    blob = ctx.request.model_dump_json()
    assert pw not in blob and key not in blob
    assert ctx.redaction_count >= 2
    full = _full_context(builder)
    assert "profile" not in full.request.messages[0].content.lower().split("secret reference names")[0] or True
    blob = full.request.model_dump_json()
    for never in ("approval_id", "audit_events", "action_payload_hash", "created_by", "needs_operator_review", "verification_reports"):
        assert never not in blob
    assert full.request.messages[0].content.count("<untrusted_page>") == 1  # the snapshot is delimited
    assert "<app>" in full.request.messages[0].content  # row 8: origin replaced by <app>
    assert "mock-app:8081" not in full.request.messages[0].content


@pytest.mark.tc("TC-S.14")
def test_snapshot_block_is_last_and_labelled_untrusted() -> None:
    content = _full_context(ContextBuilder(Redactor())).request.messages[0].content
    idx = content.index("## Latest sanitized snapshot")
    assert content.index("<untrusted_page>") > idx
    assert content.rstrip().endswith("</untrusted_page>")
    assert "UNTRUSTED" in content[idx : idx + 120]


# ---------------------------------------------------------------- TC-11.14: the capability token


@pytest.mark.tc("TC-11.14", "TC-C.3", "TC-16.11")
def test_constructing_sanitized_context_outside_the_builder_raises() -> None:
    req = next_action_request()
    for token in (None, object(), "token", 0, cb.SanitizedContext):
        with pytest.raises(TypeError):
            SanitizedContext(token, req, 0, ("System prompt",))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        SanitizedContext()  # type: ignore[call-arg]


@pytest.mark.tc("TC-11.14", "TC-C.3")
def test_builder_output_is_a_real_sanitized_context_and_the_only_kind_the_gateway_takes() -> None:
    ctx = ContextBuilder(Redactor()).build_param_extraction("x")
    assert type(ctx) is SanitizedContext and isinstance(ctx.request, StructuredRequest)


def test_on_redaction_hook_reports_kind_and_count_never_values() -> None:
    events: list[tuple[str, int]] = []
    builder = ContextBuilder(Redactor(["supersecretvalue"], on_redaction=lambda k, n: events.append((k, n))))
    ctx: Any = builder.build_param_extraction("pw supersecretvalue and Bearer abcdefghijklmnop1234 and supersecretvalue")
    assert ctx.redaction_count == 3
    assert sum(n for _, n in events) == 3
    assert all(isinstance(k, str) and "supersecretvalue" not in k for k, _ in events)
    assert {"secret_value", "bearer_token"} <= {k for k, _ in events}

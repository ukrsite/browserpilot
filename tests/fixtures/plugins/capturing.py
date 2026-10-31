"""HTTPX / CAP fixtures for provider tests: request builders, wire taps, recorded wire fixtures.

``Tap`` records every outgoing HTTP request an adapter makes (URL, headers, exact body bytes), so a
test asserts on the real wire, not on the adapter's own idea of it. Fixtures are plain factories so
they can also be imported directly (``tests.fixtures.plugins.capturing``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from browserpilot.contracts.params import CustomerParams, TaskParams, TaskScope
from browserpilot.contracts.provider import StructuredRequest
from browserpilot.orchestrator.llm.context_builder import ContextBuilder
from browserpilot.orchestrator.llm.redactor import Redactor

ROOT = Path(__file__).resolve().parents[3]
WIRE_DIR = ROOT / "tests" / "fixtures" / "wire"

Handler = Callable[[httpx.Request], httpx.Response]


@dataclass
class Tap:
    """Everything the adapters sent over HTTP."""

    requests: list[httpx.Request] = field(default_factory=list)

    @property
    def bodies(self) -> list[bytes]:
        return [r.content for r in self.requests]

    @property
    def calls(self) -> int:
        return len(self.requests)

    def json_bodies(self) -> list[dict[str, Any]]:
        return [json.loads(b) for b in self.bodies]


def tapped_client(handler: Handler) -> tuple[httpx.AsyncClient, Tap]:
    tap = Tap()

    def recording(request: httpx.Request) -> httpx.Response:
        tap.requests.append(request)
        return handler(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(recording)), tap


def response_from_fixture(doc: dict[str, Any]) -> httpx.Response:
    http = doc["http"]
    return httpx.Response(
        http["status"],
        json=http["body"],
        headers={"content-type": "application/json", **http.get("headers", {})},
    )


def load_fixtures(kind: str | None = None) -> list[dict[str, Any]]:
    paths = sorted((WIRE_DIR / kind).glob("*.json")) if kind else sorted(WIRE_DIR.rglob("*.json"))
    return [json.loads(p.read_text(encoding="utf-8")) | {"_path": str(p)} for p in paths]


def next_action_request(**kw: Any) -> StructuredRequest:
    from tests.unit._factories import profile, snapshot

    params = TaskParams(
        scope=TaskScope.CUSTOMER,
        customer=CustomerParams(name="Beta Heating", name_normalized="beta heating"),
    )
    ctx = ContextBuilder(Redactor()).build_next_action(
        params=params,
        plan_state={"find_customer": {"count": 0}},
        recent_steps=[],
        snapshot=snapshot(),
        profile=profile(),
        instruction="Create customer Beta Heating",
    )
    return ctx.request.model_copy(update=kw) if kw else ctx.request


def extraction_request(**kw: Any) -> StructuredRequest:
    ctx = ContextBuilder(Redactor()).build_param_extraction("Create customer Beta Heating")
    return ctx.request.model_copy(update=kw) if kw else ctx.request


@pytest.fixture
def make_request() -> Callable[..., StructuredRequest]:
    def _make(purpose: str = "next_action", **kw: Any) -> StructuredRequest:
        return next_action_request(**kw) if purpose == "next_action" else extraction_request(**kw)

    return _make


@pytest.fixture
def wire_fixtures() -> Callable[[str | None], list[dict[str, Any]]]:
    return load_fixtures

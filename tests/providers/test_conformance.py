"""TC-P.25: one conformance suite, identical assertions for every adapter."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.providers import conformance

pytestmark = pytest.mark.con


@pytest.mark.tc("TC-P.25")
@pytest.mark.parametrize("kind", conformance.KINDS)
@pytest.mark.parametrize("check", conformance.CHECKS, ids=lambda c: c.__name__)
async def test_conformance(kind: str, check: Callable[[str], Any]) -> None:
    await check(kind)


@pytest.mark.tc("TC-P.25")
def test_suite_covers_all_four_provider_shapes() -> None:
    assert conformance.KINDS == ["scripted", "anthropic", "openai_tools", "openai_json_schema"]
    assert len(conformance.CHECKS) >= 9

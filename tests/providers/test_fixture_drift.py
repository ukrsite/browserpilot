"""TC-P.11: recorded wire fixtures vs the installed SDKs (drift detector)."""

from __future__ import annotations

from importlib import metadata

import pytest

from tests.fixtures.plugins.capturing import load_fixtures

pytestmark = pytest.mark.con

SHAPES = {"anthropic": "messages.v1", "openai": "chat.completions.v1"}


def drift_problems(fixtures: list[dict[str, object]], installed: dict[str, str]) -> list[str]:
    problems: list[str] = []
    for fx in fixtures:
        meta = fx["_meta"]
        assert isinstance(meta, dict)
        sdk = str(meta["sdk"])
        major = int(installed[sdk].split(".")[0])
        if meta["sdk_major"] != major:
            problems.append(
                f"{fx['_path']}: recorded with {sdk} major {meta['sdk_major']} but {sdk} {installed[sdk]} is installed; "
                f"re-record tests/fixtures/wire/{sdk}/ and review the adapter"
            )
        if meta["shape"] != SHAPES[sdk]:
            problems.append(f"{fx['_path']}: unknown wire shape marker {meta['shape']!r}")
    return problems


@pytest.mark.tc("TC-P.11")
def test_fixture_markers_match_the_installed_sdks() -> None:
    installed = {"anthropic": metadata.version("anthropic"), "openai": metadata.version("openai")}
    fixtures = load_fixtures()
    assert len(fixtures) >= 20
    assert drift_problems(fixtures, installed) == []


@pytest.mark.tc("TC-P.11")
def test_the_drift_detector_fails_with_a_clear_message_on_a_sdk_change() -> None:
    fixtures = load_fixtures("anthropic")
    problems = drift_problems(fixtures, {"anthropic": "99.0.0", "openai": "3.0.0"})
    assert len(problems) == len(fixtures)
    assert "re-record tests/fixtures/wire/anthropic/" in problems[0]
    assert "major 2" in problems[0] and "99.0.0" in problems[0]


@pytest.mark.tc("TC-P.11")
def test_the_drift_detector_flags_a_changed_recorded_shape() -> None:
    fixtures = [dict(fx, _meta={**fx["_meta"], "shape": "messages.v2"}) for fx in load_fixtures("anthropic")]
    problems = drift_problems(fixtures, {"anthropic": metadata.version("anthropic"), "openai": "3.0.0"})
    assert problems and "unknown wire shape marker" in problems[0]


@pytest.mark.tc("TC-P.11")
def test_every_fixture_documents_an_expectation() -> None:
    for fx in load_fixtures():
        assert ("expect" in fx) != ("expect_error" in fx), fx["_path"]
        assert fx["purpose"] in {"next_action", "param_extraction"}
        assert fx["http"]["status"] == 200

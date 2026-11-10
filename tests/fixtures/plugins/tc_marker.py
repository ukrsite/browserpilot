"""Marker registration and TC recording plugin (plan S1, "TC tooling").

* ``pytest_configure`` registers every marker, so no slice edits pyproject.toml for markers.
* ``@pytest.mark.tc("TC-2.1", ...)`` becomes ``("tc", "<id>")`` tuples appended directly to
  ``item.user_properties`` (never the ``record_property`` fixture, which warns under xunit2),
  so each id becomes a JUnit ``tc`` property.
* ``soft_budget`` is the non-blocking budget helper (TC-N.4, N.5, N.6, N.13).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

MARKERS = {
    "unit": "pure unit test, no external services",
    "db": "needs a PostgreSQL database",
    "con": "contract / import-boundary test",
    "int": "integration test against the compose stack",
    "e2e": "end-to-end test through the full stack",
    "ui": "browser UI test",
    "sec": "security / safety test",
    "flt": "fault-injection test",
    "allows_decoy": "test may legitimately touch decoy pages",
    "tc": "QA test case ids covered: @pytest.mark.tc('TC-x.y', ...)",
}

_state: dict[str, object] = {"item": None, "rootpath": Path.cwd()}


def pytest_configure(config: pytest.Config) -> None:
    for name, doc in MARKERS.items():
        config.addinivalue_line("markers", f"{name}: {doc}")
    _state["rootpath"] = Path(str(config.rootpath))


def _tc_ids(item: pytest.Item) -> list[str]:
    ids: list[str] = []
    for mark in item.iter_markers(name="tc"):
        for arg in mark.args:
            for tc in (arg if isinstance(arg, (list, tuple)) else [arg]):
                if str(tc) not in ids:
                    ids.append(str(tc))
    return ids


def pytest_itemcollected(item: pytest.Item) -> None:
    existing = {v for k, v in item.user_properties if k == "tc"}
    for tc in _tc_ids(item):
        if tc not in existing:
            item.user_properties.append(("tc", tc))


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    _state["item"] = item


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item: pytest.Item) -> None:
    _state["item"] = None


def soft_budget(tc: str, name: str, measured: float, limit: float) -> bool:
    """Never fails the test. Every call records a ``budget`` result property on the running
    test (S9's gate report lists all G-20 budget results, within budget or not); a breach
    (measured > limit) additionally records ``budget_breach`` and appends to
    reports/budget-warnings.json. Returns True when within budget."""
    within = measured <= limit
    item = _state["item"]
    if item is not None:
        item.user_properties.append(  # type: ignore[attr-defined]
            ("budget", f"tc={tc} name={name} measured={measured} limit={limit} within={'true' if within else 'false'}")
        )
        if not within:
            item.user_properties.append(  # type: ignore[attr-defined]
                ("budget_breach", f"tc={tc} name={name} measured={measured} limit={limit}")
            )
    if within:
        return True
    path = Path(str(_state["rootpath"])) / "reports" / "budget-warnings.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.loads(path.read_text()) if path.exists() else []
        data.append({"tc": tc, "name": name, "measured": measured, "limit": limit})
        path.write_text(json.dumps(data, indent=2))
    except (OSError, ValueError):
        pass  # warnings are best effort and must never fail a test
    return False

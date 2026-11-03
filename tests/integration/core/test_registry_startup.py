# ruff: noqa: E501
"""TC-P.19 (D-11 arrival, plan S7a line 460): ``BP_ORCH_OPENAI_STRUCTURED_MODE=json_object`` is refused at
process start.

The registry contract (UC-11-A2, FR-8): only ``tools`` and ``json_schema`` are valid structured modes;
``json_object`` would send unstructured JSON, so it must fail at provider construction — which runs once at
orchestrator startup before the app binds a port — and therefore never reaches ``/ready`` at all (a process
with a bad mode exits non-zero; nothing can be ready). The substance mirrors the provider unit suites; this
module is the single tagged owner.
"""

from __future__ import annotations

import pytest
from browserpilot.orchestrator.settings import OrchestratorSettings
from browserpilot.providers.registry import ProviderConfigError, create_provider

pytestmark = [pytest.mark.unit, pytest.mark.tc("TC-P.19")]

_BASE_ENV = {
    "BP_ORCH_DATABASE_URL": "postgresql://x/y",
    "BP_ORCH_PROVIDER": "openai_compatible",
    "BP_ORCH_MODEL": "gpt-test",
    "BP_ORCH_OPENAI_API_KEY": "sk-test-synthetic",  # synthetic; never sent anywhere in this test
    "BP_ORCH_OPENAI_BASE_URL": "http://wire-mock:8090/v1",
}


def _settings(mode: str) -> OrchestratorSettings:
    return OrchestratorSettings.from_env({**_BASE_ENV, "BP_ORCH_OPENAI_STRUCTURED_MODE": mode})


def test_json_object_mode_is_refused_at_provider_construction() -> None:
    s = _settings("json_object")
    with pytest.raises(ProviderConfigError, match="json_object is refused"):
        create_provider(s.provider, s.provider_config)


def test_supported_modes_construct() -> None:
    for mode in ("tools", "json_schema"):
        s = _settings(mode)
        p = create_provider(s.provider, s.provider_config)
        assert p.name == "openai_compatible"


def test_unknown_provider_names_refused() -> None:
    from browserpilot.providers.registry import UnknownProviderError

    with pytest.raises(UnknownProviderError):
        create_provider("openai", {})

# ruff: noqa: E501
import pytest
from browserpilot.contracts.provider import StructuredRequest
from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.contracts.worker_rpc import (
    DescribeSubmitResponse,
    ExecuteRequest,
    ExecutionResult,
    FindRecordsRequest,
)
from browserpilot.profiles.loader import (
    ProfileError,
    parse_host_allowlist,
    parse_profiles,
    profile_config_sha256,
)

from ._factories import ROOT, profile, snapshot

pytestmark = pytest.mark.unit
YAML = (ROOT / "config" / "profiles.yaml").read_text()


def test_real_profile_loads() -> None:
    p = profile()
    assert p.origin == "http://mock-app:8081"
    assert p.allowed_path_prefixes == ["/app/"]
    assert p.record_forms["/app/customers/new"] == "customer"
    assert p.customer_search is not None
    assert len(profile_config_sha256(p)) == 64


def test_ssrf_guard_host_must_be_in_allowlist() -> None:
    with pytest.raises(ProfileError):
        parse_profiles(YAML, {"localhost"})
    with pytest.raises(ProfileError):
        parse_profiles(YAML.replace("http://mock-app:8081", "http://evil.example"), {"mock-app"})
    assert parse_host_allowlist(" Mock-App, localhost ,") == {"mock-app", "localhost"}


@pytest.mark.parametrize(
    "origin",
    ["ftp://mock-app:8081", "http://u:p@mock-app:8081", "http://mock-app:8081/app", "mock-app"],
)
def test_ssrf_guard_bad_origins(origin: str) -> None:
    with pytest.raises(ProfileError):
        parse_profiles(YAML.replace("http://mock-app:8081", origin), {"mock-app"})


def test_loader_rejects_bad_structure() -> None:
    for text in [
        "",
        "- a",
        "profiles: []",
        "profiles: {mock_business_app: 3}",
        "profiles: {}\nx: 1",
        ": : :",
    ]:
        with pytest.raises(ProfileError):
            parse_profiles(text, {"mock-app"})
    with pytest.raises(ProfileError):  # unknown key (extra=forbid)
        parse_profiles(YAML + "    bogus_key: 1\n", {"mock-app"})
    with pytest.raises(ProfileError):  # login path outside prefixes
        parse_profiles(YAML.replace("login_path: /app/login", "login_path: /login"), {"mock-app"})
    with pytest.raises(ProfileError):  # path traversal in prefix
        parse_profiles(YAML.replace('["/app/"]', '["/app/../"]'), {"mock-app"})


def test_yaml_safe_load_only() -> None:
    with pytest.raises(ProfileError):
        parse_profiles("profiles: !!python/object/apply:os.system ['true']", {"mock-app"})


def test_snapshot_round_trip_and_strict() -> None:
    s = snapshot()
    again = SanitizedSnapshot.model_validate_json(s.model_dump_json())
    assert again == s
    bad = s.model_dump(mode="json")
    bad["nodes"].append({"kind": "heading", "level": 1, "text": "x", "onclick": "evil()"})
    with pytest.raises(ValueError):
        SanitizedSnapshot.model_validate(bad)
    bad2 = s.model_dump(mode="json")
    bad2["untrusted_content"] = False
    with pytest.raises(ValueError):
        SanitizedSnapshot.model_validate(bad2)
    assert "s7e5" in s.ref_table()


def test_worker_rpc_models() -> None:
    req = ExecuteRequest.model_validate({"step_id": "x", "action": {"type": "click", "target": "s1e1"},
                                         "expected_form_hash": "a" * 64})  # fmt: skip
    assert req.action.type == "click"
    with pytest.raises(ValueError):  # finish never reaches the worker
        ExecuteRequest.model_validate(
            {"step_id": "x", "action": {"type": "finish", "outcome": "completed", "summary": "s"}}
        )
    with pytest.raises(ValueError):
        ExecuteRequest.model_validate(
            {
                "step_id": "x",
                "action": {"type": "click", "target": "s1e1"},
                "expected_form_hash": "XYZ",
            }
        )
    res = ExecutionResult.model_validate({"status": "succeeded", "record_effect": {"kind": "customer", "id": "12"},
                                          "observed_url_path": "/app/customers/12"})  # fmt: skip
    assert res.record_effect is not None
    FindRecordsRequest.model_validate({"kind": "customer", "name_normalized": "beta heating"})
    DescribeSubmitResponse.model_validate({
        "form_id": "f1",
        "target": {"ref": "s1e1", "role": "button", "name": "Create", "submits": {"method": "POST", "action_path": "/app/x/new"}},
        "fields": [{"name": "csrf_token", "label": "", "type": "hidden", "hidden": True, "present": True}],
    })  # fmt: skip


def test_structured_request_frozen() -> None:
    r = StructuredRequest.model_validate({
        "purpose": "next_action", "system": "s", "messages": [{"role": "user", "content": "c"}],
        "output_schema": {"name": "propose_action", "json_schema": {}},
    })  # fmt: skip
    with pytest.raises(ValueError):
        r.purpose = "param_extraction"  # type: ignore[misc]

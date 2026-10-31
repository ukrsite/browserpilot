# ruff: noqa: E501
"""Redaction catalogue, structlog processor, profile loader SSRF guard and profile compatibility (untagged)."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pytest
import structlog
import yaml
from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.domain import redaction_patterns as rp
from browserpilot.observability import redaction as obs
from browserpilot.orchestrator.llm.redactor import REDACTED, Redactor
from browserpilot.profiles.loader import ProfileError, load_profiles, parse_profiles

from ._factories import ROOT

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------- patterns


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("key sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWX", "api_key"),
        ("key sk-proj1234567890abcdefghij", "api_key"),
        ("id AKIAIOSFODNN7EXAMPLE here", "aws_access_key"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789", "bearer_token"),
        ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk", "jwt"),
        ("-----BEGIN RSA PRIVATE KEY-----", "private_key"),
        ("hash 0123456789abcdef0123456789abcdef", "long_hex"),
        ("blob QWxhZGRpbjpvcGVuIHNlc2FtZTEyMzQ1Njc4OTBhYmNkZWY5", "long_base64"),
        ("Set-Cookie: session=abc123def456ghi789; Path=/", "cookie"),
        ("password: hunter2hunter2", "secret_assignment"),
        ("api_key=ZZZZ1234abcd", "secret_assignment"),
    ],
)
def test_each_pattern_kind_redacts(text: str, kind: str) -> None:
    clean, counts = rp.redact_text(text)
    assert kind in counts, (text, counts)
    assert REDACTED in clean


@pytest.mark.parametrize(
    "text",
    ["Create customer Beta Heating", "invoice 450.00 USD for boiler repair", "s7e12 s7e13", "/app/customers/new?q=beta", "2026-10-30T14:00:05Z", "short=1;", "a1b2c3"],
)
def test_ordinary_text_is_untouched(text: str) -> None:
    clean, counts = rp.redact_text(text)
    assert clean == text and counts == {}


def test_catalogue_is_closed_and_named() -> None:
    kinds = {p.kind for p in rp.PATTERNS}
    assert {"api_key", "aws_access_key", "jwt", "bearer_token", "private_key", "long_hex", "long_base64", "cookie", "secret_assignment"} <= kinds


def test_redactor_counts_secret_values_and_patterns() -> None:
    events: list[tuple[str, int]] = []
    r = Redactor(["hunter2secret"], on_redaction=lambda k, n: events.append((k, n)))
    clean, n = r.redact("pw hunter2secret again hunter2secret and sk-abcdefghijklmnopqrstuv")
    assert "hunter2secret" not in clean and "sk-abc" not in clean
    assert n == 3
    assert dict(events) == {"secret_value": 2, "api_key": 1}
    value, m = r.redact_json({"a": ["hunter2secret"], "b": 1})
    assert value == {"a": [REDACTED], "b": 1} and m == 1


def test_redactor_ignores_secrets_shorter_than_six() -> None:
    clean, n = Redactor(["abc"]).redact("abc abc")
    assert clean == "abc abc" and n == 0


# ---------------------------------------------------------------- structlog processor


def test_processor_redacts_every_string_at_every_depth_and_exceptions() -> None:
    proc = obs.RedactionProcessor(secrets=["s3cretvalue"])
    event = {
        "event": "login with s3cretvalue",
        "nested": {"list": ["x", "Bearer abcdefghijklmnopqrstuvwxyz0123"], "n": 5},
        "exception": "Traceback ... password=s3cretvalue ...",
    }
    out = proc(None, "info", event)
    blob = json.dumps(out)
    assert "s3cretvalue" not in blob and "Bearer abcdefgh" not in blob
    assert out["nested"]["n"] == 5 and out["event"].startswith("login with")


def test_configure_logging_installs_the_processor_for_a_real_logger() -> None:
    buf = io.StringIO()
    obs.configure_logging(secrets=["tokenvalue99"], stream=buf)
    structlog.get_logger().info("hello", detail="tokenvalue99 and sk-abcdefghijklmnopqrstuv")
    try:
        raise RuntimeError("boom tokenvalue99")
    except RuntimeError:
        structlog.get_logger().exception("failed")
    out = buf.getvalue()
    assert "tokenvalue99" not in out and "sk-abcdefghijkl" not in out
    assert json.loads(out.splitlines()[0])["event"] == "hello"
    logging.getLogger().handlers.clear()
    structlog.reset_defaults()


def test_register_secret_after_configuration() -> None:
    proc = obs.RedactionProcessor()
    assert proc(None, "info", {"event": "late-secret-9"})["event"] == "late-secret-9"
    proc.register_secret("late-secret-9")
    assert "late-secret-9" not in proc(None, "info", {"event": "late-secret-9"})["event"]


# ---------------------------------------------------------------- profiles


def _yaml(**override: object) -> str:
    base = yaml.safe_load((ROOT / "config" / "profiles.yaml").read_text())
    prof = base["profiles"]["mock_business_app"]
    prof.update(override)
    return yaml.safe_dump(base)


HOSTS = {"mock-app", "localhost"}


@pytest.mark.parametrize(
    "origin",
    [
        "file:///etc/passwd",
        "http://user:pw@mock-app:8081",
        "http://evil.example:8081",
        "http://169.254.169.254",
        "http://169.254.169.254:80",
        "http://[::1]:8081",
        "http://[fe80::1]",
        "ftp://mock-app:8081",
        "javascript:alert(1)",
        "http://mock-app:0",
        "http://mock-app:65536",
        "http://mock-app:99999",
        "https://mock-app:-1",
        "http://mock-app:8081/app/",
        "http://mock-app:8081?x=1",
        "http://",
        "",
        "mock-app:8081",
    ],
)
def test_ssrf_guard_rejects_hostile_origins(origin: str) -> None:
    with pytest.raises(ProfileError):
        parse_profiles(_yaml(origin=origin), HOSTS)


def test_metadata_address_is_rejected_even_when_allowlisted() -> None:
    with pytest.raises(ProfileError):
        parse_profiles(_yaml(origin="http://169.254.169.254:80"), HOSTS | {"169.254.169.254"})
    with pytest.raises(ProfileError):
        parse_profiles(_yaml(origin="http://[::1]:8081"), HOSTS | {"::1"})


@pytest.mark.parametrize("origin", ["http://mock-app:8081", "http://localhost:8081", "https://mock-app:443", "http://mock-app:65535", "http://mock-app:1"])
def test_ssrf_guard_accepts_allowlisted_origins(origin: str) -> None:
    assert "mock_business_app" in parse_profiles(_yaml(origin=origin), HOSTS)


def test_repo_profiles_yaml_validates_with_all_new_fields() -> None:
    profiles = load_profiles(ROOT / "config" / "profiles.yaml", HOSTS)
    p = profiles["mock_business_app"]
    assert p.origin == "http://mock-app:8081" and p.allowed_path_prefixes == ["/app/"]
    assert p.login_path == "/app/login" and p.default_currency == "USD"
    assert p.record_forms and p.field_param_map and p.antiforgery_fields == ["csrf_token"]
    assert p.nonsensitive_form_actions and p.credential_ref_names == ["mock_app_username", "mock_app_password"]
    assert p.record_extractors and p.login_failure_text


def test_yaml_as_written_by_s1_without_the_new_fields_still_validates() -> None:
    minimal = {
        "profiles": {
            "mock_business_app": {
                "display_name": "Mock business app",
                "origin": "http://mock-app:8081",
                "allowed_path_prefixes": ["/app/"],
                "login_path": "/app/login",
                "default_currency": "USD",
                "credential_ref_names": ["mock_app_username", "mock_app_password"],
            }
        }
    }
    p = parse_profiles(yaml.safe_dump(minimal), HOSTS)["mock_business_app"]
    assert p.record_forms == {} and p.field_param_map == {} and p.antiforgery_fields == []
    assert p.nonsensitive_form_actions == [] and p.detectors.mfa_paths == []


def test_profile_model_is_closed() -> None:
    with pytest.raises(ValueError):
        BrowserProfile.model_validate({"id": "abc", "display_name": "x", "origin": "http://a", "allowed_path_prefixes": ["/a/"], "login_path": "/a/l", "default_currency": "USD", "credential_ref_names": [], "surprise": 1})


def test_loader_never_reads_outside_the_given_file(tmp_path: Path) -> None:
    f = tmp_path / "p.yaml"
    f.write_text("profiles: [1, 2]\n")
    with pytest.raises(ProfileError):
        load_profiles(f, HOSTS)
    f.write_text("profiles: {abc_x: {display_name: x}}\n")
    with pytest.raises(ProfileError):
        load_profiles(f, HOSTS)

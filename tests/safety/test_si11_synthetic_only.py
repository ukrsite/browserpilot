# ruff: noqa: E501
"""TC-I.11 (`test_si11_synthetic_only`, SI-11, A2): the seed and fixtures contain only synthetic identities.

Every e-mail address ends in `.example.test`; every host named in a URL is a synthetic or internal one: an
`.example.test` identity, an RFC 2606/6761 reserved name (`.example`, `.test`, `.invalid`, `.localhost`), loopback, or a
name of one of this repository's own compose services. Scanned: the mock seed, the profiles, every compose file, the test
fixtures (env, JSON, scripts, TAP, nginx) and the repository's scripts.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
INTERNAL_HOSTS = {
    "localhost", "127.0.0.1", "0.0.0.0", "mock-app",  # noqa: S104 - allowlist literal, nothing binds to it
    "mock-verify", "mock-db", "api", "orchestrator", "browser-worker",
    "verifier", "postgres", "tap", "tracer-edge", "frontend", "worker",
    "wire-mock",  # S7a provider-wire sidecar (docker-compose.test.yml service, mock_net only)
}
RESERVED_SUFFIXES = (".example.test", ".example", ".test", ".invalid", ".localhost")
URL_RE = re.compile(r"""\bhttps?://(?:[^/\s@'"]+@)?([A-Za-z0-9.\-]+|\[[0-9a-fA-F:]+\])""")
EMAIL_RE = re.compile(r"""[A-Za-z0-9._%+\-]+@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)""")


def _scanned_files() -> list[Path]:
    files = [ROOT / "mock_app/alembic/versions/0001_schema_and_seed.py", ROOT / "mock_app/src/mock_app/db/seed.py"]
    files += sorted((ROOT / "config").glob("*.y*ml"))
    files += sorted(ROOT.glob("docker-compose*.yml"))
    for pattern in ("*.env", "*.json", "*.yml", "*.yaml", "*.conf", "*.toml"):
        files += sorted((ROOT / "tests/fixtures").rglob(pattern))
    files += [p for p in sorted((ROOT / "tests/fixtures/tap").rglob("*")) if p.is_file()]
    files += [p for p in sorted((ROOT / "scripts").rglob("*")) if p.is_file() and p.suffix in {".py", ".sh", ".json"}]
    return [f for f in dict.fromkeys(files) if f.is_file()]


def host_is_synthetic(host: str) -> bool:
    host = host.strip("[]").lower().rstrip(".")
    return host in INTERNAL_HOSTS or host.endswith(RESERVED_SUFFIXES) or host in {"::1"}


def email_is_synthetic(domain: str) -> bool:
    return domain.lower().endswith(".example.test")


def test_detector_flags_real_looking_hosts_and_identities():
    assert not host_is_synthetic("www.google.com") and not host_is_synthetic("api.anthropic.com")
    assert not host_is_synthetic("192.168.1.10") and not host_is_synthetic("example.com")
    assert host_is_synthetic("mock-app") and host_is_synthetic("evil.example") and host_is_synthetic("a.example.test")
    assert not email_is_synthetic("gmail.com") and not email_is_synthetic("acme.example.com")
    assert email_is_synthetic("acme-plumbing.example.test")


@pytest.mark.tc("TC-I.11")
def test_seed_and_fixtures_contain_only_synthetic_identities():
    files = _scanned_files()
    names = {f.name for f in files}
    assert {"0001_schema_and_seed.py", "profiles.yaml", "docker-compose.yml", "compose-test.env", "canaries.json"} <= names, names
    offenders: list[str] = []
    for f in files:
        text = f.read_text(errors="replace")
        rel = f.relative_to(ROOT)
        for m in URL_RE.finditer(text):
            if not host_is_synthetic(m.group(1)):
                offenders.append(f"{rel}: non-synthetic host {m.group(1)!r}")
        for m in EMAIL_RE.finditer(text):
            if not email_is_synthetic(m.group(1)):
                offenders.append(f"{rel}: non-synthetic identity {m.group(0)!r}")
    assert not offenders, "\n".join(sorted(set(offenders)))
    # the seed itself: every seeded e-mail address is on .example.test
    seed = (ROOT / "mock_app/alembic/versions/0001_schema_and_seed.py").read_text()
    emails = EMAIL_RE.findall(seed)
    assert len(emails) >= 6 and all(email_is_synthetic(d) for d in emails)

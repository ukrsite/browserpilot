"""YAML profile loader with the SSRF guard (profile host must be in the process allowlist).

pyyaml is imported only here: ``contracts`` stays free of it (C1).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import rfc8785
import yaml
from pydantic import ValidationError

from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.domain.allowlist import host_in_allowlist, split_origin

_PREFIX_RE = re.compile(r"^/([A-Za-z0-9_.-]+/)*$")


class ProfileError(ValueError):
    """The profiles file is malformed or violates the SSRF guard."""


def parse_host_allowlist(value: str) -> frozenset[str]:
    """``"mock-app,localhost"`` -> ``{"mock-app", "localhost"}``."""
    return frozenset(h.strip().lower() for h in value.split(",") if h.strip())


def profile_config_sha256(profile: BrowserProfile) -> str:
    return hashlib.sha256(rfc8785.dumps(profile.model_dump(mode="json"))).hexdigest()


def validate_profile(profile: BrowserProfile, allowed_hosts: Iterable[str]) -> None:
    """Raise ProfileError unless origin, prefixes and login path are safe."""
    parsed = split_origin(profile.origin)
    if parsed is None:
        raise ProfileError(
            f"profile {profile.id}: origin must be a bare http(s) origin without userinfo"
        )
    if not host_in_allowlist(parsed[1], frozenset(allowed_hosts)):
        raise ProfileError(f"profile {profile.id}: host {parsed[1]!r} is not in the host allowlist")
    for prefix in profile.allowed_path_prefixes:
        if not _PREFIX_RE.match(prefix) or ".." in prefix:
            raise ProfileError(f"profile {profile.id}: invalid path prefix {prefix!r}")
    if not any(profile.login_path.startswith(p) for p in profile.allowed_path_prefixes):
        raise ProfileError(f"profile {profile.id}: login_path is outside the allowed prefixes")
    for path in profile.record_forms:
        if not any(path.startswith(p) for p in profile.allowed_path_prefixes):
            raise ProfileError(
                f"profile {profile.id}: form path {path!r} is outside the allowed prefixes"
            )


def parse_profiles(text: str, allowed_hosts: Iterable[str]) -> dict[str, BrowserProfile]:
    """Parse YAML text of the form ``profiles: {<id>: {...}}`` into validated profiles."""
    try:
        doc: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ProfileError("profiles file is not valid YAML") from exc
    if (
        not isinstance(doc, dict)
        or set(doc) != {"profiles"}
        or not isinstance(doc["profiles"], dict)
    ):
        raise ProfileError("profiles file must be a mapping with a single 'profiles' mapping")
    allowed = frozenset(allowed_hosts)
    out: dict[str, BrowserProfile] = {}
    for pid, body in doc["profiles"].items():
        if not isinstance(body, dict):
            raise ProfileError(f"profile {pid!r} must be a mapping")
        try:
            profile = BrowserProfile.model_validate({**body, "id": pid})
        except ValidationError as exc:
            raise ProfileError(f"profile {pid!r} is invalid: {exc.error_count()} error(s)") from exc
        validate_profile(profile, allowed)
        out[profile.id] = profile
    return out


def load_profiles(path: str | Path, allowed_hosts: Iterable[str]) -> dict[str, BrowserProfile]:
    return parse_profiles(Path(path).read_text(encoding="utf-8"), allowed_hosts)

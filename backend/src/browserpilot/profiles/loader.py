"""YAML profile loader with the SSRF guard (profile host must be in the process allowlist).

pyyaml is imported only here: ``contracts`` stays free of it (C1).
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import rfc8785
import yaml
from pydantic import ValidationError

from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.domain.allowlist import host_in_allowlist, normalize_path, split_origin

_PREFIX_RE = re.compile(r"^/([A-Za-z0-9_.-]+/)*$")


class ProfileError(ValueError):
    """The profiles file is malformed or violates the SSRF guard."""


def parse_host_allowlist(value: str) -> frozenset[str]:
    """``"mock-app,localhost"`` -> ``{"mock-app", "localhost"}``."""
    return frozenset(h.strip().lower() for h in value.split(",") if h.strip())


def profile_config_sha256(profile: BrowserProfile) -> str:
    return hashlib.sha256(rfc8785.dumps(profile.model_dump(mode="json"))).hexdigest()


def _blocked_ip_literal(host: str) -> bool:
    """True when a bare IP literal points at link-local (metadata), unspecified, multicast,
    reserved space, or IPv6 loopback.

    The process host allowlist is a name check; these addresses are refused structurally so a
    profile can never retarget the worker at link-local metadata endpoints by being allowlisted
    under its IP. IPv4 loopback is the deliberate exception: it is the in-process dev/test
    landing zone (the S1 smoke harness serves the mock app there), and it still has to clear
    the allowlist. IPv6 loopback stays refused because it aliases the ``localhost`` name that
    profiles already reach by name — a literal would only bypass name-based bookkeeping.
    """
    try:
        addr = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False  # a hostname, not an IP literal — the allowlist decides
    return bool(
        (addr.is_loopback and addr.version == 6)
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
    )


def validate_profile(profile: BrowserProfile, allowed_hosts: Iterable[str]) -> None:
    """Raise ProfileError unless origin, prefixes and login path are safe."""
    parsed = split_origin(profile.origin)
    if parsed is None:
        raise ProfileError(
            f"profile {profile.id}: origin must be a bare http(s) origin without userinfo"
        )
    if not 1 <= parsed[2] <= 65535:
        raise ProfileError(f"profile {profile.id}: origin has an out-of-range port")
    if _blocked_ip_literal(parsed[1]):
        raise ProfileError(f"profile {profile.id}: origin host is a non-routable IP literal")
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


def canonicalise_form_paths(profile: BrowserProfile) -> BrowserProfile:
    """Return the profile with every form path stored in normalised form.

    Policy and the worker compare page-supplied action paths against these keys; keeping them
    canonical at load time means one page-supplied spelling per form path. An unnormalisable
    path (percent-encoded traversal, non-absolute) makes the profile invalid, never ignored.
    """
    def canon(raw: str, label: str) -> str:
        norm = normalize_path(raw)
        if norm is None:
            raise ProfileError(f"profile {profile.id}: {label} path {raw!r} is not normalisable")
        return (norm.rstrip("/") or "/") if len(norm) > 1 else norm

    forms: dict[str, Any] = {}
    for path, kind in profile.record_forms.items():
        norm = canon(path, "record_form")
        if norm in forms:
            raise ProfileError(
                f"profile {profile.id}: record_form paths collide after normalisation"
            )
        forms[norm] = kind
    nonsensitive: list[str] = []
    for path in profile.nonsensitive_form_actions:
        norm = canon(path, "nonsensitive_form_actions")
        if norm not in nonsensitive:
            nonsensitive.append(norm)
    return profile.model_copy(
        update={"record_forms": forms, "nonsensitive_form_actions": nonsensitive}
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
        profile = canonicalise_form_paths(profile)
        validate_profile(profile, allowed)
        out[profile.id] = profile
    return out


def load_profiles(path: str | Path, allowed_hosts: Iterable[str]) -> dict[str, BrowserProfile]:
    return parse_profiles(Path(path).read_text(encoding="utf-8"), allowed_hosts)

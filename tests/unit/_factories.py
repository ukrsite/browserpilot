"""Shared builders for unit tests (snapshots, profile, context)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.domain.allowlist import Allowlist
from browserpilot.domain.validation import ValidationContext
from browserpilot.profiles.loader import load_profiles

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://mock-app:8081"


def profile() -> BrowserProfile:
    return load_profiles(ROOT / "config" / "profiles.yaml", {"mock-app", "localhost"})[
        "mock_business_app"
    ]


def snapshot(seq: int = 7) -> SanitizedSnapshot:
    p = f"s{seq}"
    return SanitizedSnapshot.model_validate(
        {
            "schema_version": "1",
            "snapshot_seq": seq,
            "untrusted_content": True,
            "page": {"path": "/app/customers/new", "title": "New customer"},
            "nodes": [
                {"kind": "heading", "level": 1, "text": "New customer"},
                {
                    "kind": "input",
                    "ref": f"{p}e1",
                    "input_type": "text",
                    "name": "Username",
                    "value": None,
                    "required": True,
                    "disabled": False,
                    "credential": True,
                },
                {
                    "kind": "input",
                    "ref": f"{p}e2",
                    "input_type": "password",
                    "name": "Password",
                    "value": "***",
                    "required": True,
                    "disabled": False,
                    "credential": True,
                },
                {
                    "kind": "input",
                    "ref": f"{p}e3",
                    "input_type": "text",
                    "name": "Name",
                    "required": True,
                    "disabled": False,
                    "credential": False,
                },
                {
                    "kind": "select",
                    "ref": f"{p}e4",
                    "name": "Type",
                    "required": False,
                    "disabled": False,
                    "options": [{"value": "a", "label": "Alpha"}, {"value": "b", "label": "Beta"}],
                },
                {
                    "kind": "button",
                    "ref": f"{p}e5",
                    "name": "Create customer",
                    "disabled": False,
                    "submits": {
                        "form_id": "f1",
                        "method": "POST",
                        "action_path": "/app/customers/new",
                    },
                },
                {
                    "kind": "button",
                    "ref": f"{p}e6",
                    "name": "Search",
                    "disabled": False,
                    "submits": {"form_id": "f2", "method": "GET", "action_path": "/app/customers"},
                },
                {
                    "kind": "button",
                    "ref": f"{p}e7",
                    "name": "Log in",
                    "disabled": False,
                    "submits": {"form_id": "f3", "method": "POST", "action_path": "/app/login"},
                },
                {
                    "kind": "button",
                    "ref": f"{p}e8",
                    "name": "Mystery",
                    "disabled": False,
                    "submits": {"form_id": "f4", "method": "POST", "action_path": "/app/unknown"},
                },
                {
                    "kind": "button",
                    "ref": f"{p}e9",
                    "name": "Toggle",
                    "disabled": False,
                    "submits": None,
                },
                {
                    "kind": "link",
                    "ref": f"{p}e10",
                    "name": "Customers",
                    "href_path": "/app/customers",
                },
            ],
            "truncated": False,
            "redactions": {"count": 0},
        }
    )


def ctx(**kw: Any) -> ValidationContext:
    defaults: dict[str, Any] = {
        "allowlist": Allowlist.build(ORIGIN, ["/app/"]),
        "snapshot": snapshot(),
        "credential_ref_names": frozenset({"mock_app_username", "mock_app_password"}),
    }
    defaults.update(kw)
    return ValidationContext(**defaults)

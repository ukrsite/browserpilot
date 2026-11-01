# ruff: noqa: E501
"""In-process API fixtures (Slice 6): the real FastAPI app over the standalone ``bp_pg`` container.

Marked ``db`` (no compose stack): every route runs through ``httpx.ASGITransport`` while the database is a
real PostgreSQL 16 with migrations applied. Role separation is the database's — the app connects only as
``bp_api``; seeding uses the owner / bp_orch / bp_verifier roles exactly like the production processes do.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from argon2 import PasswordHasher
from browserpilot.api.app import create_app
from browserpilot.api.csrf import csrf_token_for
from browserpilot.api.settings import ApiSettings

pytestmark = pytest.mark.db

PW = {"bp_owner": "ow-pw", "bp_api": "api-pw", "bp_orch": "orch-pw", "bp_verifier": "ver-pw"}
ORIGIN = "http://localhost:3000"
HASHER = PasswordHasher()
DEFAULT_PROFILE = "mock_business_app"

# the profile row BASE inserts in the compose world (tests/fixtures/plugins/base.py _profile_statement):
# POST /api/tasks resolves target_profile against browser_profiles, so the db world needs it seeded too.
_PROFILE_ROOT = Path(__file__).resolve().parents[2] / "config" / "profiles.yaml"


def sha(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def seed_default_profile(SQLX: Any) -> None:  # noqa: N803
    from browserpilot.profiles.loader import load_profiles, profile_config_sha256

    profile = load_profiles(_PROFILE_ROOT, {"mock-app", "localhost"})[DEFAULT_PROFILE]
    SQLX.run(
        "bp_owner",
        "INSERT INTO browser_profiles (id, display_name, origin, allowed_path_prefixes, login_path, "
        "default_currency, credential_ref_names, config, config_sha256) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9) "
        "ON CONFLICT (id) DO UPDATE SET display_name = EXCLUDED.display_name, origin = EXCLUDED.origin, "
        "allowed_path_prefixes = EXCLUDED.allowed_path_prefixes, login_path = EXCLUDED.login_path, "
        "default_currency = EXCLUDED.default_currency, credential_ref_names = EXCLUDED.credential_ref_names, "
        "config = EXCLUDED.config, config_sha256 = EXCLUDED.config_sha256, updated_at = now()",
        profile.id,
        profile.display_name,
        profile.origin,
        profile.allowed_path_prefixes,
        profile.login_path,
        profile.default_currency,
        profile.credential_ref_names,
        profile.model_dump(mode="json"),
        profile_config_sha256(profile),
    )


@pytest.fixture
def app(SQLX: Any, clean_db: None) -> Any:  # noqa: N803
    """Sync on purpose: the app's asyncpg pool must bind to SQLX's private loop, so the app is only ever
    driven from sync test bodies via ``SQLX.arun`` (the repo's db-world convention)."""
    seed_default_profile(SQLX)
    settings = ApiSettings(
        database_url=f"postgresql+asyncpg://bp_api:{PW['bp_api']}@127.0.0.1:{SQLX.port}/browserpilot",
        public_origin=ORIGIN,
        cookie_secure=False,
    )
    a = create_app(settings)
    cm = a.router.lifespan_context(a)
    SQLX.arun(cm.__aenter__())
    yield a
    SQLX.arun(cm.__aexit__(None, None, None))


@pytest.fixture
def client(SQLX: Any, app: Any) -> Any:  # noqa: N803
    c = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api.test", timeout=30.0
    )
    yield c
    SQLX.arun(c.aclose())


# ---- seeding helpers (real roles; never the app role for non-app concerns) --------------------------


def add_user(
    SQLX: Any,
    *,
    username: str | None = None,
    password: str = "s3cret-passphrase",  # noqa: S107
    role: str = "operator",
    disabled: bool = False,
) -> dict[str, Any]:  # noqa: N803, S107
    name = username or f"user_{uuid.uuid4().hex[:8]}"
    r = SQLX.one(
        "bp_owner",
        "INSERT INTO users (username, password_hash, role, disabled) "
        "VALUES ($1, $2, $3::user_role, $4) RETURNING id, username",
        name,
        HASHER.hash(password),
        role,
        disabled,
    )
    return {"id": r["id"], "username": str(r["username"]), "password": password, "role": role}


def seed_session(
    SQLX: Any,  # noqa: N803
    user_id: Any,
    *,
    role: str = "operator",
    token: str | None = None,
    idle: timedelta = timedelta(minutes=30),
    absolute: timedelta = timedelta(hours=8),
    revoked: bool = False,
) -> tuple[str, str]:
    """A live (or revoked) session row; returns the raw cookie token and its CSRF token."""
    tok = token or secrets.token_urlsafe(32)
    csrf = csrf_token_for(tok)
    SQLX.run(
        "bp_api",
        "INSERT INTO sessions (token_hash, csrf_hash, user_id, role, idle_expires_at, "
        "absolute_expires_at, revoked_at) "
        "VALUES ($1, $2, $3, $4::user_role, now() + CAST($5 AS interval), now() + CAST($6 AS interval), "
        "CASE WHEN $7 THEN now() ELSE NULL END)",
        sha(tok),
        sha(csrf),
        user_id,
        role,
        idle,
        absolute,
        revoked,
    )
    return tok, csrf


async def login(
    client: httpx.AsyncClient, user: dict[str, Any], *, origin: str = ORIGIN
) -> httpx.Response:
    r = await client.post(
        "/api/auth/login",
        json={"username": user["username"], "password": user["password"]},
        headers={"Origin": origin},
    )
    return r


def as_role(SQLX: Any, client: httpx.AsyncClient, role: str = "operator") -> dict[str, Any]:  # noqa: N803
    """Create a user and log it in on ``client``; returns the user dict plus its csrf token."""
    u = add_user(SQLX, role=role)
    r = SQLX.arun(login(client, u))
    assert r.status_code == 200, r.text
    u["csrf"] = r.json()["csrf_token"]
    return u


def mut_headers(csrf: str, *, origin: str = ORIGIN) -> dict[str, str]:
    return {"X-CSRF-Token": csrf, "Origin": origin}


# ---- shared envelope assertions ---------------------------------------------------------------------


def assert_envelope(resp: httpx.Response, code: str, status: int | None = None) -> dict[str, Any]:
    body = resp.json()
    assert "error" in body, f"no error envelope: {resp.status_code} {body}"
    err = body["error"]
    assert set(err) == {"code", "message", "reason_code", "details", "request_id"}, err
    assert err["code"] == code, err
    assert isinstance(err["message"], str) and err["message"]
    if status is not None:
        assert resp.status_code == status, f"{resp.status_code} {err}"
    return err


def base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def seed_orch_status(
    SQLX: Any,  # noqa: N803
    *,
    instance: str = "orch-test",
    provider: str | None = "anthropic",
    model: str | None = "claude-sonnet-4-5",
    structured_mode: str | None = "tool_use",
    key_configured: bool = True,
    problems: list[str] | None = None,
    worker_ok: bool = True,
    mock_app_ok: bool = True,
    beat_lag_s: float = 0.0,
) -> None:
    """The orchestrator's singleton status row, seeded with the orchestrator role."""
    SQLX.run(
        "bp_orch",
        "INSERT INTO orchestrator_status (id, instance, provider, model, structured_mode, "
        "key_configured, problems, worker_ok, mock_app_ok, beat_at) "
        "VALUES (1, $1, $2, $3, $4, $5, COALESCE($6, '[]'::jsonb), $7, $8, now() - make_interval(secs => $9)) "
        "ON CONFLICT (id) DO UPDATE SET instance = EXCLUDED.instance, provider = EXCLUDED.provider, "
        "model = EXCLUDED.model, structured_mode = EXCLUDED.structured_mode, "
        "key_configured = EXCLUDED.key_configured, problems = EXCLUDED.problems, "
        "worker_ok = EXCLUDED.worker_ok, mock_app_ok = EXCLUDED.mock_app_ok, beat_at = EXCLUDED.beat_at",
        instance,
        provider,
        model,
        structured_mode,
        key_configured,
        problems,
        worker_ok,
        mock_app_ok,
        beat_lag_s,
    )


def seed_verifier_beat(SQLX: Any, *, instance: str = "verifier-1", lag_s: float = 0.0) -> None:  # noqa: N803
    SQLX.run(
        "bp_verifier",
        "INSERT INTO service_heartbeats (service, instance, beat_at) "
        "VALUES ('verifier', $1, now() - make_interval(secs => $2)) "
        "ON CONFLICT (service) DO UPDATE SET instance = EXCLUDED.instance, beat_at = EXCLUDED.beat_at",
        instance,
        lag_s,
    )

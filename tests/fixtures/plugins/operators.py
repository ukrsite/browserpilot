"""Operator fixtures (plan S4, gap G-25): a second operator, a disabled user and a role switch.

Users are inserted as the owner with real argon2id hashes (the same ``PasswordHasher`` the API verifies with), never by
an application role. ``tests/fixtures/plugins/base.py`` already provides ``olivia`` (operator) and ``rita`` (auditor).
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
import pytest
from argon2 import PasswordHasher

from tests.fixtures.plugins.base import Stack, _logged_in, _sqlx_run, _to_dollar

_HASHER = PasswordHasher()


@dataclass(frozen=True)
class TestUser:
    __test__ = False  # not a pytest test class

    username: str
    password: str
    role: str
    disabled: bool = False


def insert_user(stack: Stack, user: TestUser) -> None:
    """Insert (or replace the password, role and disabled flag of) ``user`` as the BrowserPilot owner."""
    sql = (
        "INSERT INTO users (username, password_hash, role, disabled) VALUES (%s, %s, %s::user_role, %s) "
        "ON CONFLICT (username) DO UPDATE SET password_hash = EXCLUDED.password_hash, role = EXCLUDED.role, "
        "disabled = EXCLUDED.disabled"
    )
    _sqlx_run(stack, "owner", [_to_dollar(sql, [user.username, _HASHER.hash(user.password), user.role, user.disabled])])


@pytest.fixture
def second_operator(stack: Stack, bp_base) -> TestUser:
    """``adam``: a second operator, for concurrency, idempotency and approval-ownership cases."""
    user = TestUser("adam", stack.env["BP_TEST_OPERATOR2_PASSWORD"], "operator")
    insert_user(stack, user)
    return user


@pytest.fixture
def second_operator_client(stack: Stack, edge_url: str, _origin: str, second_operator: TestUser):
    c = _logged_in(edge_url, _origin, second_operator.username, second_operator.password)
    yield c
    c.close()


@pytest.fixture
def disabled_user(stack: Stack, bp_base) -> TestUser:
    """``dora``: a valid-looking operator whose account is disabled (login must be refused)."""
    user = TestUser("dora", stack.env["BP_TEST_DISABLED_PASSWORD"], "operator", disabled=True)
    insert_user(stack, user)
    return user


@pytest.fixture
def role_switch(stack: Stack, bp_base):
    """``role_switch(username, role)`` changes a user's role as the owner (demotion and promotion cases)."""

    def switch(username: str, role: str) -> None:
        if role not in {"operator", "auditor"}:
            raise ValueError(role)
        _sqlx_run(stack, "owner", [_to_dollar("UPDATE users SET role = %s::user_role WHERE username = %s",
                                              [role, username])])

    return switch


def login_status(edge_url: str, origin: str, user: TestUser) -> int:
    """HTTP status of a login attempt with ``user``'s credentials (200 on success, 401 when refused)."""
    with httpx.Client(base_url=edge_url, headers={"Origin": origin}, timeout=30) as c:
        return c.post("/api/auth/login", json={"username": user.username, "password": user.password}).status_code

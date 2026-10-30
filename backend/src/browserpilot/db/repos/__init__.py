# ruff: noqa: E501
"""Thin repositories over SQLAlchemy Core, one module per aggregate.

Every function takes an `AsyncConnection` already inside the caller's transaction, so the caller composes a
state change and its audit_append in ONE transaction (fail closed). Each module's docstring names the database role
that uses it; a function called by the wrong role fails on privileges, which is the intended backstop.
"""

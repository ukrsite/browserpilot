# ruff: noqa: E501
"""bp-admin command line (DB schema 3.9, architecture 13).

Runs as the schema owner `bp_owner` through BP_MIGRATE_DATABASE_URL; never used by a running service.

  bp-admin create-user <username> --role operator|auditor [--disabled] [--password-stdin]
  bp-admin sync-profiles [--file <path>]            upsert config/profiles.yaml into browser_profiles (SSRF-guarded),
                                                    audited as system.profiles_synced on the system chain
  bp-admin verify-audit-chain [--chain <uuid>]      exit 0 when every chain verifies, 1 on any break, 2 on usage/connect error

The password is read from stdin or a no-echo prompt, never from argv (process lists), hashed with argon2id, and only
the encoded hash reaches SQL.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
import uuid

import sqlalchemy as sa
from argon2 import PasswordHasher
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.exc import DBAPIError

from browserpilot.db.engine import make_engine
from browserpilot.db.models import SYSTEM_CHAIN_ID
from browserpilot.db.repos import profiles as profiles_repo
from browserpilot.db.repos import users as users_repo
from browserpilot.profiles.loader import load_profiles, parse_host_allowlist

ENV_URL = "BP_MIGRATE_DATABASE_URL"
MIN_PASSWORD_LEN = 12


def _engine():
    url = os.environ.get(ENV_URL, "").strip()
    if not url:
        print(f"bp-admin: {ENV_URL} is not set (role bp_owner is required)", file=sys.stderr)
        raise SystemExit(2)
    return make_engine(url, pool_size=1, max_overflow=0)


def hash_password(password: str) -> str:
    return PasswordHasher().hash(password)


async def create_user(username: str, role: str, password: str, *, disabled: bool = False) -> uuid.UUID:
    engine = _engine()
    try:
        async with engine.begin() as conn:
            return await users_repo.create_user(conn, username, hash_password(password), role, disabled=disabled)
    finally:
        await engine.dispose()


async def sync_profiles(path: str, allowlist: str) -> dict[str, str]:
    """Upsert every profile from the YAML into browser_profiles; one ``system.profiles_synced`` audit event.

    The loader applies the SSRF guard (origin host must be in ``BP_MIGRATE_PROFILE_HOST_ALLOWLIST``); a bad
    file or host raises before any write. Idempotent: re-running with unchanged content only re-beats the audit.
    """
    profiles = load_profiles(path, parse_host_allowlist(allowlist))
    engine = _engine()
    try:
        async with engine.begin() as conn:
            for profile in profiles.values():
                await profiles_repo.upsert(conn, profile)
            synced = {pid: p_sha for pid, p_sha in (await profiles_repo.all_ids(conn)).items()}
            await conn.execute(
                sa.text(
                    "SELECT audit_write(:chain, NULL, NULL, 'system'::public.actor_type,"
                    " 'system.profiles_synced'::public.audit_event_type, CAST(:payload AS jsonb), NULL)"
                ).bindparams(
                    sa.bindparam("chain", SYSTEM_CHAIN_ID, type_=pg.UUID(as_uuid=True)),
                    sa.bindparam("payload", json.dumps({"profiles": synced, "count": len(synced)})),
                )
            )
            return synced
    finally:
        await engine.dispose()


async def verify_audit_chains(only: uuid.UUID | None = None) -> tuple[bool, list[dict]]:
    """Recompute every chain with audit_verify_chain. Returns (all_ok, per-chain results incl. head)."""
    engine = _engine()
    results: list[dict] = []
    try:
        async with engine.connect() as conn:
            if only is not None:
                chains = [(only,)]
            else:
                chains = (
                    await conn.execute(
                        sa.text("SELECT chain_id FROM audit_chains ORDER BY chain_id")
                    )
                ).all()
            for (chain_id,) in chains:
                v = (
                    await conn.execute(
                        sa.text(
                            "SELECT ok, events, first_bad_seq FROM audit_verify_chain(:c)"
                        ).bindparams(sa.bindparam("c", type_=pg.UUID(as_uuid=True))),
                        {"c": chain_id},
                    )
                ).one()
                head = (
                    await conn.execute(
                        sa.text(
                            "SELECT last_seq, encode(last_hash, 'hex') FROM audit_chains WHERE chain_id = :c"
                        ).bindparams(sa.bindparam("c", type_=pg.UUID(as_uuid=True))),
                        {"c": chain_id},
                    )
                ).first()
                results.append(
                    {
                        "chain_id": str(chain_id),
                        "ok": bool(v[0]),
                        "events": int(v[1]),
                        "first_bad_seq": v[2],
                        "last_seq": head[0] if head else None,
                        "last_hash": head[1] if head else None,
                    }
                )
            await conn.rollback()
    finally:
        await engine.dispose()
    return all(r["ok"] for r in results), results


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        pw = sys.stdin.readline().rstrip("\n")
    else:
        pw = getpass.getpass("Password: ")
        if pw != getpass.getpass("Repeat: "):
            print("bp-admin: passwords do not match", file=sys.stderr)
            raise SystemExit(2)
    if len(pw) < MIN_PASSWORD_LEN:
        print(f"bp-admin: password must be at least {MIN_PASSWORD_LEN} characters", file=sys.stderr)
        raise SystemExit(2)
    return pw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bp-admin")
    sub = parser.add_subparsers(dest="cmd", required=True)
    cu = sub.add_parser("create-user", help="create a user with an argon2id password hash")
    cu.add_argument("username")
    cu.add_argument("--role", choices=("operator", "auditor"), required=True)
    cu.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password from the first line of stdin",
    )
    cu.add_argument("--disabled", action="store_true", help="create the account disabled (G-25 fixtures)")
    sp = sub.add_parser(
        "sync-profiles", help="upsert config/profiles.yaml into browser_profiles (idempotent)"
    )
    sp.add_argument(
        "--file",
        default=os.environ.get("BP_MIGRATE_PROFILES_FILE", "config/profiles.yaml"),
        help="profiles YAML path (default: $BP_MIGRATE_PROFILES_FILE or config/profiles.yaml)",
    )
    va = sub.add_parser(
        "verify-audit-chain", help="recompute every audit hash chain; print each chain head"
    )
    va.add_argument("--chain", type=uuid.UUID, default=None, help="verify one chain id only")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "create-user":
            password = _read_password(args.password_stdin)
            uid = asyncio.run(create_user(args.username, args.role, password, disabled=args.disabled))
            print(f"created user {args.username} ({args.role}) id={uid}")
            return 0
        if args.cmd == "sync-profiles":
            allow = os.environ.get("BP_MIGRATE_PROFILE_HOST_ALLOWLIST", "mock-app,localhost")
            try:
                synced = asyncio.run(sync_profiles(args.file, allow))
            except ValueError as exc:  # ProfileError subclasses it
                print(f"bp-admin: {exc}", file=sys.stderr)
                return 2
            print(f"synced {len(synced)} profile(s): " + ", ".join(f"{k}@{v[:8]}" for k, v in sorted(synced.items())))
            return 0
        ok, results = asyncio.run(verify_audit_chains(args.chain))
        for r in results:
            status = "ok" if r["ok"] else f"BROKEN at seq {r['first_bad_seq']}"
            print(
                f"chain {r['chain_id']} events={r['events']} head=({r['last_seq']}, {r['last_hash']}) {status}"
            )
        if not results:
            print("no audit chains")
        print("audit chain verification:", "OK" if ok else "FAILED")
        return 0 if ok else 1
    except DBAPIError as exc:
        msg = str(getattr(exc, "orig", exc)).splitlines()[0]
        print(f"bp-admin: database error: {msg}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"bp-admin: cannot connect: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

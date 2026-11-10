# ruff: noqa: E501
"""CAN: canary values and the ``assert_no_canary`` scan harness (plan S4, TC-L.1's helper; QA 2.4 CAN).

Canaries come from ``tests/fixtures/canaries.json`` and match ``tests/fixtures/compose-test.env``. A *channel* is any
object with ``name`` and ``iter_bytes()``; for each channel :func:`assert_no_canary` searches the raw bytes for every
canary in its plain, URL-encoded, base64 (all three byte alignments, standard and URL-safe alphabets) and HTML-escaped
forms. A failure names the channel, the canary and the encoding, never the secret itself.

Adapters shipped here need no later slice: container stdout/stderr, DB dumps (BrowserPilot and mock DB), table rows
(``task_steps``, ``model_calls``, ``snapshots``), the worker RPC tap (through TAP), the worker filesystem, compose config
(raw, no interpolation) and image history, and API responses (any endpoint, either role).
``ModelRequestBytesChannel(source)`` consumes raw captured model-request bytes through the same interface and does not
import S3's ``CapturingProvider``; S7c wires that provider in as a source.
"""

from __future__ import annotations

import base64
import html
import json
import math
import subprocess
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote, quote_plus

import pytest

ROOT = Path(__file__).resolve().parents[3]
CANARIES_FILE = ROOT / "tests" / "fixtures" / "canaries.json"


# --------------------------------------------------------------------------------------------- canary values
@dataclass(frozen=True)
class Canary:
    name: str
    value: str
    env: str | None = None

    def forms(self) -> dict[str, bytes]:
        """Every searchable encoding of the value, keyed by encoding name (identical forms are kept once)."""
        raw = self.value.encode()
        out: dict[str, bytes] = {"plain": raw}

        def add(label: str, data: bytes) -> None:
            if data and data not in out.values():
                out[label] = data

        add("url", quote(self.value, safe="").encode())
        add("url_plus", quote_plus(self.value).encode())
        add("html", html.escape(self.value, quote=True).encode())
        add("html_numeric", self.value.replace("&", "&#38;").replace("<", "&#60;").replace(">", "&#62;")
            .replace('"', "&#34;").replace("'", "&#39;").encode())
        for shift in range(3):
            enc = base64.b64encode(b"\0" * shift + raw).decode()
            start = math.ceil(shift * 8 / 6)
            end = ((shift + len(raw)) * 8) // 6
            core = enc[start:end]
            add(f"base64+{shift}", core.encode())
            add(f"base64url+{shift}", core.replace("+", "-").replace("/", "_").encode())
        return out


def load_canaries(path: Path = CANARIES_FILE, *, include_secret_shaped: bool = True) -> list[Canary]:
    data = json.loads(path.read_text())
    items = [Canary(c["name"], c["value"], c.get("env")) for c in data["canaries"]]
    if include_secret_shaped:
        items += [Canary(c["name"], c["value"]) for c in data.get("secret_shaped", [])]
    return items


class Channel(Protocol):
    name: str

    def iter_bytes(self) -> Iterable[bytes]: ...


def _scan(channel: Channel, canaries: Sequence[Canary]) -> list[tuple[str, str]]:
    blob = b"".join(channel.iter_bytes())
    hits: list[tuple[str, str]] = []
    for canary in canaries:
        for label, needle in canary.forms().items():
            if needle in blob:
                hits.append((canary.name, label))
    return hits


def find_canaries(channels: Iterable[Channel], canaries: Sequence[Canary] | None = None) -> list[str]:
    """Return one ``channel: canary (encoding)`` line per hit; empty when every channel is clean."""
    canaries = list(canaries) if canaries is not None else load_canaries()
    lines: list[str] = []
    for channel in channels:
        for name, label in _scan(channel, canaries):
            lines.append(f"{channel.name}: canary {name!r} found ({label})")
    return lines


def assert_no_canary(channels: Iterable[Channel], canaries: Sequence[Canary] | None = None) -> None:
    hits = find_canaries(channels, canaries)
    assert not hits, "canary leak detected:\n  " + "\n  ".join(hits)


# --------------------------------------------------------------------------------------------- channels
@dataclass
class BytesChannel:
    """Synthetic or pre-captured bytes."""

    name: str
    data: bytes | Sequence[bytes]

    def iter_bytes(self) -> Iterator[bytes]:
        if isinstance(self.data, bytes | bytearray):
            yield bytes(self.data)
        else:
            yield from self.data


@dataclass
class ModelRequestBytesChannel:
    """Raw captured model-request bytes. ``source()`` returns an iterable of bytes (or one bytes object)."""

    source: Callable[[], Iterable[bytes] | bytes]
    name: str = "model_requests"

    def iter_bytes(self) -> Iterator[bytes]:
        data = self.source()
        if isinstance(data, bytes | bytearray):
            yield bytes(data)
        else:
            for chunk in data:
                yield bytes(chunk)


def _run(argv: list[str], *, timeout: int = 180, cwd: Path = ROOT) -> bytes:
    proc = subprocess.run(argv, capture_output=True, cwd=cwd, timeout=timeout)
    return proc.stdout + proc.stderr


@dataclass
class ContainerLogsChannel:
    """stdout and stderr of one service of the compose project (``docker compose logs``).

    ``since`` (ISO-8601) windows the read to lines at or after a timestamp: log buffers are the one channel the
    per-test BASE reset cannot clean, and a stale access line from an earlier run's fault would otherwise fail
    a later scan. Tests pass the moment they armed their own fault.
    """

    stack: Any
    service: str
    since: str | None = None
    name: str = field(init=False)

    def __post_init__(self) -> None:
        self.name = f"logs:{self.service}"

    def iter_bytes(self) -> Iterator[bytes]:
        args = ["logs", "--no-color", "--no-log-prefix"]
        if self.since:
            args.append(f"--since={self.since}")
        proc = self.stack.run(*args, self.service, check=False, timeout=180)
        yield (proc.stdout + proc.stderr).encode()


@dataclass
class DbDumpChannel:
    """Data-only ``pg_dump`` of a database: every text, JSON and bytea column of every table."""

    stack: Any
    service: str = "postgres"  # or "mock-db"
    database: str = "browserpilot"  # or "mockapp"
    name: str = field(init=False)

    def __post_init__(self) -> None:
        self.name = f"dbdump:{self.service}"

    def iter_bytes(self) -> Iterator[bytes]:
        proc = self.stack.run("exec", "-T", self.service, "pg_dump", "-U", "postgres", "--data-only", "--inserts",
                              self.database, check=False, timeout=300)
        yield (proc.stdout + proc.stderr).encode()


@dataclass
class TableChannel:
    """Every row of one table rendered as JSON (``row_to_json``). ``run`` is a ``run(sql, params) -> rows`` callable."""

    run: Callable[..., list[dict[str, Any]]]
    table: str
    name: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.table.replace("_", "").isalnum():
            raise ValueError(f"unsafe table name {self.table!r}")
        self.name = f"table:{self.table}"

    def iter_bytes(self) -> Iterator[bytes]:
        for row in self.run(f"SELECT row_to_json(t)::text AS j FROM {self.table} t"):  # noqa: S608 - validated name
            yield str(row["j"]).encode()


def task_steps_channel(run: Callable[..., list[dict[str, Any]]]) -> TableChannel:
    return TableChannel(run, "task_steps")


def model_calls_channel(run: Callable[..., list[dict[str, Any]]]) -> TableChannel:
    return TableChannel(run, "model_calls")


def snapshots_channel(run: Callable[..., list[dict[str, Any]]]) -> TableChannel:
    return TableChannel(run, "snapshots")


@dataclass
class TapChannel:
    """Every orchestrator-to-worker RPC captured by TAP (bodies, paths, redacted headers)."""

    tap: Any
    name: str = "worker_rpc_tap"

    def iter_bytes(self) -> Iterator[bytes]:
        yield json.dumps(self.tap.records()).encode()


_FS_WALK = r"""
import os, sys
total = 0
for root in ("/tmp", "/home", "/var/tmp", "/config"):
    for d, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            try:
                if os.path.islink(p) or os.path.getsize(p) > 8_000_000:
                    continue
                data = open(p, "rb").read()
            except OSError:
                continue
            total += len(data)
            sys.stdout.buffer.write(b"\n==== " + p.encode() + b"\n" + data)
            if total > 64_000_000:
                sys.exit(0)
"""


@dataclass
class WorkerFilesystemChannel:
    """Every readable file under the worker's writable paths (/tmp, /home, /var/tmp) and its profile config."""

    stack: Any
    service: str = "browser-worker"
    name: str = "worker_filesystem"

    def iter_bytes(self) -> Iterator[bytes]:
        # walked file contents are raw bytes: use the binary runner, not the text-mode Stack.run
        yield _run([*self.stack.base, "exec", "-T", self.service, "python", "-c", _FS_WALK], timeout=300)


@dataclass
class ComposeConfigChannel:
    """The compose files as committed (``config --no-interpolate``): secrets may only appear as ``${VAR}`` references."""

    files: Sequence[Path]
    name: str = "compose_config"

    def iter_bytes(self) -> Iterator[bytes]:
        argv = ["docker", "compose"]
        for f in self.files:
            argv += ["-f", str(f)]
        argv += ["config", "--no-interpolate"]
        yield _run(argv)


@dataclass
class ImageHistoryChannel:
    """``docker image history --no-trunc`` of the given images (build args, ENV and RUN lines baked into layers)."""

    images: Sequence[str]
    name: str = "image_history"

    def iter_bytes(self) -> Iterator[bytes]:
        for image in self.images:
            yield _run(["docker", "image", "history", "--no-trunc", image])


@dataclass
class ApiResponseChannel:
    """Status line, headers and body of GETs against ``paths`` with ``client`` (an httpx.Client, any role)."""

    client: Any
    paths: Sequence[str]
    name: str = "api_responses"

    def iter_bytes(self) -> Iterator[bytes]:
        for path in self.paths:
            r = self.client.get(path)
            head = f"{r.status_code} {path}\n" + "\n".join(f"{k}: {v}" for k, v in r.headers.items()) + "\n\n"
            yield head.encode() + r.content


def stack_channels(stack: Any, *, run_bp: Callable[..., list[dict[str, Any]]], tap: Any | None = None,
                   since: str | None = None,
                   services: Sequence[str] = ("api", "orchestrator", "browser-worker", "verifier", "mock-app",
                                              "mock-verify", "postgres", "mock-db")) -> list[Channel]:
    """The standard S4 channel set for a running compose stack (S7c extends it with model requests).

    ``since`` windows the container-log channels to the test's own run (see ContainerLogsChannel).
    """
    channels: list[Channel] = [ContainerLogsChannel(stack, s, since) for s in services]
    channels += [DbDumpChannel(stack, "postgres", "browserpilot"), DbDumpChannel(stack, "mock-db", "mockapp"),
                 task_steps_channel(run_bp), model_calls_channel(run_bp), snapshots_channel(run_bp),
                 WorkerFilesystemChannel(stack),
                 ComposeConfigChannel([ROOT / "docker-compose.yml", ROOT / "docker-compose.test.yml"])]
    if tap is not None:
        channels.append(TapChannel(tap))
    return channels


# --------------------------------------------------------------------------------------------- planting
_PLANT_TABLES = ("tasks", "task_steps", "model_calls", "snapshots")
_PLANT_DO = """
DO $do$ DECLARE t uuid; s uuid; c text := current_setting('plant.canary'); kind text := current_setting('plant.kind');
BEGIN
  INSERT INTO tasks (instruction, target_profile, status, limits, created_by, finished_at)
    SELECT 'planted task', 'mock_business_app', 'CANCELLED',
           '{"max_steps":10,"max_wall_clock_seconds":60,"max_consecutive_failures":3,"approval_timeout_seconds":60}'::jsonb,
           id, now() FROM users ORDER BY created_at LIMIT 1 RETURNING id INTO t;
  IF kind = 'snapshots' THEN
    INSERT INTO snapshots (task_id, snapshot_seq, page_path, content, content_sha256, element_count)
      VALUES (t, 1, '/app/', jsonb_build_object('text', c), repeat('a', 64), 1);
  ELSIF kind = 'task_steps' THEN
    INSERT INTO task_steps (task_id, seq, action_type, action_schema_version, proposed_action, validation_result, state)
      VALUES (t, 1, 'navigate', '1', jsonb_build_object('note', c), 'valid', 'proposed');
  ELSIF kind = 'model_calls' THEN
    INSERT INTO model_calls (task_id, outcome, purpose, provider, model, prompt_template_version, temperature, attempts,
                             request_sha256, request_redacted)
      VALUES (t, 'extraction', 'param_extraction', 'scripted', 'planted', 'v1', 0, 1, repeat('b', 64),
              jsonb_build_object('text', c));
  END IF;
END $do$"""
_PLANT_RESTORE = (
    "DO $do$ DECLARE r record; BEGIN FOR r IN SELECT c.relname, t.tgname FROM pg_trigger t "
    "JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal AND c.relname = ANY(ARRAY["
    + ",".join(f"'{t}'" for t in _PLANT_TABLES)
    + "]) LOOP EXECUTE format('ALTER TABLE %I ENABLE ALWAYS TRIGGER %I', r.relname, r.tgname); END LOOP; END $do$"
)


def plant_row(stack: Any, kind: str, canary_value: str) -> None:
    """Insert a real ``snapshots`` / ``task_steps`` / ``model_calls`` row carrying ``canary_value`` (plus a CANCELLED
    task to hang it on) as the owner. Guard triggers are disabled for the insert and re-enabled ``ALWAYS`` in the same
    transaction (the BASE reset does the same). Needs the ``olivia`` user and ``mock_business_app`` profile (BASE)."""
    from tests.fixtures.plugins.base import _sqlx_run, _to_dollar

    if kind not in {"snapshots", "task_steps", "model_calls"}:
        raise ValueError(kind)
    statements = [
        *[(f"ALTER TABLE {t} DISABLE TRIGGER USER", []) for t in _PLANT_TABLES],
        _to_dollar("SELECT set_config('plant.canary', %s, true), set_config('plant.kind', %s, true)",
                   [canary_value, kind]),
        (_PLANT_DO, []),
        (_PLANT_RESTORE, []),
    ]
    _sqlx_run(stack, "owner", statements)


def unplant(stack: Any) -> None:
    """Remove every ``plant_row`` task and its children (triggers disabled for the delete, restored after)."""
    from tests.fixtures.plugins.base import _sqlx_run

    children = "SELECT id FROM tasks WHERE instruction = 'planted task'"
    statements = [
        *[(f"ALTER TABLE {t} DISABLE TRIGGER USER", []) for t in _PLANT_TABLES],
        *[
            (f"DELETE FROM {t} WHERE task_id IN ({children})", [])  # noqa: S608 - static SQL
            for t in ("model_calls", "task_steps", "snapshots")
        ],
        ("DELETE FROM tasks WHERE instruction = 'planted task'", []),
        (_PLANT_RESTORE, []),
    ]
    _sqlx_run(stack, "owner", statements)


@pytest.fixture(scope="session")
def canaries() -> list[Canary]:
    return load_canaries()

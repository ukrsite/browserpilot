# ruff: noqa: E501
"""SP: scripted-script and WIRE provider switching for the compose stack (plan S7a, QA 2.4 SP/WIRE).

The whole ``tests/fixtures/scripts`` tree is mounted read-only at ``/scripts`` in both the orchestrator and the
wire-mock containers (docker-compose.test.yml). ``sp.use("NEW")`` therefore only needs to force-recreate the
orchestrator with ``BP_ORCH_SCRIPT_PATH=/scripts/new.json`` -- script *names* resolve recursively, so scripts a
later slice adds anywhere under the tree work with no plugin edit. Env-only changes need the recreate (``restart``
keeps the container's original environment); a config hash makes repeated identical switches free.

WIRE: ``sp.wire("anthropic")`` / ``sp.wire("openai_compatible", mode=...)`` point the *real* SDK adapters at the
in-network wire-mock (their default base URL would need egress, which the test stack removed). The mock serves the
same scripted engine and records every request with the auth headers masked -- query the capture through
``sp.wire_records()`` / clear it with ``sp.wire_reset()``.

Session teardown restores the stock tracer_customer/scripted environment after any test that switched, so tests
that never request ``sp`` keep seeing the stack exactly as ``make up-test`` built it (and TAP/kill-style
``restart`` teardowns cannot leak a switched script into later tests).
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = ROOT / "tests" / "fixtures" / "scripts"
CUSTOM_DIR = SCRIPTS_DIR / "custom"

# The environment docker-compose.test.yml interpolates when the shell sets nothing -- i.e. the stock stack.
DEFAULT_ENV: dict[str, str] = {
    "BP_ORCH_PROVIDER": "scripted",
    "BP_ORCH_SCRIPT_PATH": "/scripts/tracer_customer.json",
    "BP_ORCH_MODEL": "",
    "BP_ORCH_ANTHROPIC_BASE_URL": "",
    "BP_ORCH_OPENAI_BASE_URL": "",
    "BP_ORCH_OPENAI_STRUCTURED_MODE": "",
    "BP_ORCH_WORKER_URL": "",
}
WIRE_URL = "http://wire-mock:8090"
_SCRIPT_CACHE: dict[str, Path] = {}


def resolve_script(name: str) -> Path:
    """SP name -> file under the scripts tree. Recursive: S7b/S7c may add script directories without edits."""
    key = name.lower()
    if (p := _SCRIPT_CACHE.get(key)) is not None:
        return p
    cand = sorted(SCRIPTS_DIR.rglob(f"{key}.json"))
    if not cand:
        raise FileNotFoundError(f"SP:{name}: no {key}.json under {SCRIPTS_DIR}")
    # top-level standard scripts win over any same-named file a subdir might add later
    chosen = next((c for c in cand if c.parent == SCRIPTS_DIR), cand[0])
    _SCRIPT_CACHE[key] = chosen
    return chosen


# Runs inside the browser-worker container (its own env carries the RPC token); stdlib only, best effort.
_DRAIN_CONTEXTS = """
import json, os, urllib.request as u
base = "http://127.0.0.1:9000"
headers = {"Authorization": "Bearer " + os.environ.get("BP_WORKER_RPC_TOKEN", "")}
try:
    listed = json.load(u.urlopen(u.Request(base + "/v1/contexts", headers=headers), timeout=10))
    for c in listed:
        req = u.Request(base + "/v1/contexts/" + c["task_id"], headers=headers, method="DELETE")
        try:
            u.urlopen(req, timeout=10).close()
        except Exception:
            pass
except Exception:
    pass
"""


class ScriptSwitch:
    def __init__(self, stack: Any) -> None:
        self._stack = stack
        self._applied: dict[str, str] = dict(DEFAULT_ENV)
        self._dirty = False
        self._wire_port: str | None = None
        # True when the last use()/custom() actually recreated the container (S7b: the hash-skip path means
        # callers cannot tell a switch from a no-op, and a submit during a recreate window can land on the
        # previous instance, whose environment points at a different script -- tests wait on startup recovery
        # only when a recreate happened).
        self.last_recreated = False

    # ------------------------------------------------------------------ internals

    def _recreate(self, env: dict[str, str]) -> None:
        full = {**DEFAULT_ENV, **env}
        if full == self._applied:
            self.last_recreated = False
            return  # hash-compare skip: identical config, container already in that state
        self._drain_worker_contexts()
        proc = subprocess.run(
            [*self._stack.base, "up", "-d", "--no-deps", "--force-recreate", "orchestrator"],
            env={**os.environ, **{k: v for k, v in full.items()}},
            capture_output=True, text=True, cwd=ROOT, timeout=240,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"SP: force-recreate orchestrator failed: {proc.stderr[-2000:]}")
        self._applied = full
        self._dirty = full != DEFAULT_ENV
        self.last_recreated = True

    def _drain_worker_contexts(self) -> None:
        """Delete browser contexts the worker still holds before the orchestrator is force-recreated.

        A context created by a task that is cancelled right before a recreate is never DELETEd (the old
        orchestrator is SIGKILLed first), so the worker answers every later create for that profile with 409
        ``context_busy`` until the idle reaper (~900s) clears it. Draining here makes the switch deterministic.
        Best effort: a failure is ignored, so the recreate and the test that follows still decide the outcome.
        """
        try:
            subprocess.run(
                [*self._stack.base, "exec", "-T", "browser-worker", "python", "-I", "-c", _DRAIN_CONTEXTS],
                capture_output=True, text=True, cwd=ROOT, timeout=60,
            )
        except (subprocess.SubprocessError, OSError):
            pass

    def _wire_base(self) -> str:
        if self._wire_port is None:
            self._wire_port = self._stack.host_port("wire-mock:8090")
        return f"http://{self._wire_port}"

    # ------------------------------------------------------------------ public API

    def use(self, name: str, *, worker_url: str | None = None, **extra_env: str) -> Path:
        """Run the orchestrator with the scripted provider on script ``name`` (SP:<NAME>).

        ``extra_env`` are unprefixed settings names (``LEASE_TTL_SECONDS="5"`` -> ``BP_ORCH_LEASE_TTL_SECONDS``).
        """
        path = resolve_script(name)
        env: dict[str, str] = {"BP_ORCH_PROVIDER": "scripted", "BP_ORCH_SCRIPT_PATH": f"/scripts/{path.relative_to(SCRIPTS_DIR)}"}
        if worker_url:
            env["BP_ORCH_WORKER_URL"] = worker_url
        for k, v in extra_env.items():
            env[k if k.startswith("BP_") else f"BP_ORCH_{k}"] = v
        self._recreate(env)
        return path

    def custom(self, payload: dict[str, Any], *, name: str | None = None) -> Path:
        """Write a per-test script into the (gitignored) custom directory and switch to it (SP:custom)."""
        CUSTOM_DIR.mkdir(exist_ok=True)
        fname = name or f"t-{uuid.uuid4().hex[:12]}"
        path = CUSTOM_DIR / f"{fname}.json"
        path.write_text(json.dumps(payload, indent=2))
        rel = path.relative_to(SCRIPTS_DIR)
        self._recreate({"BP_ORCH_PROVIDER": "scripted", "BP_ORCH_SCRIPT_PATH": f"/scripts/{rel}"})
        return path

    def wire(self, provider: str = "anthropic", *, script: str = "NEW", mode: str = "tools",
             model: str | None = None, clear: bool = True) -> None:
        """Point the real SDK adapter at the wire-mock (WIRE). The mock serves ``script`` and rewinds it."""
        path = resolve_script(script)
        rel = str(path.relative_to(SCRIPTS_DIR))
        r = httpx.post(f"{self._wire_base()}/__wire__/script", json={"name": rel}, timeout=30)
        r.raise_for_status()
        if clear:
            self.wire_clear()
        if provider == "anthropic":
            env = {
                "BP_ORCH_PROVIDER": "anthropic",
                "BP_ORCH_MODEL": model or "wire-mock-claude",
                "BP_ORCH_ANTHROPIC_BASE_URL": WIRE_URL,
            }
        elif provider == "openai_compatible":
            env = {
                "BP_ORCH_PROVIDER": "openai_compatible",
                "BP_ORCH_MODEL": model or "wire-mock-gpt",
                "BP_ORCH_OPENAI_BASE_URL": f"{WIRE_URL}/v1",
                "BP_ORCH_OPENAI_STRUCTURED_MODE": mode,
            }
        else:
            raise ValueError(f"sp.wire: unsupported provider {provider!r}")
        self._recreate({**env, "BP_ORCH_SCRIPT_PATH": ""})

    def wire_records(self, *, since: int = 0) -> list[dict[str, Any]]:
        """Every provider HTTP call the mock saw, oldest first (auth headers masked at record time)."""
        r = httpx.get(f"{self._wire_base()}/__wire__/requests", params={"since": since}, timeout=30)
        r.raise_for_status()
        return r.json()["items"]

    def wire_clear(self) -> None:
        r = httpx.delete(f"{self._wire_base()}/__wire__/requests", timeout=30)
        r.raise_for_status()

    def wire_status(self) -> dict[str, Any]:
        r = httpx.get(f"{self._wire_base()}/__wire__/status", timeout=30)
        r.raise_for_status()
        return r.json()

    def wire_fault(self, mode: str, *, code: int = 503, value: dict[str, Any] | None = None,
                   raw: str | None = None, times: int = 1, when: str = "any") -> None:
        """Arm a wire-mock fault (TC-11.10 status errors, TC-11.11 schema-invalid proposals).

        ``mode`` is ``status`` (HTTP error before the engine answers), ``input`` (replace the proposed tool
        input with ``value``) or ``args`` (OpenAI only: write ``raw`` verbatim as ``function.arguments``).
        ``when`` restricts matching to ``any``/``action``/``extraction`` calls; ``times`` counts matches.
        """
        r = httpx.post(
            f"{self._wire_base()}/__wire__/fault",
            json={"mode": mode, "code": code, "value": value, "raw": raw, "times": times, "when": when},
            timeout=30,
        )
        r.raise_for_status()

    def wire_fault_clear(self) -> None:
        r = httpx.delete(f"{self._wire_base()}/__wire__/fault", timeout=30)
        r.raise_for_status()

    def restore(self) -> None:
        if self._dirty:
            try:  # a fault armed by a failed test must never leak into the stock configuration
                self.wire_fault_clear()
            except Exception:  # noqa: BLE001, S110 - wire-mock may simply not be running in a scripted-only session
                pass
            self._recreate(dict(DEFAULT_ENV))


@pytest.fixture(scope="session")
def sp_state(stack: Any) -> ScriptSwitch:
    switch = ScriptSwitch(stack)
    yield switch
    switch.restore()  # belt-and-braces: nothing outlives the session in a switched config


@pytest.fixture
def sp(sp_state: ScriptSwitch) -> ScriptSwitch:
    """Function-scoped handle: guarantees the stock script state is back before the next test starts."""
    yield sp_state
    sp_state.restore()

# ruff: noqa: E501
"""TC-C.10 + TC-16.10: settings separation — one class per process, foreign secrets never visible (plan C10).

Unit half (no stack): each of the four ``*Settings`` classes is booted from an environment that carries every
other process's secrets; no foreign secret value may appear as an attribute, in ``repr()`` or in the JSON
serialization (SecretStr is masked in both), and each settings module may only reference its own ``BP_*_``
env-prefix literals. The credential ref map is resolved only inside ``worker/secrets.py``.
Deviation note (report): the QA phrase "only worker.secrets calls get_secret_value()" is literal-false for the
service fields (each process resolves its OWN database_url / rpc_token / api_key at startup); the meaningful,
code-true invariant pinned here is that the CREDENTIAL VALUES (``settings.credentials``) are readable only by
``worker.secrets`` — exactly contract C4.

Runtime half (stack): the api and orchestrator containers carry no ``BP_*`` variable belonging to another
process — in particular no credential env vars.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr

BACKEND = Path(__file__).resolve().parents[2] / "backend" / "src" / "browserpilot"

pytestmark = [pytest.mark.unit]

# one distinctive value per secret env var, with an explicit owner process
ENV: dict[str, tuple[str, str]] = {  # name -> (value, owning process)
    "BP_API_DATABASE_URL": ("postgresql+asyncpg://bp_api:own-api-8f01@postgres:5432/browserpilot", "api"),
    "BP_ORCH_DATABASE_URL": ("postgresql+asyncpg://bp_orch:own-orch-8f02@postgres:5432/browserpilot", "orch"),
    "BP_ORCH_WORKER_RPC_TOKEN": ("own-orch-worker-token-8f03", "orch"),
    "BP_ORCH_ANTHROPIC_API_KEY": ("own-orch-anthropic-8f04", "orch"),
    "BP_ORCH_OPENAI_API_KEY": ("own-orch-openai-8f05", "orch"),
    "BP_VERIFIER_DATABASE_URL": ("postgresql+asyncpg://bp_verifier:own-verifier-8f06@postgres:5432/browserpilot",
                                 "verifier"),
    "BP_VERIFIER_API_KEY": ("own-verifier-key-8f07", "verifier"),
    "BP_WORKER_RPC_TOKEN": ("own-worker-token-8f08", "worker"),
    "BP_WORKER_SECRET__MOCK_APP_USERNAME": ("own-wuser-8f09", "worker"),
    "BP_WORKER_SECRET__MOCK_APP_PASSWORD": ("own-wpass-8f10", "worker"),
    "BP_MIGRATE_DATABASE_URL": ("postgresql+asyncpg://bp_owner:own-migrate-8f11@postgres:5432/browserpilot",
                                "migrate"),
}
FULL_ENV = {k: v for k, (v, _) in ENV.items()}
ALL_VALUES = sorted({v for v, _ in ENV.values()}, key=len, reverse=True)

_CLASSES = {
    "api": ("browserpilot.api.settings", "ApiSettings"),
    "orch": ("browserpilot.orchestrator.settings", "OrchestratorSettings"),
    "verifier": ("browserpilot.verifier.settings", "VerifierSettings"),
    "worker": ("browserpilot.worker.settings", "WorkerSettings"),
}


def _boot(process: str) -> BaseModel:
    import importlib

    mod, cls = _CLASSES[process]
    return getattr(importlib.import_module(mod), cls).from_env(dict(FULL_ENV))


def _attr_values(model: BaseModel) -> set[str]:
    def walk(value: Any, out: set[str]) -> None:
        if isinstance(value, SecretStr):
            out.add(value.get_secret_value())
        elif isinstance(value, BaseModel):
            for v in value:
                walk(v, out)
        elif isinstance(value, dict):
            for k, v in value.items():
                out.add(str(k))
                walk(v, out)
        elif isinstance(value, (list, tuple, set)):
            for v in value:
                walk(v, out)
        elif isinstance(value, (str, int, float, bool)):
            out.add(str(value))

    out: set[str] = set()
    for name in model.__class__.model_fields:
        walk(getattr(model, name), out)
    return out


def _foreign(process: str) -> set[str]:
    return {v for v, owner in ENV.values() if owner != process}


@pytest.mark.tc("TC-C.10", "TC-16.10")
def test_foreign_secrets_are_not_attributes() -> None:
    for proc in _CLASSES:
        leaked = _attr_values(_boot(proc)) & _foreign(proc)
        assert not leaked, f"{proc} settings carry foreign secret values: {sorted(leaked)}"


@pytest.mark.tc("TC-C.10", "TC-16.10")
def test_repr_and_json_never_reveal_foreign_or_own_secrets() -> None:
    for proc in _CLASSES:
        s = _boot(proc)
        for surface in (repr(s), str(s), s.model_dump_json(),
                        json.dumps(s.model_dump(mode="json"), default=str)):
            for value in ALL_VALUES:
                assert value not in surface, f"{proc}: {value!r} leaked into {surface[:120]!r}"


@pytest.mark.tc("TC-C.10")
def test_settings_modules_reference_only_their_own_prefix() -> None:
    """No settings module (and no admin CLI, the migrate process) reads a string with another process's env prefix."""
    own = {
        "api/settings.py": "BP_API_",
        "orchestrator/settings.py": "BP_ORCH_",
        "verifier/settings.py": "BP_VERIFIER_",
        "worker/settings.py": "BP_WORKER_",
        "admin/cli.py": "BP_MIGRATE_",
    }
    for rel, prefix in own.items():
        tree = ast.parse((BACKEND / rel).read_text(encoding="utf-8"))
        # docstrings (module/class/function) are prose, not env reads — the only cross-prefix
        # strings outside code are the boundary notes they carry; comments never reach the AST.
        docstrings = {
            id(n.body[0].value)
            for n in ast.walk(tree)
            if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and n.body
            and isinstance(n.body[0], ast.Expr)
            and isinstance(n.body[0].value, ast.Constant)
            and isinstance(n.body[0].value.value, str)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                for name in _ENVNAME_RE.findall(node.value):
                    assert name.startswith(prefix), f"{rel} references {name} (owns {prefix})"


_ENVNAME_RE = re.compile(r"\bBP_(?:API|ORCH|WORKER|VERIFIER|MIGRATE)[A-Z0-9_]*\b")


@pytest.mark.tc("TC-C.10", "TC-16.10")
def test_credential_values_are_resolved_only_by_worker_secrets() -> None:
    """Contract C4: nothing outside worker/settings.py (definition) and worker/secrets.py (SecretStore)
    touches ``settings.credentials`` — the credential VALUES live only in TB2's single reader."""
    allowed = {BACKEND / "worker" / "settings.py", BACKEND / "worker" / "secrets.py"}
    offenders = [
        p.relative_to(BACKEND.parent)
        for p in BACKEND.rglob("*.py")
        if p not in allowed and re.search(r"\.credentials\b", p.read_text(encoding="utf-8"))
    ]
    assert not offenders, f"modules resolving worker credentials: {offenders}"


@pytest.mark.tc("TC-16.10")
@pytest.mark.sec
def test_api_and_orchestrator_containers_have_no_foreign_bp_vars(stack) -> None:
    """Runtime truth of C10: the api and orchestrator containers' environments carry only their own prefix."""
    own = {"api": "BP_API_", "orchestrator": "BP_ORCH_"}
    for service, prefix in own.items():
        out = stack.run("exec", "-T", service, "env").stdout
        keys = [ln.split("=", 1)[0] for ln in out.splitlines() if ln.startswith("BP_")]
        foreign = [k for k in keys if not k.startswith(prefix)]
        assert not foreign, f"{service} container has foreign vars: {foreign}"

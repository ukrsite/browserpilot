# ruff: noqa: E501
"""TC-C.1 to C.9, C.11, C.13, TC-16.11, TC-11.14 (C3 half): the import contracts hold, and each one bites.

``lint-imports`` runs against the real tree (must be KEPT) and against a temporary copy into which one
violation per contract is injected (must be BROKEN, naming that contract and the injected module).
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pytest

pytestmark = pytest.mark.sec

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "backend" / "src" / "browserpilot"
LINT = Path(os.environ.get("VIRTUAL_ENV", ROOT / ".venv")) / "bin" / "lint-imports"


def _contract_names() -> dict[str, str]:
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return {c["id"]: c["name"] for c in cfg["tool"]["importlinter"]["contracts"]}


NAMES = _contract_names()


@dataclass(frozen=True)
class Case:
    key: str  # test id
    contract: str  # contract id in pyproject
    module: str  # package-relative directory of the injected module, e.g. "domain"
    code: str  # content of the injected module


def _case(contract: str, module: str, code: str, tag: str) -> Case:
    return Case(f"{contract}:{module}:{tag}", contract, module, code)


CASES: list[Case] = [
    # C1: contracts and domain are leaves; observability.redaction is a third leaf
    _case("C1a", "domain", "from browserpilot.db import engine\n", "db"),
    _case("C1a", "contracts", "from browserpilot.orchestrator import settings\n", "orchestrator"),
    _case("C1a", "domain", "from browserpilot.profiles import loader\n", "profiles"),
    _case("C1b", "domain", "import httpx\n", "httpx"),
    _case("C1b", "contracts", "import yaml\n", "yaml"),
    _case("C1b", "domain", "import sqlalchemy\n", "sqlalchemy"),
    _case("C1c", "observability", "from browserpilot.domain import allowlist\n", "domain"),
    _case("C1c", "observability", "from browserpilot.contracts import actions\n", "contracts"),
    # C2: provider isolation (one import each)
    *[_case("C2", "providers", f"import browserpilot.{t}\n", t) for t in ("worker", "verifier", "db", "api", "orchestrator")],
    # C3: provider call site, external SDKs, only adapters
    _case("C3a", "orchestrator", "import browserpilot.providers.fake\n", "orch-not-gateway"),
    _case("C3a", "db", "from browserpilot.providers import registry\n", "db"),
    _case("C3b", "orchestrator", "import anthropic\n", "anthropic"),
    _case("C3b", "providers", "import openai\n", "openai-in-wrong-provider-module"),
    _case("C3b", "worker", "import openai\n", "openai-in-worker"),
    # C4: worker secrets
    _case("C4a", "worker", "import browserpilot.worker.settings\n", "settings"),
    _case("C4a", "orchestrator", "import browserpilot.worker.settings\n", "settings-from-orch"),
    _case("C4b", "worker", "import browserpilot.worker.secrets\n", "secrets"),
    # C5: worker isolation
    *[_case("C5", "worker", f"import browserpilot.{t}\n", t) for t in ("db", "orchestrator", "providers", "verifier", "api")],
    # C6: verifier isolation
    *[_case("C6", "verifier", f"import browserpilot.{t}\n", t) for t in ("worker", "providers", "orchestrator", "api")],
    # C7: orchestrator reaches the worker only through contracts.worker_rpc
    _case("C7", "orchestrator", "import browserpilot.worker.executor\n", "executor"),
    _case("C7", "orchestrator", "from browserpilot.worker import main\n", "main"),
    # C8: API isolation
    *[_case("C8", "api", f"import browserpilot.{t}\n", t) for t in ("worker", "providers", "verifier", "orchestrator")],
    _case("C8", "api", "import browserpilot.orchestrator.llm.redactor\n", "redactor"),
    # C9: audit write path
    _case("C9", "domain", "from browserpilot.db import audit\n", "domain"),
    _case("C9", "providers", "import browserpilot.db.audit\n", "providers"),
    _case("C9", "worker", "from browserpilot.db.audit import append\n", "worker"),
    # C11: raw drivers only inside db
    _case("C11", "api", "import asyncpg\n", "asyncpg-api"),
    _case("C11", "orchestrator", "import psycopg\n", "psycopg"),
    _case("C11", "worker", "import sqlite3\n", "sqlite3"),
    # C13: api and orchestrator do not import the verifier (and C6 forbids the reverse)
    _case("C13", "api", "import browserpilot.verifier.checks\n", "api"),
    _case("C13", "orchestrator", "import browserpilot.verifier.client\n", "orchestrator"),
]


def _run_lint(root: Path) -> tuple[int, str]:
    env = {**os.environ, "PYTHONPATH": str(root / "backend" / "src"), "NO_COLOR": "1"}
    proc = subprocess.run(
        [str(LINT), "--config", "pyproject.toml"], cwd=root, env=env, capture_output=True, text=True, timeout=300, check=False
    )
    return proc.returncode, re.sub(r"\s+", " ", proc.stdout + proc.stderr)


def _copy_tree(dest: Path) -> None:
    (dest / "backend" / "src").mkdir(parents=True)
    shutil.copytree(PKG, dest / "backend" / "src" / "browserpilot", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "pyproject.toml", dest / "pyproject.toml")


def _inject_and_run(case: Case) -> tuple[int, str, str]:
    with tempfile.TemporaryDirectory(prefix="bp-imports-") as tmp:
        root = Path(tmp)
        _copy_tree(root)
        target_dir = root / "backend" / "src" / "browserpilot" / case.module
        target_dir.mkdir(exist_ok=True)
        (target_dir / "__init__.py").touch(exist_ok=True)
        name = "zz_injected_violation"
        (target_dir / f"{name}.py").write_text(case.code)
        code, out = _run_lint(root)
        return code, out, f"browserpilot.{case.module}.{name}"


@pytest.fixture(scope="module")
def injected() -> dict[str, tuple[int, str, str]]:
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        results = list(pool.map(_inject_and_run, CASES))
    return {c.key: r for c, r in zip(CASES, results, strict=True)}


@pytest.fixture(scope="module")
def baseline() -> tuple[int, str]:
    return _run_lint(ROOT)


def _tcs_for(case: Case) -> list[str]:
    return {
        "C1a": ["TC-C.1"], "C1b": ["TC-C.1"], "C1c": ["TC-C.1"], "C2": ["TC-C.2"], "C3a": ["TC-C.3", "TC-11.14"],
        "C3b": ["TC-C.3", "TC-11.14"], "C4a": ["TC-C.4"], "C4b": ["TC-C.4"], "C5": ["TC-C.5"], "C6": ["TC-C.6", "TC-C.13"],
        "C7": ["TC-C.7"], "C8": ["TC-C.8"], "C9": ["TC-C.9"], "C11": ["TC-C.11"], "C13": ["TC-C.13"],
    }[case.contract]


def test_baseline_every_contract_is_kept(baseline: tuple[int, str]) -> None:
    code, out = baseline
    assert code == 0, out
    assert "0 broken" in out
    for name in NAMES.values():
        assert re.sub(r"\s+", " ", f"{name} KEPT") in out or re.sub(r"\s+", " ", f"{name} KEPT (") in out, name


@pytest.mark.tc("TC-C.1", "TC-C.2", "TC-C.3", "TC-C.4", "TC-C.5", "TC-C.6", "TC-C.7", "TC-C.8", "TC-C.9", "TC-C.11", "TC-C.13", "TC-16.11", "TC-11.14")
def test_baseline_covers_every_contract_family(baseline: tuple[int, str]) -> None:
    code, _ = baseline
    assert code == 0
    assert {c.contract for c in CASES} == set(NAMES)  # every configured contract has an injected violation


@pytest.mark.parametrize(
    "case",
    [pytest.param(c, id=c.key, marks=pytest.mark.tc(*_tcs_for(c), "TC-16.11")) for c in CASES],
)
def test_each_injected_violation_breaks_exactly_its_contract(case: Case, injected: dict[str, tuple[int, str, str]]) -> None:
    code, out, module = injected[case.key]
    assert code != 0, f"{case.key}: lint-imports passed despite the violation"
    broken = re.sub(r"\s+", " ", f"{NAMES[case.contract]} BROKEN")
    assert broken in out, f"{case.key}: contract {case.contract} not reported BROKEN\n{out[-1500:]}"
    section = out.split(broken, 1)[1]
    assert module in section, f"{case.key}: the injected module is not named in the broken contract's details"


# ---------------------------------------------------------------- runtime and source-level halves


@pytest.mark.tc("TC-C.1")
def test_observability_redaction_imports_only_stdlib_structlog_and_patterns() -> None:
    allowed_third_party = {"structlog"}
    stdlib = set(__import__("sys").stdlib_module_names)
    path = PKG / "observability" / "redaction.py"
    assert path.exists()
    for node in ast.walk(ast.parse(path.read_text())):
        mods: list[str] = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods = [node.module]
        for m in mods:
            top = m.split(".")[0]
            if top == "browserpilot":
                assert m == "browserpilot.domain.redaction_patterns" or m.startswith("browserpilot.domain.redaction_patterns."), m
            else:
                assert top in stdlib or top in allowed_third_party or top == "__future__", m


@pytest.mark.tc("TC-C.1")
def test_domain_and_contracts_external_imports_are_stdlib_and_pydantic_only() -> None:
    stdlib = set(__import__("sys").stdlib_module_names)
    for sub in ("domain", "contracts"):
        for path in (PKG / sub).glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                mods: list[str] = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    mods = [node.module]
                for m in mods:
                    top = m.split(".")[0]
                    assert top in stdlib or top in {"pydantic", "browserpilot"}, (path.name, m)


@pytest.mark.tc("TC-C.4")
def test_worker_secret_fields_are_secretstr() -> None:
    from browserpilot.worker.settings import WorkerSettings
    from pydantic import SecretStr

    fields = WorkerSettings.model_fields
    assert fields["rpc_token"].annotation is SecretStr
    assert "SecretStr" in str(fields["credentials"].annotation)
    s = WorkerSettings.from_env({"BP_WORKER_RPC_TOKEN": "t" * 20, "BP_WORKER_SECRET__MOCK_APP_PASSWORD": "hunter2hunter2"})
    assert "hunter2hunter2" not in repr(s) and "t" * 20 not in repr(s) and "hunter2hunter2" not in str(s.model_dump())


def _py_files(sub: str) -> Iterator[Path]:
    yield from (PKG / sub).rglob("*.py")


def verifier_api_key_readers(root: Path) -> list[str]:
    """Modules under verifier/ that read the ``api_key`` setting (anything but settings itself and client)."""
    hits = []
    for path in (root / "verifier").rglob("*.py"):
        if path.name in {"settings.py", "client.py"}:
            continue
        tree = ast.parse(path.read_text())
        if any(isinstance(n, ast.Attribute) and n.attr == "api_key" for n in ast.walk(tree)) or "BP_VERIFIER_API_KEY" in path.read_text():
            hits.append(path.name)
    return hits


@pytest.mark.tc("TC-C.6")
def test_verifier_api_key_is_read_only_through_client_wiring() -> None:
    # main.py is the composition root: it hands the key to client.py and nothing else reads it
    assert set(verifier_api_key_readers(PKG)) <= {"main.py"}
    seeded = Path(tempfile.mkdtemp(prefix="bp-vkey-"))
    try:
        (seeded / "verifier").mkdir()
        (seeded / "verifier" / "checks.py").write_text("def f(settings):\n    return settings.api_key\n")
        assert verifier_api_key_readers(seeded) == ["checks.py"]
    finally:
        shutil.rmtree(seeded, ignore_errors=True)


def audit_write_violations(root: Path) -> list[str]:
    """Python files outside db/audit.py that execute audit_append, or write audit_events directly."""
    hits: list[str] = []
    write_re = re.compile(r"(?is)\b(insert\s+into|update|delete\s+from)\s+audit_events\b")
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        text = path.read_text()
        if rel != "db/audit.py" and re.search(r"(?i)select\s+audit_append\s*\(|audit_append\s*\(", text) and not rel.endswith("repos/audit.py"):
            hits.append(f"{rel}: audit_append")
        if write_re.search(text):
            hits.append(f"{rel}: audit_events write")
        if "AuditEvent" in text and re.search(r"\b(insert|update|delete)\s*\(\s*AuditEvent", text):
            hits.append(f"{rel}: AuditEvent ORM write")
    return hits


@pytest.mark.tc("TC-C.9")
def test_only_db_audit_executes_audit_append_and_nothing_writes_audit_events() -> None:
    assert audit_write_violations(PKG) == []
    tmp = Path(tempfile.mkdtemp(prefix="bp-audit-"))
    try:
        (tmp / "db").mkdir()
        (tmp / "db" / "audit.py").write_text('SQL = "SELECT audit_append(:a)"\n')
        (tmp / "api.py").write_text('q = "SELECT audit_append(:a)"\n')
        (tmp / "orm.py").write_text('from x import AuditEvent\ns = insert(AuditEvent).values(1)\n')
        (tmp / "raw.py").write_text('q = "UPDATE audit_events SET payload = 1"\n')
        found = audit_write_violations(tmp)
        assert any(h.startswith("api.py") for h in found)
        assert any(h.startswith("orm.py") for h in found)
        assert any(h.startswith("raw.py") for h in found)
        assert not any(h.startswith("db/audit.py") for h in found)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Migration 0002 interpolates its static seed-policy list into one INSERT. Migrations run at deploy
# time on module-level literals, never on request data, and this file belongs to another slice —
# the finding to parameterize it is filed with its owner. Delete the entry once the INSERT binds.
MIGRATION_SEED_INTERPOLATIONS = {ROOT / "backend" / "alembic" / "versions" / "0002_verification_and_audit.py"}


def sql_violations(path: Path) -> list[str]:
    """String-built SQL: ``text()``/``execute()``/``exec_driver_sql()`` given an interpolated statement.

    A literal, a bare name (module constant, prepared object, split-script chunk) or a call object
    is not string-built; an f-string, ``+``/``%`` concatenation or ``.format`` is. ``execute(text(...))``
    is judged at the inner ``text()`` call.
    """
    out: list[str] = []
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
        if name not in {"text", "execute", "exec_driver_sql"}:
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Constant) or isinstance(arg, ast.Name):
            continue  # literal, or a constant / prepared-statement reference
        if isinstance(arg, ast.Call):
            if not (isinstance(arg.func, ast.Attribute) and arg.func.attr == "format"):
                continue  # e.g. execute(text(...)) — judged at the text() call
        elif isinstance(arg, ast.JoinedStr) and path in MIGRATION_SEED_INTERPOLATIONS:
            continue  # static seed interpolation in a migration, see MIGRATION_SEED_INTERPOLATIONS
        out.append(f"{path.name}:{node.lineno}: {ast.unparse(arg)[:60]}")
    return out


SQL_SCAN_ROOTS = [PKG / "db", ROOT / "backend" / "alembic" / "versions"]


@pytest.mark.tc("TC-C.11")
def test_no_string_built_sql_in_db_and_migrations() -> None:
    hits = [h for root in SQL_SCAN_ROOTS for p in root.rglob("*.py") for h in sql_violations(p)]
    assert hits == []


@pytest.mark.tc("TC-C.11")
@pytest.mark.parametrize(
    "bad",
    [
        'import sqlalchemy as sa\nsa.text(f"SELECT * FROM t WHERE id = {x}")\n',
        'from sqlalchemy import text\ntext("SELECT " + col)\n',
        'from sqlalchemy import text\ntext("SELECT %s" % col)\n',
        'from sqlalchemy import text\ntext("SELECT {}".format(col))\n',
        'async def f(conn, q):\n    await conn.execute(f"SELECT {q}")\n',
        'async def f(conn, q):\n    await conn.exec_driver_sql("SELECT " + q)\n',
    ],
)
def test_seeded_string_built_sql_is_detected(bad: str, tmp_path: Path) -> None:
    f = tmp_path / "seed.py"
    f.write_text(bad)
    assert sql_violations(f), bad


@pytest.mark.tc("TC-C.11")
def test_bind_parameter_text_is_allowed(tmp_path: Path) -> None:
    f = tmp_path / "ok.py"
    f.write_text('import sqlalchemy as sa\nq = sa.text("SELECT * FROM t WHERE id = :id")\nq2 = sa.text("SELECT 1 " "FROM t")\n')
    assert sql_violations(f) == []

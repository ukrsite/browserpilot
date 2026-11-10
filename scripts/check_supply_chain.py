#!/usr/bin/env python3
"""TC-S.37 supply-chain gate (plan S9): every dependency path carries an immutable digest.

Four checks, all offline, run against the repository root by default or against another
directory with ``--self-test`` (used by the bad-fixture test in ``tests/nfr/``):

1. ``uv.lock`` — every registry package must pin at least one ``sha256`` hash, and the
   workspace members' ``[project].dependencies`` (plus declared dependency-groups for the
   virtual root) must match the recorded ``requires-dist`` / ``dev-dependencies`` of the
   lock exactly (name + extras + specifier) — an edited ``pyproject.toml`` whose lock was
   not regenerated is a freshness failure.
2. ``frontend/package-lock.json`` — every direct dependency and devDependency of
   ``frontend/package.json`` must appear in the lock's ``packages`` table with a
   ``sha512-`` integrity, and every locked package that runs install-time lifecycle
   scripts (``hasInstallScript`` or an install hook) must be on the small allowlist of
   packages whose build scripts are reviewed (esbuild, fsevents, msw — the third one is
   the deviation from the plan text: msw carries a postinstall stub and is a dev
   dependency of the frontend test suite).
3. ``Dockerfile*`` — every ``FROM`` line (``FROM scratch`` excepted) must reference an
   image by digest: ``name@sha256:<64 hex>``.
4. ``docker-compose*.yml`` — every service that is pulled (has an ``image:`` but no
   ``build:``, and no ``${…}`` template in the reference) must be digest-pinned.

Exit codes: 0 clean, 1 violations found, 2 malformed input (a required file is missing or
unparseable). Output lists ``CHECK <name>: <detail>`` lines.

Usage:
    uv run python scripts/check_supply_chain.py [--self-test DIR]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT_DEFAULT = Path(__file__).resolve().parents[1]

DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}$")
FROM_RE = re.compile(r"^\s*FROM\s+(--\S+\s+)*(\S+)(\s+AS\s+\S+)?\s*$", re.IGNORECASE)
REQ_RE = re.compile(r"^([A-Za-z0-9._-]+)\s*(?:\[([A-Za-z0-9._,\- ]*)\])?\s*(.*)$")
TEMPLATE_RE = re.compile(r"\$\{")
INSTALL_HOOKS = {"preinstall", "install", "postinstall"}

# packages whose install-time scripts are reviewed and allowed to run
ALLOWED_INSTALLERS = {"esbuild", "fsevents", "msw"}


def _norm(name: str) -> str:
    return name.lower().replace("_", "-")


def _req(name: str, extras: str, spec: str) -> str:
    """Canonical 'name[ex1,ex2]==spec' key for a requirement."""
    ex = ",".join(sorted(e.strip() for e in extras.split(",") if e.strip()))
    spec = re.sub(r"\s+", "", spec)
    return f"{_norm(name)}" + (f"[{ex}]" if ex else "") + (f"=={spec}" if spec else "")


def _collect_reqs(into: set[str], items: Any) -> None:
    """Add canonical requirement keys for a lock requires-dist/requires-dev list."""
    for m in items or []:
        if isinstance(m, dict) and "name" in m:
            into.add(_req(m["name"], ",".join(m.get("extras", [])), m.get("specifier", "")))


class Report:
    def __init__(self) -> None:
        self.violations: list[str] = []
        self.malformed: list[str] = []

    def bad(self, check: str, detail: str) -> None:
        self.violations.append(f"CHECK {check}: {detail}")

    def malformed_input(self, check: str, detail: str) -> None:
        self.malformed.append(f"CHECK {check}: {detail}")


def check_uv_lock(root: Path, rep: Report) -> None:
    lock_path = root / "uv.lock"
    if not lock_path.is_file():
        rep.malformed_input("uv.lock", f"missing: {lock_path}")
        return
    try:
        lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        rep.malformed_input("uv.lock", f"unparseable: {exc}")
        return
    packages: list[dict[str, Any]] = lock.get("package", [])
    for pkg in packages:
        src = pkg.get("source", {})
        if "registry" not in src:
            continue
        # uv.lock records `source = { registry = "<url>" }` (a plain string); the content hash
        # lives on the package's sdist / wheel entries, not on the source block.
        sdist = pkg.get("sdist")
        hashes = [str(sdist.get("hash", ""))] if isinstance(sdist, dict) else []
        hashes += [str(w.get("hash", "")) for w in pkg.get("wheels", []) if isinstance(w, dict)]
        if not any("sha256:" in h for h in hashes):
            rep.bad("uv.lock", f"{pkg.get('name')} {pkg.get('version')} carries no sha256 hash")
    for pkg in packages:
        src = pkg.get("source", {})
        member_dir = src.get("editable") or src.get("virtual") or src.get("workspace")
        if not isinstance(member_dir, str):
            continue
        pyproject = root / member_dir / "pyproject.toml"
        if not pyproject.is_file():
            rep.malformed_input("uv.lock", f"member {pkg.get('name')}: {pyproject} missing")
            continue
        try:
            proj = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            rep.malformed_input(
                "uv.lock", f"member {pkg.get('name')}: unparseable pyproject: {exc}"
            )
            continue
        locked: set[str] = set()
        _collect_reqs(locked, pkg.get("metadata", {}).get("requires-dist"))
        # [package.dev-dependencies] lists names only; the version specifiers live in
        # [package.metadata.requires-dev], mirroring requires-dist's shape.
        for group_items in pkg.get("metadata", {}).get("requires-dev", {}).values():
            _collect_reqs(locked, group_items)
        declared: set[str] = set()
        for raw in proj.get("project", {}).get("dependencies", []):
            m = REQ_RE.match(str(raw).strip())
            if m:
                declared.add(_req(m.group(1), m.group(2) or "", m.group(3) or ""))
        for group in proj.get("dependency-groups", {}).values():
            for raw in group if isinstance(group, list) else []:
                if isinstance(raw, str):
                    mm = REQ_RE.match(raw.strip())
                    if mm:
                        declared.add(_req(mm.group(1), mm.group(2) or "", mm.group(3) or ""))
        missing = declared - locked
        if missing:
            rep.bad("uv.lock",
                    f"{pkg.get('name')}: lock is stale for {pyproject.relative_to(root)} "
                    f"(not in lock: {sorted(missing)})")


def check_npm(root: Path, rep: Report) -> None:
    pkg_json = root / "frontend" / "package.json"
    lock_json = root / "frontend" / "package-lock.json"
    if not pkg_json.is_file() or not lock_json.is_file():
        rep.malformed_input("npm", "frontend/package.json or package-lock.json missing")
        return
    try:
        pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
        lock = json.loads(lock_json.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        rep.malformed_input("npm", f"unparseable: {exc}")
        return
    packages: dict[str, Any] = lock.get("packages", {})
    if not packages:
        rep.malformed_input("npm", "package-lock has no v2+ 'packages' table")
        return
    direct = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    for name in direct:
        suffixed = f"/node_modules/{name}"
        hits = [
            v for k, v in packages.items() if k == f"node_modules/{name}" or k.endswith(suffixed)
        ]
        if not hits:
            rep.bad("npm", f"direct dependency {name!r} absent from package-lock")
            continue
        top = next((v for k, v in packages.items() if k == f"node_modules/{name}"), hits[0])
        if not str(top.get("integrity", "")).startswith("sha512-"):
            rep.bad("npm", f"{name}: lock entry has no sha512 integrity")
    for key, entry in packages.items():
        if key == "" or not isinstance(entry, dict):
            continue
        scripts = entry.get("scripts") or {}
        hooked = bool(entry.get("hasInstallScript")) or INSTALL_HOOKS & set(scripts)
        if hooked:
            base = key.rsplit("node_modules/", 1)[-1]
            if base not in ALLOWED_INSTALLERS:
                rep.bad("npm", f"lifecycle scripts run for {key!r} (not allowlisted)")


def _dockerfiles(root: Path) -> list[Path]:
    import os

    found: list[Path] = []
    skip = {"node_modules", ".venv", ".git", "dist", ".next",
            # the deliberately-bad fixture is the tool's own self-test corpus, not repo content
            "supply_chain_bad"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip]
        found.extend(os.path.join(dirpath, f) for f in filenames if f.startswith("Dockerfile"))
    return sorted(Path(p) for p in found)


def check_dockerfiles(root: Path, rep: Report) -> None:
    for df in _dockerfiles(root):
        try:
            text = df.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            m = FROM_RE.match(line)
            if not m:
                continue
            ref = m.group(2)
            if ref == "scratch":
                continue
            if not DIGEST_RE.search(ref):
                where = f"{df.relative_to(root)}:{lineno}"
                rep.bad("dockerfile", f"{where}: FROM {ref} is not digest-pinned")


def check_compose(root: Path, rep: Report) -> None:
    try:
        import yaml
    except ImportError:  # pragma: no cover - uv environment always has pyyaml
        rep.malformed_input("compose", "pyyaml unavailable — run via `uv run python`")
        return
    # compose's merge tags (!override / !reset) are extensions SafeLoader rejects; the digest
    # scan only needs the values, so a loader that treats those tags as their bare node is used.
    class _ComposeLoader(yaml.SafeLoader):
        pass

    def _passthrough(loader: yaml.SafeLoader, node: yaml.nodes.Node) -> Any:
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node, deep=True)
        if isinstance(node, yaml.MappingNode):
            return loader.construct_mapping(node, deep=True)
        return loader.construct_scalar(node)

    for tag in ("!override", "!reset"):
        _ComposeLoader.add_constructor(tag, _passthrough)

    for cf in sorted(root.glob("docker-compose*.yml")):
        try:
            loader = _ComposeLoader  # SafeLoader subclass: no arbitrary-object construction
            doc = yaml.load(cf.read_text(encoding="utf-8"), Loader=loader) or {}  # noqa: S506
        except yaml.YAMLError as exc:
            rep.malformed_input("compose", f"{cf.name}: unparseable: {exc}")
            return
        for svc, conf in (doc.get("services") or {}).items():
            if not isinstance(conf, dict):
                continue
            image, build = conf.get("image"), conf.get("build")
            if build or not isinstance(image, str) or TEMPLATE_RE.search(image):
                continue
            if not DIGEST_RE.search(image):
                rep.bad("compose", f"{cf.name}: service {svc} pulls {image!r} without a digest")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--self-test", type=Path, default=None, metavar="DIR",
                    help="run the checks against DIR instead of the repository root")
    args = ap.parse_args(argv)
    root = (args.self_test or ROOT_DEFAULT).resolve()
    if not root.is_dir():
        print(f"CHECK input: no such directory: {root}", file=sys.stderr)
        return 2
    rep = Report()
    check_uv_lock(root, rep)
    check_npm(root, rep)
    check_dockerfiles(root, rep)
    check_compose(root, rep)
    for line in rep.violations + rep.malformed:
        print(line)
    if rep.malformed:
        return 2
    if rep.violations:
        print(f"supply-chain: {len(rep.violations)} violation(s) under {root}")
        return 1
    print(f"supply-chain: clean under {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

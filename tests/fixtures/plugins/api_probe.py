"""S7a helper plugin: probe root-level API endpoints (/health, /ready) inside the stack.

The compose edge (the frontend's same-origin rewrite) proxies only ``/api/``, and the api container publishes no host
port, so an edge client cannot see the unauthenticated root health endpoints that the INT-tier liveness TCs
(TC-26.x, TC-24.6/24.7) must assert on. ``api_probe("/ready")`` runs one GET *inside* the api container and
returns ``(status_code, parsed_json_or_text)``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

_HELPER = r"""
import httpx, json, sys
r = httpx.get("http://127.0.0.1:8000" + sys.argv[1], timeout=15)
try:
    body = r.json()
except Exception:
    body = r.text
print("APIPROBE" + json.dumps({"status": r.status_code, "body": body}))
"""


@pytest.fixture(scope="session")
def api_probe(stack) -> Callable[[str], tuple[int, Any]]:
    def run(path: str) -> tuple[int, Any]:
        proc = stack.run("exec", "-T", "api", "python", "-c", _HELPER, path, check=False)
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("APIPROBE")), None)
        if proc.returncode != 0 or line is None:
            raise RuntimeError(f"api probe {path} failed ({proc.returncode}): {proc.stderr[-800:]}")
        d: dict[str, Any] = json.loads(line[len("APIPROBE") :])
        status: int = d["status"]
        return status, d["body"]

    return run

# ruff: noqa: E501
"""Worker-baseline recorder for ui-modernization S8 (EC1 groundwork for UC-10) — a PRODUCER, no TC tags.

The CHECKING half lives in S9 (TC-10.3 / TC-10.9 own the assertions); this file only writes the
baseline artifact committed with the feature. Run under ``BP_BASELINE_MODE=record`` with an
absolute ``BP_BASELINE_OUT`` path, from the BASE worktree checkout (code source at 58e14d6) against
its own compose stack — running the branch code against the base tree's services records what the
OLD code produced, which is exactly the frozen reference S9 diffs against.

What it records into ``worker.json``:
  dom        — per mock page (the 7 capture pages, no login): the RAW ``EXTRACT_JS`` walk result
               in the worker's frozen 1280x800 context — the visible-node tag/kind/text sequence
               with ``data-bp-ref`` stamps and page info (QA line 188 / TC-10.3). Executed inside
               the ``browser-worker`` container via ``docker compose exec`` because that is the
               only place the real Chromium + the repository-owned extract script live together
               (plan-critic loop 4, BLOCKER-2: a host script cannot reach these internals).
  acme_run   — one scripted EXIST (Acme Plumbing job + draft invoice) run through the SP fixture:
               the task-steps sequence, audit event sequence, approvals rows, task params/terminal
               state and the mock-side row delta, each with volatile identifiers normalised away
               (uuids/hashes/timestamps) so the restyle-vs-base diff stays meaningful (TC-10.9).

Deliberately NO timestamps in the artifact: every capture is the same deterministic state.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("BP_BASELINE_MODE") != "record",
        reason="recorder only — run under BP_BASELINE_MODE=record from the base worktree; "
        "S9's TC-10.3/TC-10.9 own the checking",
    ),
    pytest.mark.skipif(
        not os.environ.get("COMPOSE_PROJECT_NAME"),
        reason="needs a compose stack (COMPOSE_PROJECT_NAME, plan decision D-4)",
    ),
]

ROOT = Path(__file__).resolve().parents[2]

MOCK_PAGES = [
    ("mock_dashboard", "/app/"),
    ("mock_customers", "/app/customers"),
    ("mock_customers_detail", "/app/customers/1"),
    ("mock_jobs", "/app/jobs"),
    ("mock_jobs_detail", "/app/jobs/1"),
    ("mock_invoices", "/app/invoices"),
    ("mock_invoices_detail", "/app/invoices/1"),
]

# uuids, sha256 digests and ISO timestamps are the volatile identifiers of an otherwise
# deterministic run (same normalisation family as tests/integration/scan/test_determinism.py,
# WITHOUT the digit collapse — the literals that make this run deterministic are amounts and refs).
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_HEX = re.compile(r"\b[0-9a-f]{64}\b")
_TS = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(\+\d{2}:\d{2}|Z)?")


def _norm(obj: Any) -> str:
    s = json.dumps(obj, sort_keys=True, default=str)
    s = _UUID.sub("U", s)
    s = _HEX.sub("H", s)
    return _TS.sub("T", s)


# Runs inside the browser-worker container (stdin to `python -`). It imports the repository's own
# extract script and launch options so the captured inventory IS the worker's view, not a reimplementation.
_DOM_SCRIPT = r"""
import asyncio, json, os, sys
from playwright.async_api import async_playwright

import browserpilot.worker.sanitizer.rules as rules
from browserpilot.worker.contexts import build_launch_options
from browserpilot.worker.sanitizer.extract import EXTRACT_JS
from browserpilot.worker.settings import WorkerSettings

# The baseline must carry the worker's OWN launch options, not a guess: the test stack runs the
# worker container as uid 10001 with BP_WORKER_NO_SANDBOX="true" (docker-compose.yml), so the
# flag is read from WorkerSettings.from_env() — identical to what worker/main.py hands the browser.
_SETTINGS = WorkerSettings.from_env()

BASE = os.environ["MOCK_URL"]
CFG = {
    "seq": 1,
    "drop": list(rules.DROP_TAGS),
    "credential": list(rules.CREDENTIAL_AUTOCOMPLETE),
    "maxNodes": rules.MAX_NODES,
    "maxDepth": rules.MAX_DEPTH,
    "maxChars": rules.MAX_TOTAL_CHARS,
    "maxCols": rules.MAX_TABLE_COLS,
    "maxRows": rules.MAX_TABLE_ROWS,
    "maxQuery": rules.MAX_QUERY_ITEMS,
}
PAGES = json.loads(os.environ["PAGES"])

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            **build_launch_options({"mock-app"}, headless=_SETTINGS.headless, no_sandbox=_SETTINGS.no_sandbox)
        )
        ctx = await browser.new_context(viewport={"width": 1280, "height": 800})
        page = await ctx.new_page()
        await page.goto(BASE + "/app/login", wait_until="load")
        await page.fill("#username", os.environ["MOCK_USER"])
        await page.fill("#password", os.environ["MOCK_PW"])
        await page.click("button[type=submit]")
        await page.wait_for_url("**/app/**", timeout=20000)
        out = {}
        for slug, path in PAGES:
            await page.goto(BASE + path, wait_until="load")
            try:
                await page.wait_for_load_state("networkidle", timeout=4000)
            except Exception:
                pass
            out[slug] = await page.evaluate(EXTRACT_JS, CFG)
        await browser.close()
        print(":::" + json.dumps(out))

asyncio.run(main())
"""


def _tree_commit() -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_record_worker_baseline(stack, operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """bp_base already ran (operator_client): both databases sit at the migration baseline seed."""
    from tests.integration.core.test_provider_wire_runs import EXIST_JOBS, approve_run
    from tests.integration.scan import runner

    out_path = Path(
        os.environ.get("BP_BASELINE_OUT")
        or ROOT / "docs" / "design" / "ui-modernization" / "baselines" / "worker.json"
    ).resolve()

    # ── DOM inventory (before the run mutates mock rows) ────────────────────────────────────────
    exec_args = [
        "exec", "-T",
        "-e", "MOCK_URL=http://mock-app:8081",
        "-e", "PAGES=" + json.dumps(MOCK_PAGES),
        "browser-worker", "python", "-",
    ]
    # Credentials ride stdin (project convention: --password-stdin, base.py _ensure_users), never
    # argv: `-e VAR=value` is visible in host process listings while the exec runs.
    cred = (
        "import os; os.environ.update("
        + json.dumps(
            {
                "MOCK_USER": stack.env["MOCK_APP_WORKER_USERNAME"],
                "MOCK_PW": stack.env["MOCK_APP_WORKER_PASSWORD"],
            }
        )
        + ")\n"
    )
    proc = stack.run(*exec_args, input=cred + _DOM_SCRIPT, timeout=180)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith(":::")]
    assert line, f"worker DOM walk produced no result line:\n{proc.stdout[-2000:]}{proc.stderr[-2000:]}"
    dom = json.loads(line[-1][3:])
    assert set(dom) == {slug for slug, _ in MOCK_PAGES}, "DOM inventory missing pages"
    for slug, raw in dom.items():
        assert raw["nodes"], f"vacuous DOM inventory for {slug} (no visible nodes)"

    # ── scripted Acme run ───────────────────────────────────────────────────────────────────────
    sp.use("EXIST")
    before = mock_api.counts()
    task_id = runner.submit(operator_client, EXIST_JOBS)
    final = approve_run(operator_client, task_id)
    assert final["status"] == "SUCCEEDED", final
    after = mock_api.counts()

    run = sqlx("owner")
    steps = run(
        "SELECT seq, action_type, validation_result, policy_class, state, proposed_action"
        " FROM task_steps WHERE task_id = %s ORDER BY seq",
        [task_id],
    )
    audit = run(
        "SELECT seq, actor, event_type, payload FROM audit_events WHERE task_id = %s"
        " ORDER BY chain_id, seq",
        [task_id],
    )
    approvals = run(
        "SELECT kind, status, payload, action_payload_hash FROM approvals WHERE task_id = %s"
        " ORDER BY requested_at, id",
        [task_id],
    )
    task_row = run("SELECT params, status FROM tasks WHERE id = %s", [task_id])[0]
    assert steps and audit, "empty trace (vacuous baseline)"

    doc = {
        "schema_version": "1",
        "kind": "worker-baseline",
        "recorded_from_commit": _tree_commit(),
        "dom": {
            "viewport": [1280, 800],
            "extract": "browserpilot.worker.sanitizer.extract.EXTRACT_JS (repository-owned, cfg caps below)",
            "cfg": {
                "maxNodes": 400, "maxDepth": 12, "maxChars": 20000,
                "maxCols": 12, "maxRows": 50, "maxQuery": 5, "seq": 1,
            },
            "pages": dom,
        },
        "acme_run": {
            "script": "EXIST",
            "instruction": EXIST_JOBS,
            "terminal_state": task_row["status"],
            "params": _norm(task_row["params"]),
            "steps": [_norm(dict(s)) for s in steps],
            "audit": [_norm(dict(a)) for a in audit],
            "audit_event_types": [a["event_type"] for a in audit],
            "approvals": [_norm(dict(ap)) for ap in approvals],
            "mock_delta": {k: after[k] - before[k] for k in after if isinstance(after[k], int)},
        },
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, indent=1, sort_keys=False) + "\n")
    print(f"worker baseline written: {out_path} ({out_path.stat().st_size} bytes)")

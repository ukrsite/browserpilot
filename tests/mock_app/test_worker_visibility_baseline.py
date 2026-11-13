# ruff: noqa: E501
"""Worker-baseline CHECKER for ui-modernization S9 (TC-10.3 / TC-10.9 — the runtime halves of UC-10).

The producer (``tests/tooling/test_worker_baseline.py``, S8) recorded ``worker.json`` from the BASE
worktree (code at 58e14d6) against its own stack; the committed artifact under
``docs/design/ui-modernization/baselines/`` is therefore the frozen reference. These cases replay
the identical mechanics against the BRANCH stack and require a zero-diff (QA TC-10.3 / TC-10.9;
FR-80 / NFR-24 — plan-critic loop 4, BLOCKER-2: the walk and the scripted run must go through the
in-repo fixtures, not an ad-hoc host script). Any diff is a DEFECT: the restyle must not flip
computed visibility of any existing node (TC-10.3) and must not perturb the deterministic run
(TC-10.9, mvp NFR-12 preserved). The mvp determinism leg itself runs UNMODIFIED as the slice's
separate evidence leg; its file is pinned zero-diff to base here.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.tooling.test_worker_baseline import _DOM_SCRIPT, MOCK_PAGES, _norm

pytestmark = pytest.mark.int

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "docs" / "design" / "ui-modernization" / "baselines" / "worker.json"
BASE_COMMIT = "58e14d6"

# Volatile identifiers beyond the recorder's uuid/hex/timestamp family: the compose test stack
# publishes Docker-assigned HOST ports (plan D-4), which must never leak into a compared payload.
_PORT = re.compile(r"(?<=\W)(?:mock-app|frontend|localhost|127\.0\.0\.1|0\.0\.0\.0):\d+")


def _norm2(obj: Any) -> str:
    return _norm_s(_norm(obj))


def _norm_s(s: str) -> str:
    # the baseline strings were normalized at record time WITHOUT the port rule; apply it to both
    # sides so a Docker-assigned host port in either payload never becomes a phantom diff.
    return _PORT.sub(lambda m: m.group(0).rsplit(":", 1)[0] + ":PORT", s)


def _baseline() -> dict[str, Any]:
    assert BASELINE.exists(), f"worker baseline missing at {BASELINE} (produced in S8)"
    return json.loads(BASELINE.read_text())


def _expect_zero_diff(path: str) -> None:
    proc = subprocess.run(
        ["git", "diff", BASE_COMMIT, "--exit-code", "--", path],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, f"{path} must be byte-identical to base {BASE_COMMIT}: {proc.stdout[:800]}"


# ───────────────────────────────────────────────────────────────────────────────── TC-10.3 ──


@pytest.mark.tc("TC-10.3")
def test_worker_dom_inventory_equals_base(stack, mock_api) -> None:
    """The mock app's restyle must not flip computed visibility of any node the worker's own
    extract walk sees (QA TC-10.3; mock_api resets the DB to the seed state the baseline was
    recorded from — the walk is order-independent)."""
    counts = mock_api.counts()  # fixture effect: mock DB reset to the seeded state the baseline came from
    assert isinstance(counts, dict) and counts, "mock_api reset/count plumbing unavailable"

    base = _baseline()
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

    assert set(dom) == set(base["dom"]["pages"]), "page inventory differs from base"
    for slug, raw in dom.items():
        assert raw["nodes"], f"vacuous DOM inventory for {slug} (no visible nodes)"
        want = base["dom"]["pages"][slug]
        assert raw["page"]["path"] == want["page"]["path"], f"{slug}: page path drifted"
        assert raw["page"]["title"] == want["page"]["title"], f"{slug}: page title drifted"
        assert bool(raw["truncated"]) == bool(want["truncated"]), f"{slug}: truncation state drifted"
        assert len(raw["nodes"]) == len(want["nodes"]), (
            f"{slug}: node count drifted ({len(raw['nodes'])} vs baseline {len(want['nodes'])}) "
            "— the restyle flipped visibility of an existing node or added a visible one"
        )
        cur, ref = raw["nodes"], want["nodes"]
        for i, (a, b) in enumerate(zip(cur, ref, strict=True)):
            assert _norm2(a) == _norm2(b), (
                f"{slug}: visible-node sequence differs at #{i} "
                f"(tag/role/text or data-bp-ref): current={json.dumps(a)[:220]} baseline={json.dumps(b)[:220]}"
            )
    # the artifact's own cfg/viewport describe the frozen capture context
    assert base["dom"]["viewport"] == [1280, 800]


# ───────────────────────────────────────────────────────────────────────────────── TC-10.9 ──


@pytest.mark.tc("TC-10.9")
def test_scripted_acme_run_equals_base(stack, operator_client: httpx.Client, sqlx, sp, mock_api) -> None:
    """Full scripted Acme run against the restyled mock app: task steps, DB rows, approvals and the
    audit event-type sequence must equal the base-58e14d6 recording; the task must reach
    SUCCEEDED through the unchanged VERIFYING path (TC-10.9 / NFR-24; mvp NFR-12 determinism)."""
    _expect_zero_diff("tests/integration/scan/test_determinism.py")  # the mvp leg runs UNMODIFIED
    from tests.integration.core.test_provider_wire_runs import EXIST_JOBS, approve_run
    from tests.integration.scan import runner

    base = _baseline()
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
    assert steps and audit, "empty trace (vacuous check)"

    bar = base["acme_run"]
    assert bar["instruction"] == EXIST_JOBS, "baseline records a different instruction"
    assert task_row["status"] == bar["terminal_state"] == "SUCCEEDED"
    assert _norm2(task_row["params"]) == _norm_s(bar["params"]), "task params drifted from the base run"
    assert [_norm2(dict(s)) for s in steps] == [_norm_s(x) for x in bar["steps"]], (
        "step sequence differs from the base recording (the restyle must not perturb it)"
    )
    assert [_norm2(dict(a)) for a in audit] == [_norm_s(x) for x in bar["audit"]], (
        "audit event sequence (incl. payloads) differs from the base recording"
    )
    assert [a["event_type"] for a in audit] == bar["audit_event_types"], (
        "audit event-TYPE sequence differs from the base recording"
    )
    assert "verification.completed" in [a["event_type"] for a in audit], (
        "task did not pass through the unchanged verifier path"
    )
    assert [_norm2(dict(ap)) for ap in approvals] == [_norm_s(x) for x in bar["approvals"]], (
        "approval rows differ from the base recording"
    )
    delta = {k: after[k] - before[k] for k in after if isinstance(after[k], int)}
    assert delta == bar["mock_delta"], f"mock row delta differs: {delta} vs baseline {bar['mock_delta']}"

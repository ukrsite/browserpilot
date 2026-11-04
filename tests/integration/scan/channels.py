"""Model-request byte channels for the S7c leak-scan suites (TC-L.1, TC-16.1, TC-S.07).

QA names "every request sent to the model provider" as a scan channel. Three sources, all wired
through S3's ``CapturingProvider`` / the wire sink without touching production code:

* ``inproc_channels`` — S3's ``CapturingProvider`` wrapped around any provider in this process:
  ``requests`` are the serialized ``StructuredRequest`` contract objects, ``wire_requests`` the
  exact HTTP bytes a real adapter put on the socket.
* ``db_model_request_channel`` — the rows the compose stack's gateway wrote to ``model_calls``
  (``request_redacted`` is what the gateway persisted for every call).
* ``wire_records_channel`` — the wire sink (``sp.wire_records()``) bodies for full-stack runs wired
  through the mock provider endpoint.
"""

from __future__ import annotations

import json
from typing import Any

from browserpilot.providers.fake import CapturingProvider

from tests.fixtures.plugins.canaries import BytesChannel


def inproc_channels(cap: CapturingProvider) -> list[BytesChannel]:
    """Contract-object and wire-byte channels from an in-process capture wrapper."""
    chans: list[BytesChannel] = [
        BytesChannel("model-request-contract", [r.encode() for r in cap.requests]),
    ]
    if cap.wire_requests:
        chans.append(BytesChannel("model-request-wire", list(cap.wire_requests)))
    return chans


def db_model_request_channel(sqlx: Any) -> BytesChannel:
    """All ``model_calls.request_redacted`` rows in the test database, oldest first."""
    rows = sqlx("owner")(
        "SELECT request_redacted FROM model_calls ORDER BY created_at, id", []
    )
    # the sqlx helper hands jsonb back as parsed dicts -> faithful text form for byte scanning
    return BytesChannel(
        "model-calls-request-redacted",
        [json.dumps(r["request_redacted"], sort_keys=True, default=str).encode() for r in rows],
    )


def wire_records_channel(sp_state: Any, *, name: str = "wire-mock-requests") -> BytesChannel:
    """Records from the wire sink (``sp.wire_records()``) since ``sp.wire_clear()`` (auth masked).

    Whole records serialized, following the scan precedent in ``test_provider_wire_runs.py`` —
    method, path, masked headers and parsed JSON body all in scope.
    """
    return BytesChannel(name, json.dumps(sp_state.wire_records(since=0)).encode())


def api_get_paths(run: Any, task_id: Any) -> list[str]:
    """Every GET endpoint from API contracts 6.x / 4.x with real ids for this task (L.1 "every endpoint")."""
    sid = run(
        "SELECT id FROM snapshots WHERE task_id = %s ORDER BY snapshot_seq DESC LIMIT 1", [task_id]
    )[0]["id"]
    aids = [r["id"] for r in run("SELECT id FROM approvals WHERE task_id = %s", [task_id])]
    return [
        "/api/auth/session",
        "/api/tasks",
        f"/api/tasks/{task_id}",
        f"/api/tasks/{task_id}/steps",
        f"/api/tasks/{task_id}/verification",
        f"/api/snapshots/{sid}",
        "/api/approvals",
        *[f"/api/approvals/{a}" for a in aids],
        "/api/audit",
        "/api/audit/export",
        "/api/providers",
        "/api/profiles",
    ]

# ruff: noqa: E501
"""In-process verifier fixtures: a faithful fake of the mock-verify read API over httpx.MockTransport.

Row shapes and error codes follow API contracts 11.3 exactly: strings for decimals/ids/timestamps,
``404 not_found`` for unknown records, ``401 invalid_api_key`` on bearer mismatch, ``422 bad_request``
for a missing ``name`` query, and the ``visible_after_attempt`` fault (404 until the kth attempt).
"""

from __future__ import annotations

import itertools
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from browserpilot.verifier.client import MockVerifyClient
from browserpilot.verifier.main import VerifierService
from browserpilot.verifier.settings import VerifierSettings

from tests.api.conftest import PW

pytestmark = pytest.mark.db

VERIFY_KEY = "verifier-api-key-CANARY-0013"


def now_iso(offset_s: float = 0.0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=offset_s)).isoformat().replace("+00:00", "Z")


def norm(value: str) -> str:
    return " ".join(str(value).split()).casefold()


class FakeVerify:
    """The read-only mock-verify surface (contracts 11.3), plus per-path attempt faults."""

    def __init__(self, *, api_key: str = VERIFY_KEY) -> None:
        self.rows: dict[str, dict[str, dict[str, Any]]] = {"customer": {}, "job": {}, "invoice": {}}
        self.faults: dict[str, int] = {}
        self.attempt_count: dict[str, int] = {}
        self.requests: list[str] = []
        self.api_key = api_key

    def add(self, kind: str, rid: str, **fields: Any) -> dict[str, Any]:
        row = {"id": rid, **fields}
        self.rows[kind][rid] = row
        return row

    def add_customer(
        self, rid: str, name: str, created_at: str | None = None, email: str | None = None
    ):
        return self.add("customer", rid, name=name, email=email, created_at=created_at or now_iso())

    def add_job(self, rid: str, customer_id: str, description: str, created_at: str | None = None):
        return self.add(
            "job",
            rid,
            customer_id=customer_id,
            description=description,
            created_at=created_at or now_iso(),
        )

    def add_invoice(
        self,
        rid: str,
        job_id: str,
        amount: str,
        currency: str = "USD",
        status: str = "draft",
        created_at: str | None = None,
    ):
        return self.add(
            "invoice",
            rid,
            job_id=job_id,
            invoice_number=f"INV-{int(rid):05d}",
            amount=amount,
            currency=currency,
            status=status,
            created_at=created_at or now_iso(),
        )

    # -- transport -------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(f"{request.method} {request.url}")
        if request.method != "GET":
            return _err(405, "method_not_allowed")
        if path == "/verify/v1/healthz":
            return httpx.Response(200, json={"status": "ok"})
        if request.headers.get("authorization") != f"Bearer {self.api_key}":
            return _err(401, "invalid_api_key")
        if not path.startswith("/verify/v1/"):
            return _err(404, "not_found")
        if self._hidden_by_fault(path):
            return _err(404, "not_found")

        rest = path.removeprefix("/verify/v1/")
        parts = rest.split("/")
        if parts == ["customers"]:
            name = request.url.params.get("name")
            if not name:
                return _err(422, "bad_request")
            matches = [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "email": r["email"],
                    "created_at": r["created_at"],
                }
                for r in sorted(self.rows["customer"].values(), key=lambda x: int(x["id"]))
                if norm(r["name"]) == norm(name)
                and (
                    request.url.params.get("email") is None
                    or r["email"] == request.url.params.get("email")
                )
            ]
            return httpx.Response(200, json={"count": len(matches), "matches": matches})
        if len(parts) == 2 and parts[0] == "customers":
            return _get_row(self.rows["customer"].get(parts[1]))
        if len(parts) == 2 and parts[0] == "jobs":
            return _get_row(self.rows["job"].get(parts[1]))
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "invoices":
            job = self.rows["job"].get(parts[1])
            if job is None:
                return _err(404, "not_found")
            invoices = [
                dict(r)
                for r in sorted(self.rows["invoice"].values(), key=lambda x: int(x["id"]))
                if r["job_id"] == job["id"]
            ]
            return httpx.Response(200, json={"count": len(invoices), "invoices": invoices})
        if len(parts) == 2 and parts[0] == "invoices":
            return _get_row(self.rows["invoice"].get(parts[1]))
        return _err(404, "not_found")

    def _hidden_by_fault(self, path: str) -> bool:
        k = self.faults.get(path)
        if k is None:
            return False
        n = self.attempt_count.get(path, 0) + 1
        self.attempt_count[path] = n
        return n < k


def _get_row(row: dict[str, Any] | None) -> httpx.Response:
    if row is None:
        return _err(404, "not_found")
    return httpx.Response(200, json=dict(row))


def _err(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": f"fake: {code}"}})


class _ServiceBag:
    def __init__(self) -> None:
        self.created: list[VerifierService] = []

    def make(
        self,
        SQLX: Any,  # noqa: N803
        store: FakeVerify,
        *,
        instance: str = "verifier-1",
        attempts: int = 3,
        retry_seconds: float = 0.02,
        timeout_s: float = 5.0,
        handler: Any = None,
        api_key: str = VERIFY_KEY,
    ) -> VerifierService:
        settings = VerifierSettings(
            database_url=f"postgresql+asyncpg://bp_verifier:{PW['bp_verifier']}@127.0.0.1:{SQLX.port}/browserpilot",
            api_key=api_key,
            instance_id=instance,
            read_attempts=attempts,
            read_retry_seconds=retry_seconds,
            request_timeout_seconds=timeout_s,
            poll_seconds=0.05,
            heartbeat_seconds=0.05,
        )
        client = MockVerifyClient(
            "http://mock-app:8082",
            api_key,
            attempts=attempts,
            retry_seconds=retry_seconds,
            timeout_s=timeout_s,
            transport=httpx.MockTransport(handler or store.handle),
        )
        svc = VerifierService(settings, client=client)
        self.created.append(svc)
        return svc


@pytest.fixture
def verifier_services(SQLX: Any):  # noqa: N803 - sync world: teardown runs on SQLX's loop, like every other db fixture here
    bag = _ServiceBag()
    yield bag
    for svc in bag.created:
        SQLX.arun(svc.stop())


def make_verifying_task(
    SQLX: Any,  # noqa: N803
    scn,
    *,
    params: dict[str, Any],
    records: list[tuple[str, str]],
    window_s: float = 2.0,
) -> Any:
    """A task in VERIFYING carrying task_records for the given (kind, record_id) pairs."""
    t = scn.task()
    SQLX.run(
        "bp_orch",
        "UPDATE tasks SET params = $2::jsonb, params_schema_version = '1' WHERE id = $1",
        t.id,
        params,
    )
    t.to_running()
    dispatched = datetime.now(UTC) - timedelta(seconds=window_s)
    for kind, rid in records:
        step = t.add_step()
        SQLX.run(
            "bp_orch",
            "INSERT INTO task_records (task_id, step_id, kind, record_id, dispatched_at) "
            "VALUES ($1, $2, $3, $4, $5)",
            t.id,
            step,
            kind,
            rid,
            dispatched,
        )
    t.to_verifying()
    return t


def customer_params(name: str = "Beta Heating", email: str | None = None) -> dict[str, Any]:
    return {
        "scope": "customer",
        "customer": {
            "name": name,
            "name_normalized": norm(name),
            **({"email": email} if email else {}),
        },
    }


def job_params(description: str = "boiler repair", **kw: Any) -> dict[str, Any]:
    return {
        "scope": "job",
        "customer": customer_params("customer", **kw)["customer"],
        "job": {"description": description},
    }


def invoice_params(
    amount: str = "450.00", currency: str = "USD", description: str = "boiler repair"
) -> dict[str, Any]:
    return {
        **job_params(description),
        "scope": "invoice",
        "invoice": {"amount": amount, "currency": currency},
    }


@pytest.fixture
def fake_store() -> FakeVerify:
    return FakeVerify()


_rid_counter = itertools.count(700000)


def next_rid() -> str:
    """Globally unique numeric record ids: task_records (kind, record_id) is unique across the DB."""
    return str(next(_rid_counter))


def read_report(SQLX: Any, task_id: uuid.UUID) -> dict[str, Any]:  # noqa: N803
    row = SQLX.one(
        "bp_owner",
        "SELECT scope, overall, safety_violation, checks, verifier_identity, started_at, completed_at "
        "FROM verification_reports WHERE task_id = $1",
        task_id,
    )
    assert row is not None, "no verification report for task"
    return {k: row[k] for k in row.keys()}


def report_rows(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f"{c['record']}.{c['check']}": c for c in report["checks"]}

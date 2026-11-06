# ruff: noqa: E501
"""HTTP client for the browser-worker RPC (architecture 6.2, ``contracts.worker_rpc`` models only, C7).

Bearer-token authenticated. Transport problems surface as ``WorkerTransportError`` (``timeout=True`` for a
read/write/connect timeout, which for a sensitive execute means *unknown outcome*); an HTTP error status as
``WorkerHttpError``. ``unknown context`` (404) is ``WorkerContextLost``.
"""

from __future__ import annotations

import uuid

import httpx
from pydantic import BaseModel

from browserpilot.contracts.snapshot import SanitizedSnapshot
from browserpilot.contracts.worker_rpc import (
    ContextInfo,
    CreateContextRequest,
    CreateContextResponse,
    DescribeSubmitRequest,
    DescribeSubmitResponse,
    ExecuteRequest,
    ExecutionResult,
    FindRecordsError,
    FindRecordsRequest,
    FindRecordsResponse,
    LoginRequest,
    LoginResponse,
    SnapshotRequest,
)
from browserpilot.observability.redaction import ids_dict


class WorkerError(Exception):
    """Base class for worker RPC failures."""


class WorkerTransportError(WorkerError):
    def __init__(self, message: str, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.timeout = timeout


class WorkerHttpError(WorkerError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"worker returned HTTP {status}: {message}")
        self.status = status


class WorkerContextLost(WorkerHttpError):
    """The worker no longer knows this task's browser context (it was lost)."""


class WorkerClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(
        self, method: str, path: str, body: BaseModel | None = None
    ) -> httpx.Response:
        headers: dict[str, str] = {} if body is None else {"Content-Type": "application/json"}
        # TC-N.16: the correlation id (the task id) travels to the worker so both sides join on it.
        if corr := ids_dict().get("correlation_id"):
            headers["X-Correlation-Id"] = corr
        try:
            resp = await self._http.request(
                method,
                path,
                content=None if body is None else body.model_dump_json(exclude_none=False),
                headers=headers or None,
            )
        except httpx.TimeoutException as exc:
            raise WorkerTransportError(f"worker RPC timed out: {path}", timeout=True) from exc
        except httpx.TransportError as exc:
            raise WorkerTransportError(
                f"worker RPC transport error: {path}: {type(exc).__name__}"
            ) from exc
        if resp.status_code == 404:
            raise WorkerContextLost(404, "unknown context")
        if resp.status_code >= 400:
            raise WorkerHttpError(resp.status_code, resp.text[:200])
        return resp

    async def healthy(self) -> bool:
        try:
            await self._request("GET", "/v1/contexts")
        except WorkerError:
            return False
        return True

    async def list_contexts(self) -> list[ContextInfo]:
        """Live worker contexts (janitor terminal-task cleanup, architecture 5.1)."""
        resp = await self._request("GET", "/v1/contexts")
        return [ContextInfo.model_validate(x) for x in resp.json()]

    async def create_context(self, task_id: uuid.UUID, profile_id: str) -> CreateContextResponse:
        req = CreateContextRequest(task_id=str(task_id), profile_id=profile_id)
        resp = await self._request("POST", "/v1/contexts", req)
        return CreateContextResponse.model_validate(resp.json())

    async def delete_context(self, task_id: uuid.UUID) -> None:
        """Idempotent: an unknown context is already gone."""
        try:
            await self._request("DELETE", f"/v1/contexts/{task_id}")
        except WorkerContextLost:
            return

    async def keepalive(self, task_id: uuid.UUID) -> None:
        await self._request("POST", f"/v1/contexts/{task_id}/keepalive")

    async def snapshot(self, task_id: uuid.UUID) -> SanitizedSnapshot:
        resp = await self._request("POST", f"/v1/contexts/{task_id}/snapshot", SnapshotRequest())
        return SanitizedSnapshot.model_validate(resp.json())

    async def describe_submit(self, task_id: uuid.UUID, ref: str) -> DescribeSubmitResponse:
        resp = await self._request(
            "POST", f"/v1/contexts/{task_id}/describe_submit", DescribeSubmitRequest(ref=ref)
        )
        return DescribeSubmitResponse.model_validate(resp.json())

    async def find_records(
        self, task_id: uuid.UUID, req: FindRecordsRequest
    ) -> FindRecordsResponse | FindRecordsError:
        resp = await self._request("POST", f"/v1/contexts/{task_id}/find_records", req)
        data = resp.json()
        if isinstance(data, dict) and "error_class" in data:
            return FindRecordsError.model_validate(data)
        return FindRecordsResponse.model_validate(data)

    async def execute(self, task_id: uuid.UUID, req: ExecuteRequest) -> ExecutionResult:
        resp = await self._request("POST", f"/v1/contexts/{task_id}/execute", req)
        return ExecutionResult.model_validate(resp.json())

    async def login(self, task_id: uuid.UUID) -> LoginResponse:
        """Worker-side re-login with the profile's credential refs (S7b 6.4); resets the
        worker's one-expiry silent-pass grace, so the orchestrator's ``tasks.relogin_used``
        is the authoritative budget."""
        resp = await self._request("POST", f"/v1/contexts/{task_id}/login", LoginRequest())
        return LoginResponse.model_validate(resp.json())

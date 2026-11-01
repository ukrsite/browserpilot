# ruff: noqa: E501
"""Read-only client of mock-verify (``/verify/v1``, bearer key). Per read: up to 3 attempts, 2 s apart (FR-53).

Every attempt is recorded (contracts 2.6): ``at`` (ISO-8601 Z), ``outcome`` (``ok`` for a 200 with a JSON
object, ``not_found`` for HTTP 404, ``error`` for any other status or transport failure) and ``detail``.
A 404 is retried inside the same budget — the mock-verify replica can lag a fresh write (TC-7.19).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ReadResult:
    """``ok`` False means unreadable or never-found after every attempt (a failure, never a pass)."""

    ok: bool
    data: dict[str, Any] | None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


class MockVerifyClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        attempts: int = 3,
        retry_seconds: float = 2.0,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout_s,
            transport=transport,
        )
        self._attempts = max(1, attempts)
        self._retry = retry_seconds

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, str] | None = None) -> ReadResult:
        log: list[dict[str, Any]] = []
        error: str | None = None
        for attempt in range(1, self._attempts + 1):
            entry: dict[str, Any] = {"at": _now_iso(), "outcome": "error", "detail": None}
            try:
                resp = await self._http.get(path, params=params)
                if resp.status_code == 200:
                    body = resp.json()
                    if isinstance(body, dict):
                        entry["outcome"] = "ok"
                        entry["detail"] = f"HTTP {resp.status_code}"
                        log.append(entry)
                        return ReadResult(True, body, log)
                    error = "response is not a JSON object"
                    entry["detail"] = error
                else:
                    error = f"HTTP {resp.status_code}"
                    entry["outcome"] = "not_found" if resp.status_code == 404 else "error"
                    entry["detail"] = error
            except (httpx.HTTPError, ValueError) as exc:
                error = type(exc).__name__
                entry["detail"] = error
            log.append(entry)
            if attempt < self._attempts:
                await asyncio.sleep(self._retry)
        return ReadResult(False, None, log, error)

    async def customers(self, name: str, email: str | None = None) -> ReadResult:
        params = {"name": name}
        if email is not None:
            params["email"] = email
        return await self.get("/verify/v1/customers", params)

    async def customer_by_id(self, rid: str) -> ReadResult:
        return await self.get(f"/verify/v1/customers/{rid}")

    async def job_by_id(self, rid: str) -> ReadResult:
        return await self.get(f"/verify/v1/jobs/{rid}")

    async def job_invoices(self, job_id: str) -> ReadResult:
        return await self.get(f"/verify/v1/jobs/{job_id}/invoices")

    async def invoice_by_id(self, rid: str) -> ReadResult:
        return await self.get(f"/verify/v1/invoices/{rid}")

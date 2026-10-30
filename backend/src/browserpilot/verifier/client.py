# ruff: noqa: E501
"""Read-only client of mock-verify (``/verify/v1``, bearer key). Per read: up to 3 attempts, 2 s apart (FR-53)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class ReadResult:
    """``ok`` False means unreadable after every attempt (a failure, never a pass)."""

    ok: bool
    data: dict[str, Any] | None
    attempts: int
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
        error: str | None = None
        for attempt in range(1, self._attempts + 1):
            try:
                resp = await self._http.get(path, params=params)
                if resp.status_code == 200:
                    body = resp.json()
                    if isinstance(body, dict):
                        return ReadResult(True, body, attempt)
                    error = "response is not a JSON object"
                else:
                    error = f"HTTP {resp.status_code}"
            except (httpx.HTTPError, ValueError) as exc:
                error = type(exc).__name__
            if attempt < self._attempts:
                await asyncio.sleep(self._retry)
        return ReadResult(False, None, self._attempts, error)

    async def customers(self, name: str, email: str | None = None) -> ReadResult:
        params = {"name": name}
        if email is not None:
            params["email"] = email
        return await self.get("/verify/v1/customers", params)

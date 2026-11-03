# ruff: noqa: E501
"""Pure ASGI middleware: request id, no-store headers, 64 KiB body cap enforced BEFORE any parsing."""

from __future__ import annotations

import re
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from browserpilot.api.errors import envelope
from browserpilot.observability.redaction import id_scope

_RID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# a task-scoped request carries its task id in the path; bind it for the log identity layer (N.16)
_UUID = r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
_TASK_PATH = re.compile(rf"^/api/tasks/({_UUID})(?:/|$)")


def _ids(scope: Scope, rid: str) -> dict[str, str | None]:
    m = _TASK_PATH.match(scope.get("path", ""))
    tid = m.group(1) if m else None
    return {"request_id": rid, "task_id": tid, "correlation_id": tid}


class ApiMiddleware:
    def __init__(self, app: ASGIApp, *, max_body_bytes: int) -> None:
        self.app = app
        self.max = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        rid = headers.get("x-request-id", "")
        if not _RID.match(rid):
            rid = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = rid

        async def send_wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                hdrs = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower()
                    not in (b"x-request-id", b"cache-control", b"x-content-type-options")
                ]
                hdrs += [
                    (b"x-request-id", rid.encode()),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                ]
                message = {**message, "headers": hdrs}
            await send(message)

        if scope["method"] in _BODY_METHODS:
            too_large = envelope(
                413,
                "PAYLOAD_TOO_LARGE",
                f"The request body exceeds {self.max // 1024} KiB.",
                request_id=rid,
            )
            declared = headers.get("content-length")
            if declared is not None and declared.isdigit() and int(declared) > self.max:
                await too_large(scope, receive, send_wrapped)
                return
            # Buffer at most max+1 bytes; replay to the app only when under the cap.
            chunks: list[bytes] = []
            size = 0
            more = True
            while more:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return
                body = msg.get("body", b"")
                size += len(body)
                if size > self.max:
                    await too_large(scope, receive, send_wrapped)
                    return
                chunks.append(body)
                more = msg.get("more_body", False)
            buffered = b"".join(chunks)
            sent = False

            async def replay() -> Message:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": buffered, "more_body": False}
                return await receive()

            with id_scope(**_ids(scope, rid)):
                await self.app(scope, replay, send_wrapped)
            return
        with id_scope(**_ids(scope, rid)):
            await self.app(scope, receive, send_wrapped)

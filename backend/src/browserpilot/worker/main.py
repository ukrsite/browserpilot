"""Browser worker RPC server (architecture 6.2, 6.6).

FastAPI app with bearer auth. Every route is registered through ``_rpc``, whose wrapper is the
single response-encoder choke point: it dumps the response model to plain JSON and runs the
exact-value and pattern masker over every string at every depth, including error bodies.
There is no route that returns a model without passing through ``encode_response``.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from browserpilot.contracts.profiles import BrowserProfile
from browserpilot.contracts.worker_rpc import (
    ContextInfo,
    CreateContextRequest,
    CreateContextResponse,
    DescribeSubmitRequest,
    ExecuteRequest,
    FindRecordsRequest,
    LoginRequest,
    SnapshotRequest,
)
from browserpilot.observability.redaction import configure_logging, id_scope, install_json_logging
from browserpilot.profiles.loader import load_profiles, parse_host_allowlist
from browserpilot.worker.contexts import ContextError, ContextManager, scrub_environment
from browserpilot.worker.executor import ExecError, Executor
from browserpilot.worker.sanitizer.mask import Masker
from browserpilot.worker.secrets import SecretStore
from browserpilot.worker.settings import WorkerSettings

M = TypeVar("M", bound=BaseModel)

HASH_KEYS = frozenset({"observed_hash"})
RPC_ROUTES: list[tuple[str, str]] = []  # (method, path) of every wrapped route, for tests
# a correlation id only ever travels here from our own orchestrator: id-shaped, never free text
_CORR_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def encode_response(content: Any, masker: Masker) -> Any:
    """The single choke point: mask every string (keys included) of a JSON-ready structure."""
    tally = {"exact": 0, "pattern": 0}

    def walk(value: Any, key: str = "") -> Any:
        if isinstance(value, str):
            # A payload hash is a 64-char hex string by design: exact-value masking only.
            res = masker.mask(value, patterns=key not in HASH_KEYS)
            tally["exact"] += res.exact
            tally["pattern"] += res.pattern
            return res.text
        if isinstance(value, list | tuple):
            return [walk(v, key) for v in value]
        if isinstance(value, dict):
            return {walk(str(k)): walk(v, str(k)) for k, v in value.items()}
        return value

    out = walk(content)
    total = tally["exact"] + tally["pattern"]
    if total and isinstance(out, dict):
        if isinstance(out.get("redactions"), list):
            for kind, key in (("worker_secret", "exact"), ("secret_pattern", "pattern")):
                if tally[key]:
                    out["redactions"].append(
                        {"where": "response", "kind": kind, "count": tally[key]}
                    )
        elif isinstance(out.get("redactions"), dict):  # a bare snapshot
            out["redactions"]["count"] += total
        snap = out.get("snapshot")
        if isinstance(snap, dict) and isinstance(snap.get("redactions"), dict):
            snap["redactions"]["count"] += total
    return out


def _error(status: int, code: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {"error": {"code": code, "message": message[:300]}}


def create_app(
    settings: WorkerSettings, profiles: Mapping[str, BrowserProfile] | None = None
) -> FastAPI:
    if profiles is None:
        profiles = load_profiles(
            settings.profiles_file, parse_host_allowlist(settings.profile_host_allowlist)
        )
    store = SecretStore.from_settings(settings)
    masker = Masker(store.exact_values())
    masker.register(settings.rpc_token.get_secret_value())  # the bearer token is a worker secret
    token = settings.rpc_token.get_secret_value().encode()
    manager = ContextManager(
        profiles,
        idle_seconds=settings.context_idle_seconds,
        headless=settings.headless,
        no_sandbox=settings.no_sandbox,
    )
    executor = Executor(store, masker)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await manager.start()
        try:
            yield
        finally:
            await manager.stop()

    app = FastAPI(
        title="BrowserPilot worker",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.masker = masker
    app.state.contexts = manager
    app.state.executor = executor

    def authorized(request: Request) -> bool:
        header = request.headers.get("authorization", "")
        scheme, _, supplied = header.partition(" ")
        return scheme.lower() == "bearer" and hmac.compare_digest(supplied.encode(), token)

    def respond(status: int, content: Any = None) -> Response:
        if content is None:
            return Response(status_code=status)
        return JSONResponse(encode_response(content, masker), status_code=status)

    def _rpc(
        method: str, path: str, *, body: type[BaseModel] | None = None, status: int = 200
    ) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Response]]]:
        """Register a route whose output can only leave through ``respond``."""

        def deco(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Response]]:
            async def endpoint(request: Request, task_id: str | None = None) -> Response:
                if not authorized(request):
                    return respond(*_error(401, "unauthorized", "missing or invalid bearer token"))
                try:
                    parsed: BaseModel | None = None
                    if body is not None:
                        try:
                            parsed = body.model_validate_json((await request.body()) or b"{}")
                        except ValidationError as exc:
                            detail = "; ".join(
                                f"{'.'.join(str(p) for p in e['loc'])}: {e['type']}"
                                for e in exc.errors()
                            )
                            return respond(*_error(422, "invalid_request", detail))
                    # N.16: every line logged while this RPC is handled carries the ids the request
                    # brings (correlation from the orchestrator, a task id from path or body) plus
                    # a fresh request id, so worker logs are joinable by task and by correlation.
                    tid = task_id if task_id is not None else getattr(parsed, "task_id", None)
                    corr = request.headers.get("x-correlation-id", "")
                    with id_scope(
                        task_id=str(tid) if tid else None,
                        correlation_id=corr if _CORR_RE.fullmatch(corr) else None,
                        request_id=uuid.uuid4().hex,
                    ):
                        result = await (fn(parsed) if task_id is None else fn(parsed, task_id))
                except ContextError as exc:
                    return respond(*_error(exc.status, exc.code, exc.message))
                except ExecError as exc:
                    return respond(*_error(422, exc.error_class, exc.message))
                if isinstance(result, BaseModel):
                    return respond(status, result.model_dump(mode="json"))
                if isinstance(result, list):
                    return respond(
                        status,
                        [
                            r.model_dump(mode="json") if isinstance(r, BaseModel) else r
                            for r in result
                        ],
                    )
                return respond(status, result)

            app.add_api_route(
                path, endpoint, methods=[method], response_class=Response, status_code=status
            )
            RPC_ROUTES.append((method, path))
            return endpoint

        return deco

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @_rpc("POST", "/v1/contexts", body=CreateContextRequest)
    async def create_context(req: CreateContextRequest) -> CreateContextResponse:  # type: ignore[override]
        return CreateContextResponse(context_id=await manager.create(req.task_id, req.profile_id))

    @_rpc("DELETE", "/v1/contexts/{task_id}", status=204)
    async def delete_context(_: None, task_id: str) -> None:
        await manager.delete(task_id)

    @_rpc("GET", "/v1/contexts")
    async def list_contexts(_: None) -> list[ContextInfo]:
        return [
            ContextInfo(task_id=c.task_id, created_at=c.created_at, locked=c.locked)
            for c in manager.list()
        ]

    @_rpc("POST", "/v1/contexts/{task_id}/keepalive", status=204)
    async def keepalive(_: None, task_id: str) -> None:
        manager.keepalive(task_id)

    @_rpc("POST", "/v1/contexts/{task_id}/snapshot", body=SnapshotRequest)
    async def snapshot(_: SnapshotRequest, task_id: str) -> BaseModel:
        async with manager.use(task_id) as ctx:
            return await executor.snapshot(ctx)

    @_rpc("POST", "/v1/contexts/{task_id}/login", body=LoginRequest)
    async def login(_: LoginRequest, task_id: str) -> BaseModel:
        async with manager.use(task_id) as ctx:
            return await executor.login(ctx)

    @_rpc("POST", "/v1/contexts/{task_id}/describe_submit", body=DescribeSubmitRequest)
    async def describe_submit(req: DescribeSubmitRequest, task_id: str) -> BaseModel:
        async with manager.use(task_id) as ctx:
            return await executor.describe_submit(ctx, req.ref)

    @_rpc("POST", "/v1/contexts/{task_id}/find_records", body=FindRecordsRequest)
    async def find_records(req: FindRecordsRequest, task_id: str) -> BaseModel:
        async with manager.use(task_id) as ctx:
            return await executor.find_records(ctx, req)

    @_rpc("POST", "/v1/contexts/{task_id}/execute", body=ExecuteRequest)
    async def execute(req: ExecuteRequest, task_id: str) -> BaseModel:
        async with manager.use(task_id) as ctx:
            return await executor.execute(ctx, req)

    return app


def install_log_masking(masker: Masker) -> None:
    """Worker logs go through the same masker as RPC responses (6.6)."""
    factory = logging.getLogRecordFactory()

    def masked_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = factory(*args, **kwargs)
        if isinstance(record.args, tuple) and record.args:
            # Keep the tuple shape: uvicorn's access formatter unpacks record.args.
            record.msg = masker.mask_text(str(record.msg))
            record.args = tuple(
                masker.mask_text(a) if isinstance(a, str) else a for a in record.args
            )
        else:
            record.msg = masker.mask_text(record.getMessage())
            record.args = None
        return record

    logging.setLogRecordFactory(masked_factory)


def main() -> None:
    import uvicorn

    for key in set(os.environ) - set(scrub_environment(os.environ)):
        del os.environ[key]
    settings = WorkerSettings.from_env()
    # Worker logs carry the same exact-value secrets as its RPC responses (6.6).
    configure_logging(
        [settings.rpc_token.get_secret_value(), *SecretStore.from_settings(settings).exact_values()]
    )
    app = create_app(settings)
    install_log_masking(app.state.masker)
    install_json_logging()  # TC-N.16: every stdout line one redacted JSON object with the bound ids
    # log_config=None: uvicorn's own dictConfig would reinstall plain-text handlers on the
    # uvicorn.* loggers we just pointed at the root JSON handler.
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", log_config=None)


if __name__ == "__main__":
    main()

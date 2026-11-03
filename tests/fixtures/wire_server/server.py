# ruff: noqa: E501
"""Wire-mock over real sockets (compose test stack only, plan S7a: WIRE).

Serves the same scripted engine as ``app.py`` (Anthropic ``/v1/messages`` and OpenAI
``/v1/chat/completions`` shapes) but on a TCP listener, so the *real* provider adapters in the orchestrator
container can be pointed at it. Standard-library HTTP server; every request and its HTTP-level headers are
recorded; ``Authorization``/``x-api-key``/cookie headers are stored as ``<redacted>`` so the capture itself is
a clean channel for the canary scan (the configured provider key never lands in it).

Control API (no token: the service sits on the internal test network, publishes a Docker-assigned loopback
port only, and holds no secret of its own -- the key it sees on the wire is masked):

    GET  /health                       -> {"ok": true}
    GET  /__wire__/requests[?since=SEQ] -> {"seq": N, "items": [...]}
    DELETE /__wire__/requests
    GET  /__wire__/status              -> {"script": name, "calls": n, "fault": null | {...}}
    POST /__wire__/script   {"name": "new.json"} -> load /scripts/<name>, rewind the step cursor
    POST /__wire__/reset                       -> reload the current script (cursor rewind only)
    POST /__wire__/fault    {"mode": "status"|"input"|"args", "code": int, "value": object, "raw": str,
                             "times": n, "when": "any"|"action"|"extraction"} -> arm a one-shot-per-call fault
    DELETE /__wire__/fault                     -> disarm

Fault modes (TC-11.10 / TC-11.11): ``status`` answers the provider call with a shaped HTTP error before the
script engine runs; ``input`` replaces the ``tool_use`` input (Anthropic) or the tool-call arguments object /
``json_schema`` message content (OpenAI) in the served response with ``value``; ``args`` writes ``raw``
verbatim as the OpenAI ``function.arguments`` string (an unparseable-JSON variant the Anthropic shape cannot
express). ``times`` counts matching provider calls; ``when`` restricts matching to extraction calls
(schema name ``extract_params``), action calls (any other schema) or both. A patched action response
does not consume its script step -- the step is replayed unpatched on the next call, so a single
injected invalid proposal leaves the rest of the script aligned with the page state it was authored
against.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx2  # noqa: E402
from app import WireServer  # noqa: E402
from browserpilot.providers.fake import ScriptedProvider  # noqa: E402

PORT = int(os.environ.get("WIRE_LISTEN_PORT", "8090"))
SCRIPTS_DIR = Path(os.environ.get("WIRE_SCRIPTS_DIR", "/scripts"))
DEFAULT_SCRIPT = os.environ.get("WIRE_SCRIPT", "new.json")
MAX_BODY = 4 * 1024 * 1024
REDACTED_HEADERS = {"authorization", "cookie", "set-cookie", "x-api-key", "api-key", "proxy-authorization"}

_lock = threading.Lock()
_records: list[dict] = []
_seq = 0
_script_name = DEFAULT_SCRIPT
_fault: dict | None = None


def _schema_name(path: str, body: dict) -> str:
    """Schema/tool name the gateway asked for: 'extract_params' on extraction calls, else the action tool."""
    if path == "/v1/messages":
        for tool in body.get("tools") or []:
            if isinstance(tool, dict) and tool.get("name"):
                return str(tool["name"])
    rf = body.get("response_format") or {}
    js = rf.get("json_schema") or {} if isinstance(rf, dict) else {}
    if isinstance(js, dict) and js.get("name"):
        return str(js["name"])
    for tool in body.get("tools") or []:
        if isinstance(tool, dict):
            fn = tool.get("function") or {}
            if isinstance(fn, dict) and fn.get("name"):
                return str(fn["name"])
    return ""


def _fault_matches(fault: dict, schema: str) -> bool:
    when = fault.get("when", "any")
    if when == "any":
        return True
    if when == "extraction":
        return schema == "extract_params"
    return bool(schema) and schema != "extract_params"


def _take_fault(path: str, body: dict) -> dict | None:
    """Consume one armed-fault credit if this provider call matches; snapshot so the arm cannot change mid-flight."""
    global _fault  # noqa: PLW0603
    with _lock:
        if _fault is None:
            return None
        if not _fault_matches(_fault, _schema_name(path, body)):
            return None
        _fault["left"] -= 1
        snapshot = dict(_fault)
        if _fault["left"] <= 0:
            _fault = None
        return snapshot


def _error_body(path: str, code: int, fault: dict) -> dict:
    etype = fault.get("error_type") or {
        401: "authentication_error",
        403: "permission_error",
    }.get(code, "api_error")
    if path == "/v1/messages":
        return {"type": "error", "error": {"type": etype, "message": "wire-injected fault"}}
    return {"error": {"message": "wire-injected fault", "type": etype, "param": None, "code": None}}


def _patch_response(path: str, resp: object, fault: dict) -> object:
    """Rewrite a served 2xx response so its proposed tool input (or raw arguments string) comes from the fault."""
    try:
        doc = json.loads(resp.content)  # type: ignore[attr-defined]
    except ValueError:
        return resp
    if not isinstance(doc, dict):
        return resp
    value = fault.get("value")
    if path == "/v1/messages":
        for block in doc.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                block["input"] = value if isinstance(value, dict) else {}
    else:
        choice = (doc.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = msg.get("tool_calls")
        if isinstance(calls, list) and calls:
            for call in calls:
                fn = call.get("function") or {}
                if fault.get("mode") == "args":
                    fn["arguments"] = fault.get("raw")
                else:
                    fn["arguments"] = json.dumps(value if isinstance(value, dict) else {})
        elif isinstance(msg.get("content"), str):
            msg["content"] = json.dumps(value if isinstance(value, dict) else {})
    headers = {k: v for k, v in resp.headers.items() if k.lower() not in {"content-length", "transfer-encoding"}}  # type: ignore[attr-defined]
    return httpx2.Response(resp.status_code, headers=headers, content=json.dumps(doc).encode())  # type: ignore[attr-defined]


def _load(name: str) -> ScriptedProvider:
    path = (SCRIPTS_DIR / name).resolve()
    if not path.is_relative_to(SCRIPTS_DIR) or not path.is_file():
        raise FileNotFoundError(name)
    return ScriptedProvider.from_file(path)


_server = WireServer(_load(_script_name))


def _status() -> int:
    return _server.engine.calls


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: object) -> None:  # pragma: no cover - silence
        pass

    def _json(self, status: int, payload: dict, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self, path: str, headers: dict[str, str], body: bytes, status: int | None) -> None:
        global _seq  # noqa: PLW0603
        with _lock:
            _seq += 1
            entry = {
                "seq": _seq,
                "ts": time.time(),
                "method": self.command,
                "path": path,
                "headers": {k: ("<redacted>" if k.lower() in REDACTED_HEADERS else v) for k, v in headers},
                "body": None,
                "status": status,
            }
            try:
                entry["body"] = json.loads(body or b"null")
            except ValueError:
                entry["body"] = (body or b"").decode("utf-8", errors="replace")
            _records.append(entry)

    def _serve(self) -> None:
        parts = urlsplit(self.path)
        path = parts.path
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        if length > MAX_BODY:
            self.send_response(413)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/health":
            self._json(200, {"ok": True})
            return
        if path.startswith("/__wire__/"):
            self._control(path, parts.query, body)
            return
        if path in {"/v1/messages", "/v1/chat/completions"}:
            try:
                parsed = json.loads(body or b"null")
            except ValueError:
                parsed = None
            fault = _take_fault(path, parsed if isinstance(parsed, dict) else {})
            if fault is not None and fault.get("mode") == "status":
                code = int(fault.get("code") or 503)
                self._record(path, self.headers.items(), body, code)
                self._json(code, _error_body(path, code, fault))
                return
            headers = dict(self.headers.items())
            req = httpx2.Request(
                "POST", f"http://wire.test{path}", headers=headers, content=body
            )
            # A response-patching fault (input/args) must not consume the underlying script step: one extra
            # invalid proposal may not shift every later step against a page state that never advanced. The
            # cursor is restored after patching, so the next call re-serves the step unpatched (TC-11.11).
            engine = _server.engine
            saved = (getattr(engine, "_step_idx", None), getattr(engine, "_last_seq", None))
            try:
                resp = asyncio.run(WireServer._handle(_server, req))
                status: int | None = resp.status_code
            except Exception as exc:  # pragma: no cover - a broken script surfaces here
                self._record(path, self.headers.items(), body, 500)
                self._json(500, {"error": f"wire-mock: {type(exc).__name__}: {exc}"})
                return
            if fault is not None:
                resp = _patch_response(path, resp, fault)
                status = resp.status_code
                if isinstance(saved[0], int) and saved[0] < getattr(engine, "_step_idx", saved[0]):
                    engine._step_idx = saved[0]  # noqa: SLF001 - test-fixture replay of the consumed step
                    engine._last_seq = saved[1]
            self._record(path, self.headers.items(), body, status)
            self.send_response(status)
            for k, v in resp.headers.items():
                if k.lower() not in {"transfer-encoding", "content-length", "connection"}:
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(resp.content)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(resp.content)
            return
        self._json(404, {"error": "not found"})

    def _control(self, path: str, query: str, body: bytes) -> None:
        global _server, _script_name, _fault  # noqa: PLW0603
        if path == "/__wire__/status":
            with _lock:
                armed = (
                    {"mode": _fault["mode"], "when": _fault["when"], "left": _fault["left"]}
                    if _fault is not None
                    else None
                )
            self._json(200, {"script": _script_name, "calls": _status(), "fault": armed})
            return
        if path == "/__wire__/requests":
            since = int((parse_qs(query).get("since") or ["0"])[0])
            with _lock:
                items = [r for r in _records if r["seq"] > since]
                self._json(200, {"seq": _seq, "items": items})
            return
        if path == "/__wire__/script":
            try:
                name = str(json.loads(body or b"{}").get("name", ""))
                engine = _load(name)
            except (ValueError, FileNotFoundError) as exc:
                self._json(400, {"error": f"cannot load script: {exc}"})
                return
            with _lock:
                _script_name = name
                _server = WireServer(engine)
                _fault = None
            self._json(200, {"script": name})
            return
        if path == "/__wire__/reset":
            with _lock:
                _server = WireServer(_load(_script_name))
                _fault = None
            self._json(200, {"script": _script_name})
            return
        if path == "/__wire__/fault":
            if self.command == "DELETE":
                with _lock:
                    _fault = None
                self._json(200, {"fault": None})
                return
            if self.command != "POST":
                self._json(405, {"error": "POST to arm, DELETE to disarm"})
                return
            try:
                cfg = json.loads(body or b"{}")
                mode = str(cfg.get("mode", ""))
                when = str(cfg.get("when", "any"))
                times = max(1, int(cfg.get("times") or 1))
                code = int(cfg.get("code") or 503)
            except (ValueError, TypeError, AttributeError):
                self._json(400, {"error": "fault body must be a JSON object with an integer code/times"})
                return
            if mode not in {"status", "input", "args"} or when not in {"any", "action", "extraction"}:
                self._json(400, {"error": "mode must be status|input|args; when any|action|extraction"})
                return
            if mode == "input" and not isinstance(cfg.get("value"), dict):
                self._json(400, {"error": "input fault requires a 'value' object"})
                return
            if mode == "args" and not isinstance(cfg.get("raw"), str):
                self._json(400, {"error": "args fault requires a 'raw' string"})
                return
            with _lock:
                _fault = {
                    "mode": mode,
                    "when": when,
                    "left": times,
                    "code": code,
                    "error_type": cfg.get("error_type"),
                    "value": cfg.get("value"),
                    "raw": cfg.get("raw"),
                }
            self._json(200, {"fault": {"mode": mode, "when": when, "left": times}})
            return
        self._json(404, {"error": "not found"})

    def do_GET(self) -> None:  # noqa: N802
        self._serve()

    def do_HEAD(self) -> None:  # noqa: N802
        self._serve()

    def do_POST(self) -> None:  # noqa: N802
        self._serve()

    def do_DELETE(self) -> None:  # noqa: N802
        if urlsplit(self.path).path == "/__wire__/requests":
            global _seq  # noqa: PLW0603
            with _lock:
                _records.clear()
            self._json(200, {"seq": _seq})
            return
        self._serve()


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)  # noqa: S104 - container-internal listener
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()

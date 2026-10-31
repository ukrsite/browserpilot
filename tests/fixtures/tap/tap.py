"""TAP: orchestrator-to-worker RPC recorder and fault proxy (QA 2.4 TAP, gap G-1). Compose test stack only.

Everything under `/__tap__/` is the control API (header `X-Tap-Token`); every other request is forwarded to the worker
and recorded. Rules inject a fault per route:

    POST /__tap__/rules   [{"route": "/rpc/execute", "action": "delay"|"drop"|"reset", "delay_ms": 500,
                            "hold_s": 120, "times": 1}]       (replaces the rule list; `times` omitted = forever)
    DELETE /__tap__/rules
    GET /__tap__/records[?since=<seq>]   -> {"items": [...]}
    DELETE /__tap__/records

`delay` waits then forwards; `drop` swallows the request and never answers (the caller times out); `reset` closes the
connection with a TCP RST. The Authorization and Cookie request headers are recorded as `<redacted>`: the RPC bearer
token never lands in the capture, so the capture itself is a clean channel for the canary scan.
Standard library only.
"""

from __future__ import annotations

import hmac
import http.client
import json
import os
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

UPSTREAM = os.environ.get("TAP_UPSTREAM", "http://browser-worker:9000")
CONTROL_TOKEN = os.environ.get("TAP_CONTROL_TOKEN", "")
PORT = int(os.environ.get("TAP_LISTEN_PORT", "9100"))
MAX_BODY = 4 * 1024 * 1024
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authorization",
              "proxy-authenticate", "content-length", "host"}
REDACTED_HEADERS = {"authorization", "cookie", "set-cookie", "proxy-authorization"}

_lock = threading.Lock()
_records: list[dict] = []
_rules: list[dict] = []
_seq = 0


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _redact(headers) -> dict[str, str]:
    return {k: ("<redacted>" if k.lower() in REDACTED_HEADERS else v) for k, v in headers}


def _take_rule(path: str) -> dict | None:
    with _lock:
        for rule in _rules:
            if path.startswith(rule["route"]) and rule.get("times", 1) != 0:
                if "times" in rule:
                    rule["times"] -= 1
                return dict(rule)
    return None


def _record(entry: dict) -> None:
    global _seq
    with _lock:
        _seq += 1
        entry["seq"] = _seq
        _records.append(entry)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "tap"

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - keep container logs free of request detail
        return

    # --- control API --------------------------------------------------------
    def _json(self, status: int, body: object) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def _control(self, body: bytes) -> None:
        url = urlsplit(self.path)
        if url.path == "/__tap__/health":
            return self._json(200, {"status": "ok"})
        supplied = self.headers.get("X-Tap-Token", "")
        if not CONTROL_TOKEN or not hmac.compare_digest(supplied.encode(), CONTROL_TOKEN.encode()):
            return self._json(401, {"error": "invalid tap token"})
        if url.path == "/__tap__/records" and self.command == "GET":
            since = int(parse_qs(url.query).get("since", ["0"])[0] or 0)
            with _lock:
                items = [r for r in _records if r["seq"] > since]
            return self._json(200, {"items": items})
        if url.path == "/__tap__/records" and self.command == "DELETE":
            with _lock:
                _records.clear()
            return self._json(200, {"cleared": True})
        if url.path == "/__tap__/rules" and self.command == "POST":
            rules = json.loads(body or b"[]")
            if not isinstance(rules, list) or any(
                not isinstance(r, dict) or r.get("action") not in {"delay", "drop", "reset"}
                or not isinstance(r.get("route"), str) for r in rules
            ):
                return self._json(422, {"error": "rules must be a list of {route, action: delay|drop|reset}"})
            with _lock:
                _rules[:] = rules
            return self._json(200, {"rules": len(rules)})
        if url.path == "/__tap__/rules" and self.command == "DELETE":
            with _lock:
                _rules.clear()
            return self._json(200, {"rules": 0})
        return self._json(404, {"error": "not found"})

    # --- proxy --------------------------------------------------------------
    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(min(length, MAX_BODY)) if length else b""
        if self.path.startswith("/__tap__/"):
            return self._control(body)
        started = time.monotonic()
        rule = _take_rule(urlsplit(self.path).path)
        entry = {
            "ts": time.time(), "method": self.command, "path": self.path,
            "request_headers": _redact(self.headers.items()), "request_body": _text(body),
            "action": rule["action"] if rule else "pass", "status": None, "response_body": None,
        }
        try:
            if rule and rule["action"] == "reset":
                entry["status"] = "reset"
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.close_connection = True
                self.connection.close()
                return
            if rule and rule["action"] == "drop":
                entry["status"] = "dropped"
                time.sleep(float(rule.get("hold_s", 120)))
                self.close_connection = True
                return
            if rule and rule["action"] == "delay":
                time.sleep(int(rule.get("delay_ms", 1000)) / 1000)
            host = urlsplit(UPSTREAM)
            conn = http.client.HTTPConnection(host.hostname, host.port or 80, timeout=300)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            try:
                conn.request(self.command, self.path, body=body or None, headers=headers)
                resp = conn.getresponse()
                payload = resp.read()
                entry["status"] = resp.status
                entry["response_body"] = _text(payload)
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in HOP_BY_HOP:
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            finally:
                conn.close()
        except (OSError, http.client.HTTPException) as exc:
            if entry["status"] is None:
                entry["status"] = f"error:{type(exc).__name__}"
            try:
                self._json(502, {"error": "upstream unavailable"})
            except OSError:
                pass
        finally:
            entry["duration_ms"] = int((time.monotonic() - started) * 1000)
            _record(entry)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)  # noqa: S104 - container-internal listener
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()

"""HTTP REST front end of the example ticket service.

Endpoints
  GET  /health                      no auth, readiness
  POST /tickets                     write token, requires Idempotency-Key
  GET  /tickets/{id}                read token
  GET  /tickets?reference=&idempotency_key=   read token, lookup used to reconcile after a lost response

The read token and the write token are different credentials with disjoint scopes: a write token cannot read
and a read token cannot write (D-A21). The service never redirects.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .store import IdempotencyConflict, TicketStore, ValidationError

MAX_BODY = 16 * 1024
MIN_TOKEN_LENGTH = 16
TICKET_PATH = re.compile(r"^/tickets/([0-9]{1,18})$")


def read_token(path: str) -> str:
    token = Path(path).read_text(encoding="utf-8").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise SystemExit(f"token in {path} is shorter than {MIN_TOKEN_LENGTH} characters")
    return token


class Handler(BaseHTTPRequestHandler):
    server_version = "example-tickets"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 10  # seconds per socket operation, so a stalled client cannot hold a thread

    # Set by make_server.
    store: TicketStore
    read_token: bytes
    write_token: bytes

    # -- helpers ---------------------------------------------------------------------------------
    def _send(self, status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(body, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, status: int, code: str, message: str, headers: dict[str, str] | None = None) -> None:
        self._send(status, {"error": {"code": code, "message": message}}, headers)

    def _scope(self) -> str | None:
        """Returns 'read', 'write' or None for the presented bearer token."""
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return None
        presented = auth[7:].encode("utf-8")
        is_read = hmac.compare_digest(presented, self.read_token)
        is_write = hmac.compare_digest(presented, self.write_token)
        return "read" if is_read else "write" if is_write else None

    def _authorize(self, needed: str) -> bool:
        scope = self._scope()
        if scope is None:
            self._error(401, "UNAUTHORIZED", "missing or invalid bearer token",
                        {"WWW-Authenticate": "Bearer"})
            return False
        if scope != needed:
            self._error(403, "FORBIDDEN", f"this credential cannot use the {needed} scope")
            return False
        return True

    # -- routes ----------------------------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        if url.path == "/health":
            try:
                self.store.ping()
            except Exception:
                return self._error(503, "UNAVAILABLE", "store unavailable")
            return self._send(200, {"status": "ok"})
        m = TICKET_PATH.fullmatch(url.path)
        if m:
            if not self._authorize("read"):
                return None
            ticket = self.store.get(int(m.group(1)))
            if ticket is None:
                return self._error(404, "NOT_FOUND", "ticket not found")
            return self._send(200, ticket)
        if url.path == "/tickets":
            if not self._authorize("read"):
                return None
            q = parse_qs(url.query, keep_blank_values=True)
            if set(q) - {"reference", "idempotency_key"} or any(len(v) != 1 for v in q.values()):
                return self._error(400, "INVALID_QUERY", "supported parameters: reference, idempotency_key")
            items = self.store.find(q.get("reference", [None])[0], q.get("idempotency_key", [None])[0])
            return self._send(200, {"items": items})
        return self._error(404, "NOT_FOUND", "no such route")

    def do_POST(self) -> None:  # noqa: N802
        # Early errors leave the body unread, so the connection must not be reused until it is consumed.
        self.close_connection = True
        url = urlsplit(self.path)
        if url.path != "/tickets":
            return self._error(404, "NOT_FOUND", "no such route")
        if not self._authorize("write"):
            return None
        key = self.headers.get("Idempotency-Key")
        if key is None:
            return self._error(400, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header is required")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self._error(415, "UNSUPPORTED_MEDIA_TYPE", "Content-Type must be application/json")
        length_header = self.headers.get("Content-Length")
        if length_header is None or not length_header.isdigit():
            return self._error(411, "LENGTH_REQUIRED", "Content-Length is required")
        length = int(length_header)
        if length > MAX_BODY:
            return self._error(413, "PAYLOAD_TOO_LARGE", f"body is limited to {MAX_BODY} bytes")
        try:
            raw = self.rfile.read(length)
            self.close_connection = False
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return self._error(400, "INVALID_JSON", "body is not valid JSON")
        try:
            result = self.store.create(key, payload)
        except ValidationError as e:
            return self._error(400, "VALIDATION_FAILED", str(e))
        except IdempotencyConflict:
            return self._error(409, "IDEMPOTENCY_CONFLICT",
                               "this Idempotency-Key was used with a different payload")
        headers = {"Location": f"/tickets/{result.ticket['id']}"}
        if result.replayed:
            headers["Idempotent-Replayed"] = "true"
        return self._send(200 if result.replayed else 201, result.ticket, headers)

    def _method_not_allowed(self) -> None:
        self._error(405, "METHOD_NOT_ALLOWED", "method not allowed", {"Allow": "GET, POST"})

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _method_not_allowed

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # Request line and status only. Authorization headers and bodies are never logged.
        sys.stderr.write(f"{self.address_string()} {format % args}\n")


def make_server(store: TicketStore, read: str, write: str, host: str = "127.0.0.1",
                port: int = 0) -> ThreadingHTTPServer:
    if hmac.compare_digest(read.encode(), write.encode()):
        raise ValueError("read and write tokens must differ")
    handler = type("BoundHandler", (Handler,), {
        "store": store, "read_token": read.encode("utf-8"), "write_token": write.encode("utf-8"),
    })
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def main() -> int:
    env = os.environ
    store = TicketStore(env.get("TICKETS_DB", "/data/tickets.sqlite3"))
    server = make_server(
        store,
        read_token(env["TICKETS_READ_TOKEN_FILE"]),
        read_token(env["TICKETS_WRITE_TOKEN_FILE"]),
        env.get("TICKETS_BIND", "127.0.0.1"),
        int(env.get("TICKETS_PORT", "8080")),
    )
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    print(f"example-tickets listening on {server.server_address[0]}:{server.server_address[1]}", flush=True)
    server.serve_forever()
    server.server_close()
    return 0

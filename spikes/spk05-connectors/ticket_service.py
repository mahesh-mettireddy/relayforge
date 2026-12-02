"""Small real ticket REST service (stdlib HTTP server). Synthetic data. Bearer token required."""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TICKETS = {"1": {"id": 1, "title": "printer jam", "status": "open"},
           "2": {"id": 2, "title": "vpn down", "status": "open"}}


def make_handler(token: str):
    class H(BaseHTTPRequestHandler):
        def _send(self, code, body, headers=None):
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.headers.get("Authorization") != f"Bearer {token}":
                return self._send(401, {"error": "unauthorized"})
            if self.path == "/redirect":
                return self._send(302, {}, {"Location": "http://127.0.0.1:1/evil"})
            if self.path == "/huge":
                return self._send(200, {"blob": "x" * 200_000})
            if self.path == "/badschema":
                return self._send(200, {"id": "not-int"})
            if self.path.startswith("/tickets/"):
                t = TICKETS.get(self.path.rsplit("/", 1)[1])
                return self._send(200, t) if t else self._send(404, {"error": "not found"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            self._send(405, {"error": "read-only"})
        do_PUT = do_DELETE = do_PATCH = do_POST

        def log_message(self, *a):
            pass
    return H


def serve(token: str, port: int = 0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(token))
    return srv


if __name__ == "__main__":
    s = serve(sys.argv[1], int(sys.argv[2]))
    print(s.server_address[1], flush=True)
    s.serve_forever()

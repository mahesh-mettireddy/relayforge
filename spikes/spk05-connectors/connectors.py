"""Spike connector adapters (SEC-79..SEC-84). Not production code."""
import hashlib
import json
import pathlib
import re
import urllib.error
import urllib.parse
import urllib.request

import psycopg


class Rejected(Exception):
    pass


# ---- SQL: named queries, typed params, read-only role, limits ----
NAMED = {"ticket_by_id": ("SELECT id, title FROM tickets_v WHERE tenant = %(tenant)s AND id = %(id)s", {"id": int, "tenant": str})}


def sql_read(dsn: str, name: str, params: dict, max_rows=100, timeout_ms=2000):
    if name not in NAMED:
        raise Rejected("unknown named query")
    stmt, types = NAMED[name]
    if set(params) != set(types) or any(type(params[k]) is not t for k, t in types.items()):
        raise Rejected("bad parameters")
    with psycopg.connect(dsn, options=f"-c statement_timeout={int(timeout_ms)} -c default_transaction_read_only=on") as c:
        cur = c.execute(stmt, params)
        rows = cur.fetchmany(max_rows + 1)
    if len(rows) > max_rows:
        raise Rejected("row limit exceeded")
    return rows


# ---- File: fixed root, canonicalize, no traversal/symlink escape, bounded ----
def file_read(root: pathlib.Path, rel: str, max_bytes=4096) -> dict:
    root = root.resolve()
    if "\x00" in rel or pathlib.PurePath(rel).is_absolute():
        raise Rejected("bad path")
    p = (root / rel)
    real = p.resolve()
    if root not in real.parents:
        raise Rejected("path escapes root")
    if p.is_symlink() or not real.is_file():
        raise Rejected("not a regular file")
    if real.suffix not in {".txt", ".csv"}:
        raise Rejected("type not allowed")
    if real.stat().st_size > max_bytes:
        raise Rejected("too large")
    data = real.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise Rejected("invalid encoding") from e
    return {"text": text, "sha256": hashlib.sha256(data).hexdigest(), "source": str(real.relative_to(root))}


# ---- REST: fixed host, GET path template, no redirects, schema, size bound ----
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def rest_get_ticket(base: str, token: str, ticket_id: int, max_bytes=65536, timeout=3):
    if type(ticket_id) is not int:
        raise Rejected("ticket_id must be int")
    return _rest(base, token, f"/tickets/{ticket_id}", max_bytes, timeout)


def _rest(base, token, path, max_bytes, timeout):
    if not re.fullmatch(r"/[a-z]+(/\d+)?", path):
        raise Rejected("path template")
    req = urllib.request.Request(base + path, method="GET", headers={"Authorization": f"Bearer {token}"})
    op = urllib.request.build_opener(_NoRedirect)
    try:
        with op.open(req, timeout=timeout) as r:
            raw = r.read(max_bytes + 1)
    except urllib.error.HTTPError as e:
        raise Rejected(f"http {e.code}") from e
    if len(raw) > max_bytes:
        raise Rejected("response too large")
    body = json.loads(raw)
    if not (isinstance(body, dict) and type(body.get("id")) is int and isinstance(body.get("title"), str)):
        raise Rejected("schema violation")
    return body


# ---- MCP: pinned descriptor hash, tool allowlist ----
def descriptor_hash(tool) -> str:
    d = {"name": tool.name, "description": tool.description, "schema": tool.inputSchema}
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()


async def mcp_call(session, allow: dict, tool: str, args: dict):
    """allow maps tool name to pinned descriptor hash."""
    if tool not in allow:
        raise Rejected("tool not allowlisted")
    listed = {t.name: t for t in (await session.list_tools()).tools}
    if tool not in listed or descriptor_hash(listed[tool]) != allow[tool]:
        raise Rejected("descriptor drift")
    res = await session.call_tool(tool, args)
    if res.isError:
        raise Rejected("tool error")
    text = "".join(c.text for c in res.content if getattr(c, "text", None) is not None)
    if len(text) > 4096:
        raise Rejected("result too large")
    return text

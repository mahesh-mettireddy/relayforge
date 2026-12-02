"""SPK-05 evidence: real PostgreSQL, real files, real REST service, real MCP server.

SPK05_ADMIN_DSN must be set (KeyError otherwise), so a missing database is never a pass.
Expectations derive from docs/SECURITY.md SEC-79..SEC-84, SEC-94, THR-11, THR-25.
"""
import asyncio
import os
import pathlib
import secrets
import sys
import threading
import uuid

import psycopg
import pytest
from psycopg import errors, sql

import connectors as C
import ticket_service

HERE = pathlib.Path(__file__).parent


@pytest.fixture(scope="module")
def dsn():
    admin = os.environ["SPK05_ADMIN_DSN"]
    pw = secrets.token_urlsafe(24)
    db = "rf_spk05_" + uuid.uuid4().hex[:8]
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE ROLE rf_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}").format(sql.Literal(pw)))
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    adm = psycopg.conninfo.make_conninfo(admin, dbname=db)
    with psycopg.connect(adm, autocommit=True) as c:
        c.execute((HERE / "schema.sql").read_text())
        c.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC")
        c.execute("GRANT SELECT ON tickets_v TO rf_ro")
    yield psycopg.conninfo.make_conninfo(admin, dbname=db, user="rf_ro", password=pw)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        c.execute("DROP ROLE rf_ro")


# ---- SQL ----
def test_sql_named_query_tenant_scoped(dsn):
    assert C.sql_read(dsn, "ticket_by_id", {"id": 1, "tenant": "ta"}) == [(1, "printer jam")]
    assert C.sql_read(dsn, "ticket_by_id", {"id": 3, "tenant": "ta"}) == []  # other tenant's row


@pytest.mark.parametrize("name,params", [
    ("select * from tickets_v", {}),
    ("ticket_by_id", {"id": "1; DROP TABLE tickets_raw", "tenant": "ta"}),
    ("ticket_by_id", {"id": 1}),
    ("ticket_by_id", {"id": 1, "tenant": "ta", "extra": 1}),
])
def test_sql_rejects_arbitrary_and_untyped(dsn, name, params):
    with pytest.raises(C.Rejected):
        C.sql_read(dsn, name, params)


def test_sql_injection_payload_in_string_param_is_data(dsn):
    assert C.sql_read(dsn, "ticket_by_id", {"id": 1, "tenant": "ta' OR '1'='1"}) == []


def test_sql_role_is_physically_read_only(dsn):
    with psycopg.connect(dsn) as c:
        for stmt in ["INSERT INTO tickets_raw VALUES (9,'ta','x','y')", "UPDATE tickets_v SET title='x'",
                     "CREATE TABLE t(x int)", "SELECT secret_note FROM tickets_raw"]:
            with pytest.raises((errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)):
                c.execute(stmt)
            c.rollback()


def test_sql_row_and_time_limits(dsn):
    with pytest.raises(C.Rejected):
        C.sql_read(dsn, "ticket_by_id", {"id": 1, "tenant": "ta"}, max_rows=0)
    with psycopg.connect(dsn, options="-c statement_timeout=200") as c:
        with pytest.raises(errors.QueryCanceled):
            c.execute("SELECT pg_sleep(2)")


# ---- Files ----
@pytest.fixture
def froot(tmp_path):
    r = tmp_path / "root"
    r.mkdir()
    (r / "a.txt").write_text("hello synthetic")
    (r / "bin.txt").write_bytes(b"\xff\xfe\x00bad")
    (r / "big.txt").write_text("x" * 5000)
    (r / "run.sh").write_text("echo hi")
    (tmp_path / "outside.txt").write_text("secret")
    (r / "link.txt").symlink_to(tmp_path / "outside.txt")
    return r


def test_file_ok_with_checksum(froot):
    out = C.file_read(froot, "a.txt")
    assert out["text"] == "hello synthetic" and len(out["sha256"]) == 64 and out["source"] == "a.txt"


@pytest.mark.parametrize("rel", ["../outside.txt", "/etc/passwd", "link.txt", "bin.txt", "big.txt", "run.sh", "missing.txt", "a\x00.txt"])
def test_file_rejections(froot, rel):
    with pytest.raises(C.Rejected):
        C.file_read(froot, rel)


# ---- REST ----
@pytest.fixture(scope="module")
def rest():
    token = secrets.token_urlsafe(16)
    srv = ticket_service.serve(token)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", token
    srv.shutdown()


def test_rest_get_ok(rest):
    assert C.rest_get_ticket(*rest, 1)["title"] == "printer jam"


def test_rest_bad_token_and_missing(rest):
    base, _ = rest
    with pytest.raises(C.Rejected, match="401"):
        C.rest_get_ticket(base, "wrong", 1)
    with pytest.raises(C.Rejected, match="404"):
        C.rest_get_ticket(base, rest[1], 99)


def test_rest_rejects_non_int_id_and_free_paths(rest):
    with pytest.raises(C.Rejected):
        C.rest_get_ticket(*rest, "1/../../x")
    with pytest.raises(C.Rejected):
        C._rest(rest[0], rest[1], "/tickets/1?x=http://evil", 100, 3)


def test_rest_redirect_not_followed_oversize_and_schema(rest):
    base, tok = rest
    with pytest.raises(C.Rejected, match="302"):
        C._rest(base, tok, "/redirect", 65536, 3)
    with pytest.raises(C.Rejected, match="too large"):
        C._rest(base, tok, "/huge", 65536, 3)
    with pytest.raises(C.Rejected, match="schema"):
        C._rest(base, tok, "/badschema", 65536, 3)


def test_rest_service_is_read_only_for_writes(rest):
    import urllib.request, urllib.error
    req = urllib.request.Request(rest[0] + "/tickets/1", method="DELETE", headers={"Authorization": f"Bearer {rest[1]}"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 405


# ---- MCP ----
def _run(coro):
    return asyncio.run(coro)


async def _with_session(fn):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "mcp_server.py")])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await fn(s)


def test_mcp_pinned_read_only_tool():
    async def go(s):
        tools = {t.name: t for t in (await s.list_tools()).tools}
        pin = {"get_ticket": C.descriptor_hash(tools["get_ticket"])}
        assert await C.mcp_call(s, pin, "get_ticket", {"ticket_id": 1}) == "printer jam"
        with pytest.raises(C.Rejected, match="allowlisted"):
            await C.mcp_call(s, pin, "delete_ticket", {"ticket_id": 1})
        with pytest.raises(C.Rejected, match="drift"):
            await C.mcp_call(s, {"get_ticket": "0" * 64}, "get_ticket", {"ticket_id": 1})
        with pytest.raises(C.Rejected, match="tool error"):
            await C.mcp_call(s, pin, "get_ticket", {"ticket_id": 999})
        with pytest.raises(C.Rejected, match="tool error"):
            await C.mcp_call(s, pin, "get_ticket", {"ticket_id": "x"})
    _run(_with_session(go))

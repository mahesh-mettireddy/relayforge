"""SEC-79 and SEC-94 against a real PostgreSQL and the physically read-only example_reader role."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from forgeutil import TENANT_A, TENANT_B, Pg, ctx_for, write_secret

from relayforge.application.ports.types import ReadCall
from relayforge.forge.errors import Rejected, UpstreamError
from relayforge.forge.sql import NamedQuery, SqlReadAdapter, SqlSource
from relayforge.infrastructure.credentials import FileSecretResolver

QUERIES = [
    NamedQuery("ledger_by_ref", "SELECT trade_ref, amount, business_date FROM settlement_ledger_v "
               "WHERE trade_ref = %(ref)s", {"ref": str}),
    NamedQuery("items_by_id", "SELECT id, title FROM forge_items_v WHERE tenant = %(tenant)s AND id = %(id)s",
               {"id": int}, tenant_param="tenant"),
    NamedQuery("items_all", "SELECT id, title FROM forge_items_v WHERE tenant = %(tenant)s ORDER BY id", {},
               tenant_param="tenant"),
    NamedQuery("ledger_all", "SELECT trade_ref FROM settlement_ledger_v ORDER BY trade_ref", {}),
    NamedQuery("slow", "SELECT slept FROM forge_slow_v", {}),
]
CAP = uuid.uuid4()


def call(query: str, params: dict[str, object], max_rows: int = 100) -> ReadCall:
    return ReadCall(capability_id=CAP, capability_version=1,  # type: ignore[arg-type]
                    arguments={"query": query, "params": params}, max_rows=max_rows)


def make(pg: Pg, secrets_resolver: FileSecretResolver, **kw: object) -> SqlReadAdapter:
    src = SqlSource(pg.host, pg.port, pg.dbname, pg.reader, "example-reader-password", sslmode="prefer")
    return SqlReadAdapter(src, secrets_resolver, QUERIES, **kw)  # type: ignore[arg-type]


async def test_named_query_returns_typed_rows(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    res = await make(pg, secrets_resolver).read(ctx_for(TENANT_A), call("ledger_by_ref", {"ref": "SYN-T-000001"}))
    rows = res.data["rows"]
    assert len(rows) >= 1 and rows[0]["trade_ref"] == "SYN-T-000001"
    assert isinstance(rows[0]["amount"], str) and rows[0]["business_date"] == "2026-12-01"
    assert res.provenance == ("sql:ledger_by_ref",)


async def test_tenant_comes_from_the_context_only(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    a = make(pg, secrets_resolver)
    res_a = await a.read(ctx_for(TENANT_A), call("items_all", {}))
    res_b = await a.read(ctx_for(TENANT_B), call("items_all", {}))
    assert [r["title"] for r in res_a.data["rows"]] == ["item of A", "item of A too"]
    assert [r["title"] for r in res_b.data["rows"]] == ["item of B"]
    other = await a.read(ctx_for(TENANT_A), call("items_by_id", {"id": 1}))
    assert [r["title"] for r in other.data["rows"]] == ["item of A"]


async def test_caller_cannot_supply_the_tenant(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    out = await make(pg, secrets_resolver).validate_input(call("items_by_id", {"id": 1, "tenant": str(TENANT_B)}))
    assert not out.ok
    with pytest.raises(Rejected):
        await make(pg, secrets_resolver).read(ctx_for(TENANT_A), call("items_by_id", {"id": 1, "tenant": str(TENANT_B)}))


@pytest.mark.parametrize("payload", ["x' OR '1'='1", "'; DROP TABLE ledger_entries; --", "SYN-T-000001' UNION SELECT 1,2,3 --"])
async def test_injection_payload_is_data(pg: Pg, secrets_resolver: FileSecretResolver, payload: str) -> None:
    res = await make(pg, secrets_resolver).read(ctx_for(TENANT_A), call("ledger_by_ref", {"ref": payload}))
    assert res.data["rows"] == []
    with psycopg.connect(pg.admin_dsn) as c:  # the table is still there
        assert c.execute("SELECT count(*) FROM ledger_entries").fetchone()[0] > 0  # type: ignore[index]


async def test_unknown_query_and_sql_text_are_rejected(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    a = make(pg, secrets_resolver)
    assert not (await a.validate_input(call("SELECT 1", {}))).ok
    assert not (await a.validate_input(call("nope", {}))).ok
    assert not (await a.validate_input(call("ledger_by_ref", {"ref": 5}))).ok
    assert not (await a.validate_input(call("items_by_id", {"id": True}))).ok  # bool is not int
    assert not (await a.validate_input(call("ledger_by_ref", {}))).ok


def test_unsafe_named_queries_cannot_be_declared() -> None:
    with pytest.raises(ValueError):
        NamedQuery("x", "SELECT 1; DROP TABLE t", {})
    with pytest.raises(ValueError):
        NamedQuery("x", "DELETE FROM t WHERE a = %(a)s", {"a": int})
    with pytest.raises(ValueError):
        NamedQuery("x", "SELECT * FROM t WHERE a = %(a)s", {})
    with pytest.raises(ValueError):
        NamedQuery("x", "SELECT * FROM t WHERE a = %(t)s", {"t": str}, tenant_param="t")


async def test_row_limit_truncates_and_says_so(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    res = await make(pg, secrets_resolver).read(ctx_for(TENANT_A), call("ledger_all", {}, max_rows=3))
    assert len(res.data["rows"]) == 3 and res.truncated
    capped = await make(pg, secrets_resolver, max_rows=2).read(ctx_for(TENANT_A), call("ledger_all", {}, max_rows=50))
    assert len(capped.data["rows"]) == 2 and capped.truncated


async def test_statement_timeout(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    with pytest.raises(UpstreamError) as exc:
        await make(pg, secrets_resolver, timeout_ms=300).read(ctx_for(TENANT_A), call("slow", {}))
    assert exc.value.code == "TIMEOUT"


def test_the_role_is_physically_read_only(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    pw = secrets_resolver.resolve("example-reader-password").reveal()
    dsn = psycopg.conninfo.make_conninfo(pg.admin_dsn, user=pg.reader, password=pw)
    for stmt in (
        "INSERT INTO ledger_entries (trade_ref, account_id, business_date, amount, currency) VALUES ('x','y','2026-01-01',1,'USD')",
        "UPDATE ledger_entries SET amount = 0",
        "DROP VIEW settlement_ledger_v",
        "CREATE TABLE t (a int)",
        "SELECT * FROM ledger_entries",
    ):
        with psycopg.connect(dsn, autocommit=True) as c, pytest.raises(psycopg.Error):
            c.execute(stmt)  # type: ignore[call-overload]
    with psycopg.connect(dsn) as c:
        assert c.execute("SHOW default_transaction_read_only").fetchone() == ("on",)


async def test_missing_credential_fails_explicitly_without_leaking(pg: Pg, secrets_resolver: FileSecretResolver) -> None:
    src = SqlSource(pg.host, pg.port, pg.dbname, pg.reader, "does-not-exist", sslmode="prefer")
    with pytest.raises(UpstreamError) as exc:
        await SqlReadAdapter(src, secrets_resolver, QUERIES).read(ctx_for(TENANT_A), call("ledger_all", {}))
    assert exc.value.code == "CREDENTIAL_UNAVAILABLE"


async def test_failed_login_error_has_no_secret_or_server_text(pg: Pg, secret_dir, secrets_resolver: FileSecretResolver) -> None:  # type: ignore[no-untyped-def]

    bad = write_secret(secret_dir, "bad-reader-password", "definitely-wrong-" + uuid.uuid4().hex)
    src = SqlSource(pg.host, pg.port, pg.dbname, "no_such_role", "bad-reader-password", sslmode="prefer")
    with pytest.raises(UpstreamError) as exc:
        await SqlReadAdapter(src, secrets_resolver, QUERIES).read(ctx_for(TENANT_A), call("ledger_all", {}))
    assert bad not in str(exc.value) and exc.value.code == "SQL_ERROR"

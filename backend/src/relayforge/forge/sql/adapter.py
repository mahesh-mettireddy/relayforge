"""SQL read adapter: named, parameterized queries through a physically read-only role (SEC-79, SEC-94).

The caller names a query and supplies typed parameters. It never supplies SQL text. The tenant parameter is
bound from the verified TenantContext and cannot be passed by the caller. Statement timeout and row limit
apply. The password is resolved from a secret file at call time and never logged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import psycopg
from psycopg import conninfo, errors

from relayforge.application.ports.secrets import SecretError, SecretResolver
from relayforge.application.ports.types import ReadCall, ReadResult, ValidationOutcome
from relayforge.domain.ids import TenantContext
from relayforge.forge.errors import Rejected, UpstreamError

_PLACEHOLDER = re.compile(r"%\((\w+)\)s")
_ALLOWED_TYPES = (int, str, bool, Decimal, date)


@dataclass(frozen=True)
class NamedQuery:
    """`sql` uses `%(name)s` placeholders only. `tenant_param` names the placeholder bound from the context.

    A query with `tenant_param=None` reads a source that is not multi-tenant (for example a single-tenant
    example database). That is an explicit decision recorded in the registration, not a default.
    """

    name: str
    sql: str
    params: Mapping[str, type]
    tenant_param: str | None = None

    def __post_init__(self) -> None:
        if ";" in self.sql:
            raise ValueError("one statement per named query")
        if not self.sql.lstrip().upper().startswith("SELECT"):
            raise ValueError("named queries are SELECT statements")
        used = set(_PLACEHOLDER.findall(self.sql))
        declared = set(self.params) | ({self.tenant_param} if self.tenant_param else set())
        if used != declared:
            raise ValueError("placeholders and declared parameters differ")
        if self.tenant_param in self.params:
            raise ValueError("the tenant parameter is not caller-supplied")
        if any(t not in _ALLOWED_TYPES for t in self.params.values()):
            raise ValueError("unsupported parameter type")


@dataclass(frozen=True)
class SqlSource:
    host: str
    port: int
    dbname: str
    user: str
    password_ref: str
    sslmode: str = "verify-full"  # tests against a local scratch database set it explicitly
    connect_timeout_s: int = 5


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):  # includes datetime
        return value.isoformat()
    return value


class SqlReadAdapter:
    def __init__(
        self,
        source: SqlSource,
        secrets: SecretResolver,
        queries: Sequence[NamedQuery],
        *,
        timeout_ms: int = 3000,
        max_rows: int = 1000,
    ) -> None:
        if timeout_ms < 1 or max_rows < 1:
            raise ValueError("limits are positive")
        self._source = source
        self._secrets = secrets
        self._queries = {q.name: q for q in queries}
        self._timeout_ms = timeout_ms
        self._max_rows = max_rows

    def _parse(self, call: ReadCall) -> tuple[NamedQuery, dict[str, Any]]:
        args = call.arguments
        if set(args) != {"query", "params"} or not isinstance(args["query"], str):
            raise Rejected("arguments are {query, params}")
        query = self._queries.get(args["query"])
        if query is None:
            raise Rejected("unknown named query")
        params = args["params"]
        if not isinstance(params, Mapping) or set(params) != set(query.params):
            raise Rejected("bad parameters")
        for key, typ in query.params.items():
            if type(params[key]) is not typ:  # exact type: bool is not int
                raise Rejected(f"parameter {key} must be {typ.__name__}")
        return query, dict(params)

    async def validate_input(self, call: ReadCall) -> ValidationOutcome:
        try:
            self._parse(call)
        except Rejected as exc:
            return ValidationOutcome(ok=False, errors=(str(exc),))
        if call.max_rows < 1:
            return ValidationOutcome(ok=False, errors=("max_rows must be positive",))
        return ValidationOutcome(ok=True)

    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult:
        query, params = self._parse(call)
        if query.tenant_param:
            params[query.tenant_param] = str(ctx.tenant_id)
        limit = max(1, min(call.max_rows, self._max_rows))
        try:
            password = self._secrets.resolve(self._source.password_ref).reveal()
        except SecretError as exc:
            raise UpstreamError("credential unavailable", code="CREDENTIAL_UNAVAILABLE") from exc
        s = self._source
        dsn = conninfo.make_conninfo(
            host=s.host, port=s.port, dbname=s.dbname, user=s.user, password=password,
            sslmode=s.sslmode, connect_timeout=s.connect_timeout_s,
            options=f"-c statement_timeout={int(self._timeout_ms)} -c default_transaction_read_only=on",
        )
        try:
            async with await psycopg.AsyncConnection.connect(dsn) as conn:
                await conn.set_read_only(True)
                cur = await conn.execute(query.sql, params)
                cols = [d.name for d in (cur.description or [])]
                rows = await cur.fetchmany(limit + 1)
        except errors.QueryCanceled as exc:
            raise UpstreamError("statement timeout", code="TIMEOUT") from exc
        except psycopg.Error as exc:
            # Class name only: server messages can echo data or connection details.
            raise UpstreamError(f"sql source failed: {type(exc).__name__}", code="SQL_ERROR") from exc
        truncated = len(rows) > limit
        data = [{c: _plain(v) for c, v in zip(cols, row, strict=True)} for row in rows[:limit]]
        return ReadResult(
            data={"rows": data}, resource_version=None, truncated=truncated, provenance=(f"sql:{query.name}",)
        )

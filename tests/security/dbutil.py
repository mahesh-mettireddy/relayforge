"""Helpers shared by the database security suite."""
import uuid
from typing import Any

import psycopg


def q(dsn: str, query: str, tenant: uuid.UUID | None = None, params: Any = None) -> list[tuple[Any, ...]]:
    """One explicit transaction. The tenant is set transaction-local as the first statement (DATA-RLS-03)."""
    with psycopg.connect(dsn) as c:
        with c.transaction():
            if tenant:
                c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            cur = c.execute(query, params)  # type: ignore[arg-type]
            return cur.fetchall() if cur.description else []


def execute(dsn: str, query: str, tenant: uuid.UUID | None = None, params: Any = None) -> int:
    """Run a statement in its own transaction and return the affected row count."""
    with psycopg.connect(dsn) as c:
        with c.transaction():
            if tenant:
                c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            return c.execute(query, params).rowcount  # type: ignore[arg-type]

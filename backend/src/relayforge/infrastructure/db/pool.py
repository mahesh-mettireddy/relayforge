"""Connection pool for the API process (DATA-RLS-03, A2-33).

Connections are not autocommit. Every checkout is verified clean: a connection that still carries a tenant
context from a previous borrower is discarded by the pool, never handed out.
"""

from collections.abc import Callable
from contextlib import AbstractContextManager

import psycopg
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from relayforge.infrastructure.db.tenant_context import assert_clean_checkout

ConnectionProvider = Callable[[], AbstractContextManager["psycopg.Connection[TupleRow]"]]


def _check(conn: "psycopg.Connection[TupleRow]") -> None:
    try:
        assert_clean_checkout(conn)
    finally:
        conn.rollback()


def build_pool(
    dsn: str, *, min_size: int, max_size: int, timeout: float
) -> "ConnectionPool[psycopg.Connection[TupleRow]]":
    """The pool is created closed. The caller opens it at startup and closes it at shutdown."""
    return ConnectionPool(
        dsn,
        min_size=min_size,
        max_size=max_size,
        timeout=timeout,
        check=_check,
        open=False,
        kwargs={"autocommit": False},
        name="relayforge-api",
    )

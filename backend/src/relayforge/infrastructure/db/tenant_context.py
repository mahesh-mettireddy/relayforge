"""Transaction-local tenant context and compare-and-set updates (DATA-RLS-03, DATA-CAS-01, DATA-GEN-08).

The tenant is set with set_config(..., is_local => true) as the first statement of an explicit transaction,
so the value disappears at commit or rollback and a pooled connection cannot carry it to the next borrower.
Autocommit would end the setting with the one-statement transaction and silently return zero rows, so
repositories refuse it (A2-33). Session-level SET is never used.
"""
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow


class TenantContextError(RuntimeError):
    """The connection is not in a state where a tenant context is safe."""


class RevisionConflict(Exception):
    """Compare-and-set matched zero rows. The API maps this to 409 or 412."""


def assert_clean_checkout(conn: "psycopg.Connection[TupleRow]") -> None:
    """Connection checkout hook: no tenant context may be left over from a previous borrower."""
    row = conn.execute("SELECT current_setting('app.tenant_id', true)").fetchone()
    leftover = row[0] if row else None
    if leftover not in (None, ""):
        raise TenantContextError("a pooled connection carries a tenant context")


@contextmanager
def tenant_transaction(
    conn: "psycopg.Connection[TupleRow]", tenant_id: UUID
) -> Iterator["psycopg.Connection[TupleRow]"]:
    """Open an explicit transaction with the tenant set as its first statement."""
    if conn.autocommit:
        raise TenantContextError("repositories must not run in autocommit mode")
    with conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
        yield conn


@contextmanager
def identity_transaction(
    conn: "psycopg.Connection[TupleRow]", issuer: str, subject: str
) -> Iterator["psycopg.Connection[TupleRow]"]:
    """Identity lookup before the tenant is known (DATA-RLS-05). Set only after token verification."""
    if conn.autocommit:
        raise TenantContextError("repositories must not run in autocommit mode")
    with conn.transaction():
        conn.execute(
            "SELECT set_config('app.issuer', %s, true), set_config('app.subject', %s, true)",
            (issuer, subject),
        )
        yield conn


def compare_and_set(
    conn: "psycopg.Connection[TupleRow]",
    table: str,
    tenant_id: UUID,
    row_id: UUID,
    expected_revision: int,
    assignments: Mapping[str, Any],
    *,
    revision_column: str = "revision",
    id_column: str = "id",
) -> int:
    """Compare-and-set: bump the revision and updated_at where tenant_id, id and the expected revision match.

    Returns the new revision. Raises RevisionConflict when no row matched. Table and column names are
    identifiers composed with psycopg.sql, values are bound parameters.
    """
    if conn.autocommit:
        raise TenantContextError("repositories must not run in autocommit mode")
    sets: list[sql.Composable] = [sql.SQL("{} = %s").format(sql.Identifier(col)) for col in assignments]
    sets.append(sql.SQL("{rev} = {rev} + 1").format(rev=sql.Identifier(revision_column)))
    sets.append(sql.SQL("updated_at = now()"))
    query = sql.SQL(
        "UPDATE {t} SET {sets} WHERE tenant_id = %s AND {idc} = %s AND {rev} = %s RETURNING {rev}"
    ).format(
        t=sql.Identifier(table),
        sets=sql.SQL(", ").join(sets),
        idc=sql.Identifier(id_column),
        rev=sql.Identifier(revision_column),
    )
    params = [*assignments.values(), tenant_id, row_id, expected_revision]
    row = conn.execute(query, params).fetchone()
    if row is None:
        raise RevisionConflict(f"{table} {row_id} is not at revision {expected_revision}")
    return int(row[0])

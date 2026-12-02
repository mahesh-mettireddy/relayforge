"""Persisted reconcile-only flag (RF-B09). Synchronous psycopg, called inside the caller's transaction.

Table `recovery_mode` (migration 0004): one platform row (`tenant_id IS NULL`, seeded NORMAL) and optional tenant
rows. A guard trigger requires a non-blank reason, entered_by and backup_id to enter, and left_at,
left_authorized_by and report_sha256 to leave; it maintains revision and updated_at, and refuses to delete a
platform row or a row that is not NORMAL. An append-only `recovery_mode_events` table records every change. Only
rf_admin writes. Service roles read `tenant_id, state` through the recovery_scope row level security policy. Without the table, or without the platform row, every dispatch fails closed with
`RecoveryModeUnavailable`.

Race freedom without a write grant for the workers: the claim transaction takes a SHARED transaction advisory lock
and then reads the flag. Entering the mode takes the EXCLUSIVE lock, so a claim that began before the flag
commits finishes first and every later claim sees RECONCILE_ONLY.

Platform scope is operated by a role that sees all tenants (rf_admin). Workers only read.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg import errors as pgerr

from relayforge.application.dispatch.errors import (
    RecoveryConditionsNotMet,
    RecoveryModeActive,
    RecoveryModeUnavailable,
)
from relayforge.application.dispatch.recovery import (
    RecoveryAuthorization,
    RecoveryEvidence,
    evaluate_leave_conditions,
)

Conn = Any
LOCK_KEY = 0x5246_0B09  # advisory lock key of the flag, one per database


def assert_dispatch_allowed(conn: Conn, tenant_id: UUID) -> None:
    """Called first inside every claim and intent transaction. Raises RecoveryModeActive or
    RecoveryModeUnavailable, so the caller's transaction rolls back and nothing is consumed."""
    conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (LOCK_KEY,))
    try:
        # Service roles read only (tenant_id, state, revision) under the recovery_scope policy: the platform row plus
        # the row of the transaction's tenant. The policy keys on app.tenant_id, so it must be the claim's tenant.
        scoped = conn.execute("SELECT rf_current_tenant()").fetchone()
        if scoped is None or scoped[0] != tenant_id:
            raise RecoveryModeUnavailable("claim transaction has no matching tenant context")
        rows = conn.execute(
            "SELECT tenant_id, state FROM recovery_mode WHERE tenant_id IS NULL OR tenant_id = rf_current_tenant()"
        ).fetchall()
    except (pgerr.UndefinedTable, pgerr.UndefinedFunction, pgerr.InsufficientPrivilege) as exc:
        raise RecoveryModeUnavailable("recovery-mode flag cannot be read") from exc
    if sum(1 for r in rows if r[0] is None) != 1:
        raise RecoveryModeUnavailable("no platform recovery-mode row")
    for tenant, state in rows:
        if state == "RECONCILE_ONLY":
            raise RecoveryModeActive("platform is in reconcile-only mode" if tenant is None else
                                     "tenant is in reconcile-only mode")  # fmt: skip
        if state != "NORMAL":
            raise RecoveryModeUnavailable("unknown recovery-mode state")


def enter_recovery_mode(
    conn: Conn,
    *,
    tenant_id: UUID | None,
    entered_by: str,
    backup_id: str,
    reason: str,
    now: datetime | None = None,
) -> bool:
    """Turn reconcile-only mode on. Idempotent: returns False when it was already on (the first entry stays)."""
    if not entered_by.strip() or not backup_id.strip() or not reason.strip():
        raise ValueError("entered_by, backup_id and reason are required")
    at = now or datetime.now(UTC)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        cur = conn.execute(
            "UPDATE recovery_mode SET state = 'RECONCILE_ONLY', entered_at = %s, entered_by = %s, backup_id = %s, "
            "reason = %s, left_at = NULL, left_authorized_by = NULL, report_sha256 = NULL "
            "WHERE tenant_id IS NOT DISTINCT FROM %s AND state = 'NORMAL'",
            (at, entered_by, backup_id, reason[:500], tenant_id),
        )
        if cur.rowcount == 1:
            return True
        row = conn.execute(
            "SELECT state FROM recovery_mode WHERE tenant_id IS NOT DISTINCT FROM %s", (tenant_id,)
        ).fetchone()
        if row is not None:
            return False
        if tenant_id is None:
            raise RecoveryModeUnavailable("no platform recovery-mode row to switch")
        conn.execute(
            "INSERT INTO recovery_mode (id, tenant_id, state, entered_at, entered_by, backup_id, reason) "
            "VALUES (gen_random_uuid(), %s, 'RECONCILE_ONLY', %s, %s, %s, %s)",
            (tenant_id, at, entered_by, backup_id, reason[:500]),
        )
        return True


def _collect(conn: Conn, tenant_id: UUID | None, row: tuple[Any, ...], now: datetime) -> RecoveryEvidence:
    entered_at, entered_by, backup_id = row
    t = tenant_id
    claims = conn.execute(
        "SELECT count(*) FROM action_proposals p LEFT JOIN action_intents i "
        "ON i.tenant_id = p.tenant_id AND i.action_id = p.id "
        "WHERE (%s::uuid IS NULL OR p.tenant_id = %s) AND (p.status = 'DISPATCHING' "
        "OR (p.status = 'INTENT_RECORDED' AND i.dispatch_state = 'CLAIMED'))",
        (t, t),
    ).fetchone()[0]
    unknown = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM resource_reservations r "
        "WHERE r.tenant_id = p.tenant_id AND r.resource_key = p.resource_key "
        "AND r.state IN ('HELD','QUARANTINED'))) "
        "FROM action_proposals p WHERE (%s::uuid IS NULL OR p.tenant_id = %s) AND p.status = 'OUTCOME_UNKNOWN'",
        (t, t),
    ).fetchone()
    epochs = conn.execute(
        "SELECT id, revocation_epoch FROM tenants WHERE (%s::uuid IS NULL OR id = %s)", (t, t)
    ).fetchall()
    return RecoveryEvidence(
        entered_at=entered_at,
        entered_by=entered_by,
        backup_id=backup_id,
        now=now,
        unresolved_claims=int(claims),
        unknown_actions=int(unknown[0]),
        unknown_without_reservation=int(unknown[1]),
        revocation_epochs={str(i): int(e) for i, e in epochs},
    )


def leave_recovery_mode(
    conn: Conn,
    *,
    tenant_id: UUID | None,
    authorization: RecoveryAuthorization,
    report: bytes,
    now: datetime | None = None,
) -> None:
    """Turn reconcile-only mode off only when every condition holds. Raises RecoveryConditionsNotMet and changes
    nothing otherwise. Run it as a role that can see the scope: for the platform row, all tenants."""
    at = now or datetime.now(UTC)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        if tenant_id is None:
            bypass = conn.execute(
                "SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user"
            ).fetchone()
            if not bypass or not bypass[0]:
                raise RecoveryConditionsNotMet(["PLATFORM_SCOPE_NEEDS_CROSS_TENANT_ROLE"])
        row = conn.execute(
            "SELECT entered_at, entered_by, backup_id FROM recovery_mode "
            "WHERE tenant_id IS NOT DISTINCT FROM %s AND state = 'RECONCILE_ONLY' FOR UPDATE",
            (tenant_id,),
        ).fetchone()
        if row is None:
            raise RecoveryConditionsNotMet(["NOT_IN_RECONCILE_ONLY_MODE"])
        # Unresolved facts are read under the exclusive lock: no claim can start while they are evaluated.
        failed = evaluate_leave_conditions(_collect(conn, tenant_id, row, at), authorization, report)
        if failed:
            raise RecoveryConditionsNotMet(failed)
        conn.execute(
            "UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "
            "left_at = %s, left_authorized_by = %s, report_sha256 = %s "
            "WHERE tenant_id IS NOT DISTINCT FROM %s",
            (at, authorization.authorized_by, hashlib.sha256(report).digest(), tenant_id),
        )


def recovery_state(conn: Conn, tenant_id: UUID | None) -> str | None:
    row = conn.execute(
        "SELECT state FROM recovery_mode WHERE tenant_id IS NOT DISTINCT FROM %s", (tenant_id,)
    ).fetchone()
    return None if row is None else str(row[0])


__all__ = [
    "assert_dispatch_allowed",
    "enter_recovery_mode",
    "leave_recovery_mode",
    "psycopg",
    "recovery_state",
]

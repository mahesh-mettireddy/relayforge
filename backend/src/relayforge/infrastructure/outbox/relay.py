"""Outbox relay (OBX-02..OBX-10). Runs as rf_relay.

Claim in a short transaction, send with no database transaction open, acknowledge in a second short
transaction that sets the row tenant first (OBX-13). A stale relay (claim_generation changed) changes nothing.
Rows are independent: a failing row never blocks a later row (OBX-02). Exceptions that are not `Exception`
(a process kill, or a crash injected by a test) propagate and leave the lease to expire (OBX-07).
"""

import logging
import random
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import TupleRow

from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.outbox.gateway import SendOutcome, WorkflowGateway

log = logging.getLogger("relayforge.relay")

START_KINDS: Mapping[str, str] = {
    "START_RUN": "RunWorkflow",
    "START_VALIDATION": "ValidationWorkflow",
    "START_EVAL_RUN": "EvalRunWorkflow",
    "START_RECONCILIATION": "ActionReconciliationWorkflow",
}
SIGNAL_KINDS: Mapping[str, str] = {
    "SIGNAL_COMMAND": "command_wakeup",
    "SIGNAL_APPROVAL_DECISION": "approval_decision",
    "SIGNAL_INVALIDATION": "invalidation",
    "SIGNAL_RECONCILIATION": "reconciliation_requested",
}


def run_workflow_id(tenant_id: uuid.UUID, run_id: uuid.UUID) -> str:
    """OBX-03: derived from tenant and run only, canonical lowercase hyphenated UUIDs."""
    return f"rf-run-{tenant_id}-{run_id}"


@dataclass(frozen=True)
class RelayConfig:
    owner: str
    task_queue: str
    batch_size: int = 20
    lease_seconds: float = 60.0  # OBX-10: longer than the request timeout plus a margin
    backoff_base_seconds: float = 1.0
    backoff_cap_seconds: float = 300.0
    alert_attempts: int = 10


@dataclass(frozen=True)
class OutboxRow:
    tenant_id: uuid.UUID
    id: uuid.UUID
    kind: str
    workflow_id: str
    run_id: uuid.UUID | None
    subject_type: str | None
    subject_id: uuid.UUID | None
    command_id: uuid.UUID | None
    ref_id: uuid.UUID | None
    payload: dict[str, Any]
    attempt: int
    claim_generation: int


@dataclass
class RelayStats:
    claimed: int = 0
    delivered: int = 0
    failed: int = 0
    alerts: int = 0


class OutboxRelay:
    def __init__(self, gateway: WorkflowGateway, config: RelayConfig) -> None:
        self._gateway = gateway
        self._cfg = config

    def backoff_seconds(self, attempt: int) -> float:
        """OBX-08: exponential backoff with a cap and jitter."""
        base = min(self._cfg.backoff_cap_seconds, self._cfg.backoff_base_seconds * (2 ** max(attempt - 1, 0)))
        return float(base + random.uniform(0, base / 4))  # noqa: S311 (jitter, not a security value)

    def claim(self, conn: "psycopg.Connection[TupleRow]") -> list[OutboxRow]:
        """OBX-02: claim a batch with FOR UPDATE SKIP LOCKED. No network I/O inside this transaction."""
        with conn.transaction():
            cur = conn.execute(
                """
                UPDATE outbox o SET state = 'CLAIMED', lease_owner = %(owner)s,
                       lease_expires_at = now() + make_interval(secs => %(lease)s),
                       claim_generation = o.claim_generation + 1, attempt = o.attempt + 1
                WHERE (o.tenant_id, o.id) IN (
                    SELECT tenant_id, id FROM outbox
                    WHERE (state = 'PENDING' OR (state = 'CLAIMED' AND lease_expires_at < now()))
                      AND next_attempt_at <= now()
                    ORDER BY next_attempt_at, ordinal
                    LIMIT %(batch)s FOR UPDATE SKIP LOCKED)
                RETURNING o.tenant_id, o.id, o.kind, o.workflow_id, o.run_id, o.subject_type, o.subject_id,
                          o.command_id, o.ref_id, o.payload, o.attempt, o.claim_generation, o.ordinal
                """,
                {"owner": self._cfg.owner, "lease": self._cfg.lease_seconds, "batch": self._cfg.batch_size},
            )
            rows = sorted(cur.fetchall(), key=lambda r: r[12])
        return [OutboxRow(*r[:12]) for r in rows]

    def _send_args(self, row: OutboxRow) -> dict[str, Any]:
        arg: dict[str, Any] = {"tenant_id": str(row.tenant_id)}
        for key, value in (
            ("run_id", row.run_id),
            ("subject_type", row.subject_type),
            ("subject_id", row.subject_id),
            ("ref_id", row.ref_id),
            ("command_id", row.command_id),
        ):
            if value is not None:
                arg[key] = str(value)
        return arg

    async def _send(self, row: OutboxRow) -> SendOutcome:
        if (
            row.run_id is not None
            and row.kind == "START_RUN"
            and row.workflow_id != run_workflow_id(row.tenant_id, row.run_id)
        ):
            raise ValueError("WORKFLOW_ID_MISMATCH")  # OBX-04: the ID equation must hold
        if row.kind in START_KINDS:
            return await self._gateway.start(
                row.workflow_id, START_KINDS[row.kind], self._send_args(row), self._cfg.task_queue
            )
        if row.kind in SIGNAL_KINDS:
            wake = {
                "tenant_id": str(row.tenant_id),
                "run_id": str(row.run_id) if row.run_id else None,
                "watermark": row.payload.get("watermark"),
            }
            if row.kind != "SIGNAL_COMMAND":
                wake["ref_id"] = str(row.ref_id) if row.ref_id else None
            return await self._gateway.signal(row.workflow_id, SIGNAL_KINDS[row.kind], wake)
        raise ValueError("UNKNOWN_KIND")

    def acknowledge(self, conn: "psycopg.Connection[TupleRow]", row: OutboxRow, outcome: SendOutcome) -> bool:
        """OBX-06. Returns False when the claim was lost (stale relay): nothing is changed."""
        note = {
            SendOutcome.SENT: None,
            SendOutcome.CLOSED: "WORKFLOW_CLOSED",
            SendOutcome.ABSENT: "WORKFLOW_ABSENT",
        }[outcome]
        with tenant_transaction(conn, row.tenant_id):
            cur = conn.execute(
                "UPDATE outbox SET state = 'DELIVERED', delivered_at = now(), lease_owner = NULL, "
                "lease_expires_at = NULL, delivery_note = %s, last_error_code = NULL "
                "WHERE tenant_id = %s AND id = %s AND claim_generation = %s AND state = 'CLAIMED'",
                (note, row.tenant_id, row.id, row.claim_generation),
            )
            if cur.rowcount != 1:
                return False
            if row.command_id is not None and row.run_id is not None:
                conn.execute(
                    "UPDATE commands SET state = 'DELIVERED', delivered_at = now() "
                    "WHERE tenant_id = %s AND run_id = %s AND command_id = %s AND state = 'PERSISTED'",
                    (row.tenant_id, row.run_id, row.command_id),
                )
            if row.kind == "SIGNAL_RECONCILIATION" and row.ref_id is not None:
                conn.execute(
                    "UPDATE reconciliations SET state = 'DELIVERED' "
                    "WHERE tenant_id = %s AND id = %s AND state = 'PERSISTED'",
                    (row.tenant_id, row.ref_id),
                )
        return True

    def record_failure(self, conn: "psycopg.Connection[TupleRow]", row: OutboxRow, code: str) -> bool:
        """OBX-08: back to PENDING with backoff. The row is never dropped and never blocks another row."""
        delay = self.backoff_seconds(row.attempt)
        with conn.transaction():
            cur = conn.execute(
                "UPDATE outbox SET state = 'PENDING', lease_owner = NULL, lease_expires_at = NULL, "
                "next_attempt_at = now() + make_interval(secs => %s), last_error_code = %s "
                "WHERE tenant_id = %s AND id = %s AND claim_generation = %s AND state = 'CLAIMED'",
                (delay, code, row.tenant_id, row.id, row.claim_generation),
            )
        return cur.rowcount == 1

    async def run_once(self, conn: "psycopg.Connection[TupleRow]") -> RelayStats:
        stats = RelayStats()
        rows = self.claim(conn)
        stats.claimed = len(rows)
        for row in rows:
            try:
                outcome = await self._send(row)
            except Exception as exc:  # a failing row is retried later and never blocks the others
                code = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                self.record_failure(conn, row, code[:64])
                stats.failed += 1
                if row.attempt >= self._cfg.alert_attempts:
                    stats.alerts += 1  # OBX-08: stays PENDING for operator action
                    log.error(
                        "outbox row exceeded the attempt alert threshold",
                        extra={
                            "outbox_id": str(row.id),
                            "tenant_id": str(row.tenant_id),
                            "attempt": row.attempt,
                        },
                    )
                continue
            if self.acknowledge(conn, row, outcome):
                stats.delivered += 1
        return stats

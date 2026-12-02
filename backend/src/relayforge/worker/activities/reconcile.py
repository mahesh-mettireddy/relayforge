"""Reconciliation activities (REC-06, OBX-11). Run as rf_worker.

Work is discovered through reconcile_queue (cross-tenant IDs and due times only, DATA-RLS-04). Each item is
processed in its own transaction after the tenant is set from the queue row (A2-01). Every job is idempotent
and writes an audit event only when it changes state. Supported subject types: RUN_START (REC-06 a),
COMMAND_UNAPPLIED (REC-06 d, e) and RUN_LIVENESS (REC-06 b). Other queue types are left for later jobs.
"""

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from temporalio import activity
from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.worker.workflows.reconciliation import (
    RECOVER_ACTIVITY,
    SWEEP_ACTIVITY,
    RecoveryInput,
    SweepBatchResult,
)

TERMINAL = ("COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED")
SUPPORTED = ("RUN_START", "COMMAND_UNAPPLIED", "RUN_LIVENESS")
Conn = "psycopg.Connection[TupleRow]"


@dataclass(frozen=True)
class ReconcileConfig:
    task_queue: str
    recheck_seconds: float = 60.0  # an item that is not resolved is looked at again after this delay
    resignal_age_seconds: float = (
        60.0  # OBX-I-08: DELIVERED but unapplied for longer than this is re-signalled
    )


@dataclass(frozen=True)
class QueueItem:
    tenant_id: uuid.UUID
    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    attempts: int


def recovery_workflow_id(tenant_id: uuid.UUID, run_id: uuid.UUID, n: int) -> str:
    """REC-06 b, SPK-02: distinct from the run workflow ID, never reuses a closed run workflow."""
    return f"recon:{tenant_id}:{run_id}:{n}"


def _audit(
    conn: Any,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID | None,
    event_type: str,
    reason: str,
    data: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO audit_events (tenant_id, id, run_id, event_type, actor_kind, decision, "
        "reason_code, data) "
        "VALUES (%s, %s, %s, %s, 'SYSTEM', 'N_A', %s, %s)",
        (tenant_id, uuid.uuid4(), run_id, event_type, reason, Jsonb(data)),
    )


def _postpone(conn: Any, item: QueueItem, seconds: float) -> None:
    conn.execute(
        "UPDATE reconcile_queue SET due_at = now() + make_interval(secs => %s), attempts = attempts + 1 "
        "WHERE tenant_id = %s AND id = %s",
        (seconds, item.tenant_id, item.id),
    )


def _done(conn: Any, item: QueueItem) -> None:
    conn.execute(
        "UPDATE reconcile_queue SET done_at = now(), attempts = attempts + 1 "
        "WHERE tenant_id = %s AND id = %s",
        (item.tenant_id, item.id),
    )


def _lock(conn: Any, item: QueueItem) -> bool:
    row = conn.execute(
        "SELECT 1 FROM reconcile_queue WHERE tenant_id = %s AND id = %s AND done_at IS NULL "
        "FOR UPDATE SKIP LOCKED",
        (item.tenant_id, item.id),
    ).fetchone()
    return row is not None


def discover(conn: Any, limit: int) -> list[QueueItem]:
    with conn.transaction():
        rows = conn.execute(
            "SELECT tenant_id, id, subject_type, subject_id, attempts FROM reconcile_queue "
            "WHERE done_at IS NULL AND due_at <= now() AND subject_type = ANY(%s) "
            "ORDER BY due_at, id LIMIT %s",
            (list(SUPPORTED), limit),
        ).fetchall()
    return [QueueItem(*r) for r in rows]


def _insert_outbox(
    conn: Any,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    workflow_id: str,
    kind: str,
    command_id: uuid.UUID | None,
    payload: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, command_id, state, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', %s)",
        (tenant_id, uuid.uuid4(), run_id, kind, workflow_id, command_id, Jsonb(payload)),
    )


def handle_run_start(conn: Any, item: QueueItem, cfg: ReconcileConfig) -> str:
    """REC-06 a: a QUEUED run with no DELIVERED START_RUN gets an outbox row if it has none."""
    with tenant_transaction(conn, item.tenant_id):
        if not _lock(conn, item):
            return "skipped"
        run = conn.execute(
            "SELECT status, workflow_id FROM runs WHERE tenant_id = %s AND id = %s",
            (item.tenant_id, item.subject_id),
        ).fetchone()
        if run is None or run[0] != "QUEUED":
            _done(conn, item)
            return "resolved"
        rows = conn.execute(
            "SELECT state FROM outbox WHERE tenant_id = %s AND run_id = %s AND kind = 'START_RUN'",
            (item.tenant_id, item.subject_id),
        ).fetchall()
        if any(r[0] == "DELIVERED" for r in rows):
            _done(conn, item)
            return "resolved"
        action = "pending"
        if not rows:
            _insert_outbox(conn, item.tenant_id, item.subject_id, run[1], "START_RUN", None, {})
            _audit(
                conn,
                item.tenant_id,
                item.subject_id,
                "RECONCILER_OUTBOX_ENSURED",
                "START_RUN_MISSING",
                {"kind": "START_RUN"},
            )
            action = "outbox_inserted"
        _postpone(conn, item, cfg.recheck_seconds)
        return action


def handle_command(conn: Any, item: QueueItem, cfg: ReconcileConfig) -> str:
    """REC-06 d and e: reject on a terminal run, otherwise ensure a wake-up signal is on its way."""
    with tenant_transaction(conn, item.tenant_id):
        if not _lock(conn, item):
            return "skipped"
        cmd = conn.execute(
            "SELECT c.state, c.run_id, c.command_id, c.command_seq, r.status, r.workflow_id, "
            "       c.delivered_at < now() - make_interval(secs => %s) "
            "FROM commands c JOIN runs r ON r.tenant_id = c.tenant_id AND r.id = c.run_id "
            "WHERE c.tenant_id = %s AND c.id = %s FOR UPDATE OF c",
            (cfg.resignal_age_seconds, item.tenant_id, item.subject_id),
        ).fetchone()
        if cmd is None or cmd[0] in ("APPLIED", "REJECTED"):
            _done(conn, item)
            return "resolved"
        state, run_id, command_id, seq, run_status, workflow_id, delivered_old = cmd
        if run_status in TERMINAL:  # OBX-I-07: no state changes, nothing resurrected
            conn.execute(
                "UPDATE commands SET state = 'REJECTED', reject_reason_code = 'RUN_TERMINAL', "
                "resolved_at = now() "
                "WHERE tenant_id = %s AND id = %s",
                (item.tenant_id, item.subject_id),
            )
            _audit(
                conn,
                item.tenant_id,
                run_id,
                "COMMAND_REJECTED",
                "RUN_TERMINAL",
                {"command_id": str(command_id)},
            )
            _done(conn, item)
            return "rejected"
        open_signal = conn.execute(
            "SELECT 1 FROM outbox WHERE tenant_id = %s AND command_id = %s AND kind = 'SIGNAL_COMMAND' "
            "AND state <> 'DELIVERED' LIMIT 1",
            (item.tenant_id, command_id),
        ).fetchone()
        any_signal = conn.execute(
            "SELECT 1 FROM outbox WHERE tenant_id = %s AND command_id = %s "
            "AND kind = 'SIGNAL_COMMAND' LIMIT 1",
            (item.tenant_id, command_id),
        ).fetchone()
        action = "pending"
        needs_signal = (state == "PERSISTED" and any_signal is None) or (
            state == "DELIVERED" and bool(delivered_old) and open_signal is None
        )
        if needs_signal:
            _insert_outbox(
                conn, item.tenant_id, run_id, workflow_id, "SIGNAL_COMMAND", command_id, {"watermark": seq}
            )
            _audit(
                conn,
                item.tenant_id,
                run_id,
                "COMMAND_RESIGNALLED",
                "UNAPPLIED",
                {"command_id": str(command_id)},
            )
            action = "resignalled"
        _postpone(conn, item, cfg.recheck_seconds)
        return action


def inspect_liveness(conn: Any, item: QueueItem) -> tuple[str, str] | None:
    """Phase 1 of REC-06 b. Returns (status, workflow_id) of a run whose start was delivered, else None."""
    with tenant_transaction(conn, item.tenant_id):
        run = conn.execute(
            "SELECT status, workflow_id FROM runs WHERE tenant_id = %s AND id = %s",
            (item.tenant_id, item.subject_id),
        ).fetchone()
        started = conn.execute(
            "SELECT 1 FROM outbox WHERE tenant_id = %s AND run_id = %s AND kind = 'START_RUN' "
            "AND state = 'DELIVERED'",
            (item.tenant_id, item.subject_id),
        ).fetchone()
    if run is None or started is None:
        return None
    return str(run[0]), str(run[1])


def finish_liveness(conn: Any, item: QueueItem, cfg: ReconcileConfig, resolved: bool) -> str:
    with tenant_transaction(conn, item.tenant_id):
        if not _lock(conn, item):
            return "skipped"
        if resolved:
            _done(conn, item)
            return "recovery_started"
        _postpone(conn, item, cfg.recheck_seconds)
        return "alive"


def recover_run_state(conn: Any, tenant_id: uuid.UUID, run_id: uuid.UUID) -> str:
    """REC-06 b: FAILED when no effect is unresolved, NEEDS_RECONCILIATION otherwise. Idempotent."""
    with tenant_transaction(conn, tenant_id):
        run = conn.execute(
            "SELECT status, unresolved_effect_count FROM runs WHERE tenant_id = %s AND id = %s FOR UPDATE",
            (tenant_id, run_id),
        ).fetchone()
        if run is None:
            return "RUN_NOT_FOUND"
        status, unresolved = run
        if status in TERMINAL or status == "NEEDS_RECONCILIATION":
            return str(status)
        in_doubt = conn.execute(
            "SELECT 1 FROM action_proposals WHERE tenant_id = %s AND run_id = %s "
            "AND status IN ('DISPATCHING', 'OUTCOME_UNKNOWN') LIMIT 1",
            (tenant_id, run_id),
        ).fetchone()
        if unresolved > 0 or in_doubt is not None:
            new_status = "NEEDS_RECONCILIATION"
            conn.execute(
                "UPDATE runs SET status = %s, status_reason = 'WORKFLOW_LOST', "
                "control_revision = control_revision + 1, "
                "updated_at = now() WHERE tenant_id = %s AND id = %s",
                (new_status, tenant_id, run_id),
            )
        else:
            new_status = "FAILED"
            conn.execute(
                "UPDATE runs SET status = %s, status_reason = 'WORKFLOW_LOST', terminal_at = now(), "
                "control_revision = control_revision + 1, updated_at = now() "
                "WHERE tenant_id = %s AND id = %s",
                (new_status, tenant_id, run_id),
            )
        _audit(conn, tenant_id, run_id, "RUN_RECOVERED", "WORKFLOW_LOST", {"from": status, "to": new_status})
        return new_status


class ReconcileActivities:
    def __init__(self, dsn: str, client: Client, config: ReconcileConfig) -> None:
        self._dsn = dsn
        self._client = client
        self._cfg = config

    def _connect(self) -> Any:
        return psycopg.connect(self._dsn)

    @activity.defn(name=SWEEP_ACTIVITY)
    async def sweep(self, batch_size: int) -> SweepBatchResult:
        conn = self._connect()
        try:
            items = await asyncio.to_thread(discover, conn, batch_size)
            processed = 0
            for item in items:
                activity.heartbeat()
                if await self._process(conn, item) != "skipped":
                    processed += 1
            return SweepBatchResult(processed=processed, remaining=len(items) >= batch_size)
        finally:
            conn.close()

    async def _process(self, conn: Any, item: QueueItem) -> str:
        if item.subject_type == "RUN_START":
            return await asyncio.to_thread(handle_run_start, conn, item, self._cfg)
        if item.subject_type == "COMMAND_UNAPPLIED":
            return await asyncio.to_thread(handle_command, conn, item, self._cfg)
        return await self._liveness(conn, item)

    async def _workflow_open(self, workflow_id: str) -> bool:
        try:
            desc = await self._client.get_workflow_handle(workflow_id).describe()
        except RPCError as exc:
            if exc.status == RPCStatusCode.NOT_FOUND:
                return False
            raise
        return desc.status is not None and desc.status.name == "RUNNING"

    async def _liveness(self, conn: Any, item: QueueItem) -> str:
        seen = await asyncio.to_thread(inspect_liveness, conn, item)
        if seen is None or seen[0] in TERMINAL:
            return await asyncio.to_thread(finish_liveness, conn, item, self._cfg, seen is not None)
        if await self._workflow_open(seen[1]):
            return await asyncio.to_thread(finish_liveness, conn, item, self._cfg, False)
        try:
            await self._client.start_workflow(
                "RunRecoveryWorkflow",
                RecoveryInput(tenant_id=str(item.tenant_id), run_id=str(item.subject_id)),
                id=recovery_workflow_id(item.tenant_id, item.subject_id, item.attempts + 1),
                task_queue=self._cfg.task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
            )
        except WorkflowAlreadyStartedError:
            pass  # the same recovery ID already ran: the recovery is idempotent
        return await asyncio.to_thread(finish_liveness, conn, item, self._cfg, True)

    @activity.defn(name=RECOVER_ACTIVITY)
    async def recover_run(self, inp: RecoveryInput) -> str:
        conn = self._connect()
        try:
            return await asyncio.to_thread(
                recover_run_state, conn, uuid.UUID(inp.tenant_id), uuid.UUID(inp.run_id)
            )
        finally:
            conn.close()

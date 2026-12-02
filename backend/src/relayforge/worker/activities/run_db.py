"""Database helpers of the run activities. Run as rf_worker, inside `tenant_transaction` (A2-01).

Every status change goes through `transition`: the domain state machine decides, a transition key makes the
same event idempotent (STM-G-03), the run row is updated with compare-and-set on `control_revision`, and the
run event and audit rows are written in the same transaction. Locks follow DSP-04 (run row first).
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from psycopg.types.json import Jsonb

from relayforge.domain.errors import StateConflict
from relayforge.domain.ids import RunId, TenantContext, TenantId
from relayforge.domain.run import TERMINAL, Run, RunEvent, RunStatus
from relayforge.domain.values import RunMode
from relayforge.worker.workflows.run import RunSnapshot

Conn = Any
_SELECT_RUN = (
    "SELECT "
    "status, control_revision, pause_requested, cancel_requested_at IS NOT NULL, applied_command_seq, "
    "unresolved_effect_count, mode, current_plan_revision, status_reason, "
    "CASE WHEN deadline_at IS NULL THEN NULL ELSE EXTRACT(EPOCH FROM (deadline_at - now())) END, "
    "EXTRACT(EPOCH FROM (now() - created_at)) * 1000 "
    "FROM runs WHERE tenant_id = %s AND id = %s"
)


@dataclass(frozen=True)
class RunRow:
    tenant_id: uuid.UUID
    id: uuid.UUID
    status: RunStatus
    control_revision: int
    pause_requested: bool
    cancel_requested: bool
    applied_command_seq: int
    unresolved_effect_count: int
    mode: RunMode
    current_plan_revision: int | None
    reason: str | None
    seconds_to_deadline: float | None
    age_ms: Decimal

    def domain(self) -> Run:
        return Run(
            RunId(self.id),
            TenantId(self.tenant_id),
            self.mode,
            self.status,
            self.control_revision,
            self.pause_requested,
            self.cancel_requested,
            self.unresolved_effect_count,
        )

    def snapshot(self) -> RunSnapshot:
        return RunSnapshot(
            status=self.status.value,
            control_revision=self.control_revision,
            terminal=self.status in TERMINAL,
            pause_requested=self.pause_requested,
            cancel_requested=self.cancel_requested,
            seconds_to_deadline=self.seconds_to_deadline,
            reason=self.reason,
        )


def context(tenant_id: uuid.UUID, request_id: str) -> TenantContext:
    return TenantContext(TenantId(tenant_id), None, request_id)


def load_run(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID, *, lock: bool = False) -> RunRow:
    row = conn.execute(_SELECT_RUN + (" FOR UPDATE" if lock else ""), (tenant_id, run_id)).fetchone()
    if row is None:
        raise LookupError("run not found")  # RLS hides other tenants, so this is also the cross-tenant answer
    return RunRow(
        tenant_id, run_id, RunStatus(row[0]), int(row[1]), bool(row[2]), bool(row[3]), int(row[4]),
        int(row[5]), RunMode(row[6]), row[7], row[8], None if row[9] is None else float(row[9]),
        Decimal(row[10]),
    )  # fmt: skip


def in_flight(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> tuple[int, int]:
    """(actions dispatching or claimed, actions with an unknown outcome). Zero for read-only runs."""
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE p.status = 'DISPATCHING' "
        "                         OR (p.status = 'INTENT_RECORDED' AND i.dispatch_state = 'CLAIMED')), "
        "       count(*) FILTER (WHERE p.status = 'OUTCOME_UNKNOWN') "
        "FROM action_proposals p LEFT JOIN action_intents i "
        "  ON i.tenant_id = p.tenant_id AND i.action_id = p.id "
        "WHERE p.tenant_id = %s AND p.run_id = %s",
        (tenant_id, run_id),
    ).fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)


def append_event(
    conn: Conn,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    control_revision: int,
    event_type: str,
    data: dict[str, Any],
    step_id: uuid.UUID | None = None,
) -> int:
    seq = conn.execute(
        "UPDATE runs SET last_event_sequence = last_event_sequence + 1 "
        "WHERE tenant_id = %s AND id = %s RETURNING last_event_sequence",
        (tenant_id, run_id),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO run_events (tenant_id, run_id, sequence, event_id, type, control_revision, "
        "step_id, data) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (tenant_id, run_id, seq, uuid.uuid4(), event_type, control_revision, step_id, Jsonb(data)),
    )
    return int(seq)


def audit(
    conn: Conn,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    event_type: str,
    reason: str | None,
    data: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO audit_events (tenant_id, id, run_id, event_type, actor_kind, decision, "
        "reason_code, data) "
        "VALUES (%s, %s, %s, %s, 'SYSTEM', 'N_A', %s, %s)",
        (tenant_id, uuid.uuid4(), run_id, event_type, reason, Jsonb(data)),
    )


def key_exists(conn: Conn, tenant_id: uuid.UUID, aggregate: str, aggregate_id: uuid.UUID, key: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM transition_keys WHERE tenant_id = %s AND aggregate_type = %s AND aggregate_id = %s "
        "AND event_key = %s",
        (tenant_id, aggregate, aggregate_id, key[:200]),
    ).fetchone()
    return row is not None


def record_key(conn: Conn, tenant_id: uuid.UUID, aggregate: str, aggregate_id: uuid.UUID, key: str) -> bool:
    """True when the key is new. False means this event was already applied (STM-G-03)."""
    cur = conn.execute(
        "INSERT INTO transition_keys (tenant_id, aggregate_type, aggregate_id, event_key) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (tenant_id, aggregate, aggregate_id, key[:200]),
    )
    return bool(cur.rowcount == 1)


def transition(
    conn: Conn,
    row: RunRow,
    event: RunEvent,
    *,
    key: str,
    to: RunStatus | None = None,
    reason: str | None = None,
    detail: dict[str, Any] | None = None,
    applied_command_seq: int | None = None,
) -> RunRow:
    """Apply one run event. The caller holds the run row lock. Raises the domain error and changes nothing
    when the event is not valid. A repeated key returns the current row (duplicate delivery, retry)."""
    if key_exists(conn, row.tenant_id, "RUN", row.id, key):
        return load_run(conn, row.tenant_id, row.id)
    new = row.domain().apply(
        context(row.tenant_id, key), event, expected_control_revision=row.control_revision, to=to
    )
    record_key(conn, row.tenant_id, "RUN", row.id, key)
    terminal = new.status in TERMINAL
    seq = row.applied_command_seq if applied_command_seq is None else applied_command_seq
    cur = conn.execute(
        "UPDATE runs SET status = %s, control_revision = %s, pause_requested = %s, "
        "cancel_requested_at = CASE WHEN %s THEN COALESCE(cancel_requested_at, now()) ELSE NULL END, "
        "status_reason = %s, terminal_at = CASE WHEN %s THEN now() ELSE terminal_at END, "
        "applied_command_seq = %s, replan_count = replan_count + %s, updated_at = now() "
        "WHERE tenant_id = %s AND id = %s AND control_revision = %s",
        (
            new.status.value, new.control_revision, new.pause_requested,
            new.cancel_requested, reason if reason else row.reason, terminal, seq,
            1 if event is RunEvent.PROPOSAL_REPLAN else 0, row.tenant_id, row.id, row.control_revision,
        ),
    )  # fmt: skip
    if cur.rowcount != 1:
        raise StateConflict("run control revision changed")
    append_event(
        conn, row.tenant_id, row.id, new.control_revision, "run.status_changed",
        {"from": row.status.value, "to": new.status.value, "event": event.value, "reason_code": reason,
         **(detail or {})},
    )  # fmt: skip
    if terminal:
        settle_open_reservations(conn, row.tenant_id, row.id)
        audit(
            conn, row.tenant_id, row.id, f"run.{new.status.value.lower()}", reason, {"from": row.status.value}
        )
    return load_run(conn, row.tenant_id, row.id)


def fail(conn: Conn, row: RunRow, reason: str, key: str) -> RunRow:
    """STM-R-32 (STM-R-09b from VALIDATING): the run ends FAILED with a typed reason."""
    if row.status in TERMINAL:
        return row
    event = (
        RunEvent.BUDGET_EXHAUSTED
        if row.status is RunStatus.VALIDATING and reason == "BUDGET_EXHAUSTED"
        else RunEvent.UNRECOVERABLE_ERROR
    )
    return transition(conn, row, event, key=key, reason=reason)


# ---------------------------------------------------------------- budgets (DSP-13)
# Every reservation and every unreserved charge carries a stable logical key (for example `step:<step id>`),
# kept in `budget_reservations` with the primary key (tenant, run, key, kind). A retried or duplicated
# activity presents the same key and changes the budget once. The run_budgets row is locked first, so two
# workers presenting the same key are serialized and the second sees the first one's row.
_BUDGET_ROW = (
    "SELECT reserved, consumed, limit_value FROM run_budgets "
    "WHERE tenant_id = %s AND run_id = %s AND kind = %s FOR UPDATE"
)
_RESERVATION_ROW = (
    "SELECT amount, state FROM budget_reservations "
    "WHERE tenant_id = %s AND run_id = %s AND reservation_key = %s AND kind = %s"
)


def reserve_budget(
    conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID, kind: str, amount: int, key: str
) -> bool:
    """False when the reservation is refused. A budget row that does not exist refuses (fail closed).

    The same key again returns True and changes nothing, also after the reservation was settled. A key that
    comes back with another amount is a caller defect and raises."""
    budget = conn.execute(_BUDGET_ROW, (tenant_id, run_id, kind)).fetchone()
    if budget is None:
        return False
    held = conn.execute(_RESERVATION_ROW, (tenant_id, run_id, key, kind)).fetchone()
    if held is not None:
        if Decimal(held[0]) != Decimal(amount):
            raise StateConflict("reservation key reused with another amount")
        return True
    reserved, consumed, limit_value = (Decimal(v) for v in budget)
    if reserved + consumed + amount > limit_value:
        return False
    conn.execute(
        "INSERT INTO budget_reservations (tenant_id, run_id, reservation_key, kind, amount, state) "
        "VALUES (%s, %s, %s, %s, %s, 'RESERVED')",
        (tenant_id, run_id, key, kind, amount),
    )
    conn.execute(
        "UPDATE run_budgets SET reserved = reserved + %s, updated_at = now(), revision = revision + 1 "
        "WHERE tenant_id = %s AND run_id = %s AND kind = %s",
        (amount, tenant_id, run_id, kind),
    )
    return True


def settle_budget(
    conn: Conn,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    kind: str,
    key: str,
    actual: int,
    *,
    unknown: bool = False,
) -> None:
    """Replace the reservation `key` by usage, once. A second call with the same key changes nothing.

    Without a reservation under the key (usage that was never reserved, such as output bytes) the usage is
    charged under that key, also once. With `unknown=True` the usage is not known: the charge is the larger of
    `actual` and the reserved amount, never zero (DSP-13), and it is recorded in `unknown_usage_charged`."""
    if conn.execute(_BUDGET_ROW, (tenant_id, run_id, kind)).fetchone() is None:
        return
    held = conn.execute(_RESERVATION_ROW, (tenant_id, run_id, key, kind)).fetchone()
    if held is not None and held[1] == "SETTLED":
        return
    reserved = Decimal(held[0]) if held is not None else Decimal(0)
    charged = max(Decimal(actual), reserved) if unknown else Decimal(actual)
    if held is None:
        conn.execute(
            "INSERT INTO budget_reservations (tenant_id, run_id, reservation_key, kind, amount, state, "
            "charged, unknown_usage, settled_at) VALUES (%s, %s, %s, %s, 0, 'SETTLED', %s, %s, now())",
            (tenant_id, run_id, key, kind, charged, unknown),
        )
    else:
        conn.execute(
            "UPDATE budget_reservations SET state = 'SETTLED', charged = %s, unknown_usage = %s, "
            "settled_at = now(), updated_at = now() "
            "WHERE tenant_id = %s AND run_id = %s AND reservation_key = %s AND kind = %s",
            (charged, unknown, tenant_id, run_id, key, kind),
        )
    conn.execute(
        "UPDATE run_budgets SET reserved = GREATEST(reserved - %s, 0), consumed = consumed + %s, "
        "unknown_usage_charged = unknown_usage_charged + %s, updated_at = now(), revision = revision + 1 "
        "WHERE tenant_id = %s AND run_id = %s AND kind = %s",
        (reserved, charged, charged if unknown else 0, tenant_id, run_id, kind),
    )


def settle_open_reservations(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> int:
    """Crash recovery. A worker that died between reserve and settle leaves a RESERVED row. When the run ends,
    each such row is charged in full as unknown usage, so reserved returns to zero and the work that may have
    happened is never counted as free. Returns the number of reservations settled."""
    rows = conn.execute(
        "SELECT reservation_key, kind, amount FROM budget_reservations "
        "WHERE tenant_id = %s AND run_id = %s AND state = 'RESERVED' ORDER BY kind, reservation_key",
        (tenant_id, run_id),
    ).fetchall()
    for key, kind, amount in rows:
        settle_budget(conn, tenant_id, run_id, kind, key, int(amount), unknown=True)
    return len(rows)


def exhausted_kind(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> str | None:
    """STM-R-09: consumed has reached the limit for a kind that has been used (DSP-13)."""
    row = conn.execute(
        "SELECT kind FROM run_budgets WHERE tenant_id = %s AND run_id = %s AND consumed > 0 "
        "AND consumed >= limit_value ORDER BY kind LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    return None if row is None else str(row[0])

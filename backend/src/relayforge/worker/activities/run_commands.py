"""`apply_pending_commands` (OBX-I-05, OBX-I-06, STM-D-03, STM-D-04). Runs as rf_worker in one transaction.

The run row is locked first (DSP-04). Unresolved commands are read from `commands` in `command_seq`
order, so the
workflow holds no queue. A command never applies while an action is between the DSP-03 claim and the DSP-08
result (PAUSE, RESUME, CANCEL, REPLAN, REVISE_GOAL return DEFER and are retried at the next boundary).
`commands.state` can only move forward (rf_request_state_guard), so a repeated delivery cannot re-apply one.
"""

import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from relayforge.domain.command import CommandType, rejection_reason
from relayforge.domain.errors import StateConflict
from relayforge.domain.run import RunEvent, RunStatus
from relayforge.domain.values import BudgetKind, BudgetState
from relayforge.worker.activities import run_actions, run_db
from relayforge.worker.activities.run_db import Conn, RunRow
from relayforge.worker.workflows.run import ApplyResult

log = logging.getLogger("relayforge.run")

# Commands that must wait for an in-flight action result (OBX-I-05 b, A2-03).
_DEFER_WHILE_IN_FLIGHT = frozenset(
    {CommandType.PAUSE, CommandType.RESUME, CommandType.CANCEL, CommandType.REPLAN, CommandType.REVISE_GOAL}
)
# Handled by later tasks. A command we cannot honour is REJECTED with a typed reason, never silently dropped.
_UNSUPPORTED = frozenset({CommandType.CLARIFY, CommandType.REVISE_GOAL})


class _Reject(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _resolve(
    conn: Conn, row: RunRow, command_id: uuid.UUID, state: str, reason_code: str | None, seq: int
) -> None:
    conn.execute(
        "UPDATE commands SET state = %s, reject_reason_code = %s, resolved_at = now() "
        "WHERE tenant_id = %s AND run_id = %s AND command_id = %s",
        (state, reason_code, row.tenant_id, row.id, command_id),
    )
    conn.execute(
        "UPDATE runs SET applied_command_seq = %s, updated_at = now() WHERE tenant_id = %s AND id = %s "
        "AND applied_command_seq < %s",
        (seq, row.tenant_id, row.id, seq),
    )


def _apply_one(
    conn: Conn, row: RunRow, ctype: CommandType, command_id: uuid.UUID, seq: int, payload: dict[str, Any]
) -> RunRow:
    """Perform the effect of one command. Raises _Reject, which leaves nothing changed for this command."""
    key = f"command:{command_id}"
    status = row.status
    try:
        if ctype is CommandType.PAUSE:
            if status in (RunStatus.PAUSING, RunStatus.PAUSED):
                return row  # idempotent no-op, applied with no change
            return run_db.transition(
                conn,
                row,
                RunEvent.COMMAND_PAUSE_APPLIED,
                key=key,
                reason="PAUSE_COMMAND",
                applied_command_seq=seq,
            )
        if ctype is CommandType.RESUME:
            # an action that was authorized but not sent goes back through validation (STM-R-33),
            # anything else to planning
            target = (
                RunStatus.VALIDATING
                if run_actions.has_open_action(conn, row.tenant_id, row.id)
                else RunStatus.PLANNING
            )
            return run_db.transition(
                conn, row, RunEvent.RESUME_APPLIED, key=key, to=target, reason="RESUME_COMMAND",
                applied_command_seq=seq,
            )  # fmt: skip
        if ctype is CommandType.CANCEL:
            return run_db.transition(
                conn,
                row,
                RunEvent.COMMAND_CANCEL_APPLIED,
                key=key,
                reason="CANCEL_COMMAND",
                applied_command_seq=seq,
            )
        if ctype is CommandType.REPLAN:
            if status is not RunStatus.PLANNING:
                raise _Reject("INVALID_FOR_STATUS")
            return run_db.transition(
                conn, row, RunEvent.PROPOSAL_REPLAN, key=key, reason="REPLAN_COMMAND", applied_command_seq=seq
            )
    except _Reject:
        raise
    except StateConflict as exc:
        raise _Reject("CANCEL_IN_PROGRESS" if row.cancel_requested else "INVALID_FOR_STATUS") from exc
    if ctype is CommandType.ADJUST_BUDGET:
        _adjust_budget(conn, row, payload)
        return row
    if ctype is CommandType.REVOKE_CAPABILITY:
        _revoke_capability(conn, row, payload)
        return row
    raise _Reject("UNSUPPORTED_COMMAND")


def _adjust_budget(conn: Conn, row: RunRow, payload: dict[str, Any]) -> None:
    try:
        kind = BudgetKind(str(payload.get("kind")))
        new_limit = Decimal(str(payload.get("limit")))
    except (ValueError, InvalidOperation) as exc:
        raise _Reject("INVALID_PAYLOAD") from exc
    cur = conn.execute(
        "SELECT limit_value, reserved, consumed, ceiling FROM run_budgets "
        "WHERE tenant_id = %s AND run_id = %s AND kind = %s FOR UPDATE",
        (row.tenant_id, row.id, kind.value),
    ).fetchone()
    if cur is None:
        raise _Reject("BUDGET_NOT_FOUND")
    if cur[3] is None:
        raise _Reject("BUDGET_CEILING_UNSET")
    try:
        adjusted = BudgetState(kind, cur[0], cur[1], cur[2]).with_limit(new_limit, cur[3])
    except ValueError as exc:
        raise _Reject("BUDGET_OUT_OF_RANGE") from exc
    conn.execute(
        "UPDATE run_budgets SET limit_value = %s, updated_at = now(), revision = revision + 1 "
        "WHERE tenant_id = %s AND run_id = %s AND kind = %s",
        (adjusted.limit, row.tenant_id, row.id, kind.value),
    )


def _revoke_capability(conn: Conn, row: RunRow, payload: dict[str, Any]) -> None:
    try:
        capability_id = uuid.UUID(str(payload.get("capability_id")))
    except ValueError as exc:
        raise _Reject("INVALID_PAYLOAD") from exc
    cur = conn.execute(
        "UPDATE run_capability_revocations SET applied_at = COALESCE(applied_at, now()) "
        "WHERE tenant_id = %s AND run_id = %s AND capability_id = %s",
        (row.tenant_id, row.id, capability_id),
    )
    if cur.rowcount != 1:
        raise _Reject("REVOCATION_NOT_FOUND")


def apply_pending(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID, boundary: str) -> ApplyResult:
    """The caller opened `tenant_transaction`. Applies every command that can apply at this boundary."""
    row = run_db.load_run(conn, tenant_id, run_id, lock=True)
    pending = conn.execute(
        "SELECT command_id, command_seq, command_type, expected_control_revision, payload FROM commands "
        "WHERE tenant_id = %s AND run_id = %s AND state IN ('PERSISTED','DELIVERED') ORDER BY command_seq",
        (tenant_id, run_id),
    ).fetchall()
    applied = rejected = deferred = 0
    flying = run_db.in_flight(conn, tenant_id, run_id)[0] > 0
    for command_id, seq, type_name, expected_rev, payload in pending:
        ctype = CommandType(type_name)
        if (
            seq <= row.applied_command_seq
        ):  # a command behind the applied sequence is never applied (OBX-I-05 d)
            log.error("ALERT SEQUENCE_REGRESSION run=%s command_seq=%s", run_id, seq)
            _resolve(conn, row, command_id, "REJECTED", "SEQUENCE_REGRESSION", row.applied_command_seq)
            run_db.append_event(
                conn, tenant_id, run_id, row.control_revision, "command.rejected",
                {"command_id": str(command_id), "reason_code": "SEQUENCE_REGRESSION", "boundary": boundary},
            )  # fmt: skip
            rejected += 1
            continue
        if seq != row.applied_command_seq + 1:
            break  # a gap: apply in order, with no gaps
        if flying and ctype in _DEFER_WHILE_IN_FLIGHT:
            deferred += 1
            break  # DEFER keeps the order of the commands behind it
        reason = (
            "UNSUPPORTED_COMMAND"
            if ctype in _UNSUPPORTED
            else rejection_reason(ctype, row.status, pause_requested=row.pause_requested)
        )
        if reason is None and expected_rev is not None and expected_rev != row.control_revision:
            reason = "STALE_REVISION"  # T14 (7)
        if reason is None:
            try:
                row = _apply_one(conn, row, ctype, command_id, seq, payload or {})
            except _Reject as rej:
                reason = rej.code
        if reason is not None:
            _resolve(conn, row, command_id, "REJECTED", reason, seq)
            run_db.append_event(
                conn, tenant_id, run_id, row.control_revision, "command.rejected",
                {"command_id": str(command_id), "reason_code": reason, "boundary": boundary},
            )  # fmt: skip
            run_db.audit(conn, tenant_id, run_id, "command.rejected", reason, {"command_id": str(command_id)})
            rejected += 1
        else:
            _resolve(conn, row, command_id, "APPLIED", None, seq)
            run_db.append_event(
                conn, tenant_id, run_id, row.control_revision, "command.applied",
                {"command_id": str(command_id), "command_type": type_name, "boundary": boundary},
            )  # fmt: skip
            run_db.audit(conn, tenant_id, run_id, "command.applied", None, {"command_id": str(command_id)})
            applied += 1
        row = run_db.load_run(conn, tenant_id, run_id)
    return ApplyResult(row.snapshot(), applied, rejected, deferred)

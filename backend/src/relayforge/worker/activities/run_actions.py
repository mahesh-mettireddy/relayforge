"""Database side of the run workflow L2 (TASK-53): approval wait, write dispatch states, reconciliation paths.

These functions only read and write PostgreSQL inside the caller's tenant transaction. They never call a
target system and never send a write: that is `dispatch.action`, which exists only on a worker that registers
the write capability (ADR-22). The run row is locked first (DSP-04). Every transition has a key that includes
the control revision, so a retried activity cannot apply an event twice (STM-G-03), and every function starts
by checking the status it expects, so a result that arrives after a command moved the run changes nothing.

Rules these functions keep:
- An uncertain outcome (action OUTCOME_UNKNOWN, a claim without a receipt) moves the run to
  NEEDS_RECONCILIATION. It never goes back to EXECUTING (STM-R-18, STM-G-04).
- A manual attestation never completes a run (D-A23): it resolves to PLANNING, and `finish` refuses it.
- A run never ends over an unresolved effect (STM-G-04): such a failure is routed to NEEDS_RECONCILIATION.
"""

import re
import uuid
from typing import Any

from relayforge.domain.errors import StateConflict
from relayforge.domain.run import RunEvent, RunStatus
from relayforge.worker.activities import run_db
from relayforge.worker.activities.run_db import Conn, RunRow
from relayforge.worker.workflows.run import (
    ActionBrief,
    ActionPlan,
    DispatchRecord,
    WaitDecision,
)

UNRESOLVED = ("AUTHORIZED", "INTENT_RECORDED", "DISPATCHING", "OUTCOME_UNKNOWN")
_FAILED = frozenset({"VERIFIED_NO_EFFECT", "FAILED", "DENIED", "CANCELLED"})
_RECOVERY_ERRORS = frozenset({"RECOVERY_MODE_ACTIVE", "RECOVERY_MODE_UNAVAILABLE"})
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
RETRY_BACKOFF_BASE_MS = 2_000
RETRY_BACKOFF_CAP_MS = 60_000
RECOVERY_WAIT_MS = 30_000
NOT_FINAL_WAIT_MS = 5_000

_ACTION = (
    "SELECT p.id, p.canonical_hash, p.dependency_vector_hash, p.status, p.step_id, p.resolution_basis, "
    "(SELECT a.id FROM approvals a WHERE a.tenant_id = p.tenant_id AND a.run_id = p.run_id "
    " AND a.action_id = p.id AND a.status IN ('APPROVED','CONSUMED') ORDER BY a.created_at DESC LIMIT 1) "
    "FROM action_proposals p WHERE p.tenant_id = %s AND p.run_id = %s AND p.effect_class = 'WRITE' "
)


def _code(value: str | None, default: str) -> str:
    return value if value and _CODE.match(value) else default


def _brief(r: Any) -> ActionBrief:
    return ActionBrief(
        str(r[0]),
        bytes(r[1]).hex(),
        bytes(r[2]).hex(),
        None if r[6] is None else str(r[6]),
        str(r[3]),
    )


def _first_unresolved(conn: Conn, row: RunRow) -> Any | None:
    return conn.execute(
        _ACTION + "AND p.status = ANY(%s) ORDER BY p.created_at, p.id LIMIT 1",
        (row.tenant_id, row.id, list(UNRESOLVED)),
    ).fetchone()


def has_open_action(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> bool:
    """A write action that has not been sent: a resumed run goes back through validation, not to planning."""
    found = conn.execute(
        "SELECT 1 FROM action_proposals WHERE tenant_id = %s AND run_id = %s AND effect_class = 'WRITE' "
        "AND status IN ('AWAITING_APPROVAL','AUTHORIZED') LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    return found is not None


def manual_attestation_exists(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> bool:
    found = conn.execute(
        "SELECT 1 FROM action_proposals WHERE tenant_id = %s AND run_id = %s "
        "AND resolution_basis = 'MANUAL_ATTESTATION' LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    return found is not None


def _route_uncertain(conn: Conn, row: RunRow, event: RunEvent, key: str) -> RunRow:
    return run_db.transition(
        conn, row, event, key=f"{key}:{row.control_revision}", reason="OUTCOME_UNKNOWN"
    )


def _fail_or_reconcile(conn: Conn, row: RunRow, reason: str, key: str) -> RunRow:
    """STM-G-04: a run does not end over an effect that may have happened."""
    flying, unknown = run_db.in_flight(conn, row.tenant_id, row.id)
    if (unknown > 0 or flying > 0 or row.unresolved_effect_count > 0) and row.status in (
        RunStatus.EXECUTING,
        RunStatus.VERIFYING,
    ):
        event = (
            RunEvent.UNCERTAIN_EFFECT
            if row.status is RunStatus.EXECUTING
            else RunEvent.VERIFICATION_DISCREPANCY
        )
        return _route_uncertain(conn, row, event, f"{key}_unresolved")
    try:
        return run_db.fail(conn, row, reason, f"{key}:{row.control_revision}")
    except StateConflict:
        return row


# ---------------------------------------------------------------- approval
def check_approval(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> ActionPlan:
    """AWAITING_APPROVAL: read the decision that the approval API recorded and apply it to action and run."""
    row = run_db.load_run(conn, tenant_id, run_id, lock=True)
    if row.status is not RunStatus.AWAITING_APPROVAL:
        return ActionPlan(row.snapshot())
    found = conn.execute(
        "SELECT a.id, a.status, a.action_id, a.expires_at < now() FROM approvals a "
        "JOIN action_proposals p ON p.tenant_id = a.tenant_id AND p.id = a.action_id "
        "WHERE a.tenant_id = %s AND a.run_id = %s AND p.status = 'AWAITING_APPROVAL' "
        "ORDER BY a.created_at DESC LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    if found is None:  # no pending action: nothing can ever be approved
        return ActionPlan(
            run_db.fail(
                conn, row, "APPROVAL_NOT_FOUND", f"approval_missing:{row.control_revision}"
            ).snapshot()
        )
    approval, state, action, past_expiry = found
    key = f"approval:{approval}:{state}"
    if state == "APPROVED":
        _set_action(conn, tenant_id, action, "AUTHORIZED", None)
        row = run_db.transition(conn, row, RunEvent.APPROVAL_DECIDED_APPROVE, key=key)
    elif state == "REJECTED":
        _set_action(conn, tenant_id, action, "DENIED", "APPROVAL_REJECTED")
        row = run_db.transition(
            conn, row, RunEvent.APPROVAL_DECIDED_REJECT, key=key, reason="APPROVAL_REJECTED"
        )
    elif state == "REVOKED":
        _set_action(conn, tenant_id, action, "DENIED", "APPROVAL_REVOKED")
        row = run_db.transition(
            conn, row, RunEvent.APPROVAL_REVOKED, key=key, reason="APPROVAL_REVOKED"
        )
    elif state == "EXPIRED" or (state == "PENDING" and past_expiry):
        _set_action(conn, tenant_id, action, "DENIED", "APPROVAL_EXPIRED")
        row = run_db.transition(
            conn,
            row,
            RunEvent.APPROVAL_EXPIRED,
            key=f"approval:{approval}:EXPIRED",
            reason="APPROVAL_EXPIRED",
        )
    return ActionPlan(row.snapshot())


def _set_action(
    conn: Conn, tenant_id: uuid.UUID, action: uuid.UUID, status: str, reason: str | None
) -> None:
    conn.execute(
        "UPDATE action_proposals SET status = %s, status_reason = COALESCE(%s, status_reason), "
        "revision = revision + 1, updated_at = now() "
        "WHERE tenant_id = %s AND id = %s AND status = 'AWAITING_APPROVAL'",
        (status, reason, tenant_id, action),
    )


# ---------------------------------------------------------------- validation after a resume or a retry
def revalidate(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> ActionPlan:
    """VALIDATING with an existing action: the claim re-checks policy, approval and hashes (DSP-03), so this
    only chooses between waiting for the approval and executing."""
    row = run_db.load_run(conn, tenant_id, run_id, lock=True)
    if row.status is not RunStatus.VALIDATING:
        return ActionPlan(row.snapshot())
    waiting = conn.execute(
        "SELECT 1 FROM action_proposals WHERE tenant_id = %s AND run_id = %s "
        "AND status = 'AWAITING_APPROVAL' LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    event = (
        RunEvent.REVALIDATED_AWAITING_APPROVAL if waiting else RunEvent.REVALIDATED_EXISTING_ACTION
    )
    return ActionPlan(
        run_db.transition(conn, row, event, key=f"revalidated:{row.control_revision}").snapshot()
    )


# ---------------------------------------------------------------- execute and verify
def next_action(
    conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID, write_path: bool
) -> ActionPlan:
    """EXECUTING or VERIFYING: the next unresolved action, or the transition that follows when none is."""
    row = run_db.load_run(conn, tenant_id, run_id, lock=True)
    if row.status not in (RunStatus.EXECUTING, RunStatus.VERIFYING):
        return ActionPlan(row.snapshot())
    verifying = row.status is RunStatus.VERIFYING
    found = _first_unresolved(conn, row)
    if found is not None and found[3] == "OUTCOME_UNKNOWN":  # never sent again: reconcile first
        event = RunEvent.VERIFICATION_DISCREPANCY if verifying else RunEvent.UNCERTAIN_EFFECT
        return ActionPlan(_route_uncertain(conn, row, event, "unknown_found").snapshot())
    if found is not None:
        if not write_path:  # ADR-22: nothing here may send a write
            return ActionPlan(
                _fail_or_reconcile(
                    conn, row, "WRITE_NOT_REGISTERED", "write_unregistered"
                ).snapshot()
            )
        return ActionPlan(row.snapshot(), _brief(found), True)
    if verifying:
        _mark_steps(conn, row)
        moved = run_db.transition(
            conn,
            row,
            RunEvent.STEP_VERIFIED_MORE_WORK,
            key=f"verified_more_work:{row.control_revision}",
        )
        return ActionPlan(moved.snapshot())
    done = conn.execute(
        "SELECT 1 FROM action_proposals WHERE tenant_id = %s AND run_id = %s AND status = 'VERIFIED_SUCCESS' "
        "AND resolution_basis = 'VERIFIED' LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    if done is None:
        return ActionPlan(
            run_db.fail(
                conn, row, "NO_ACTION_TO_EXECUTE", f"no_action:{row.control_revision}"
            ).snapshot()
        )
    moved = run_db.transition(
        conn, row, RunEvent.ADAPTER_RESULT, key=f"adapter_result:{row.control_revision}"
    )
    return ActionPlan(moved.snapshot())


def _mark_steps(conn: Conn, row: RunRow) -> None:
    """Steps of verified actions are DONE, steps of actions that ended without the effect are FAILED."""
    conn.execute(
        "UPDATE steps s SET state = CASE WHEN p.status = 'VERIFIED_SUCCESS' THEN 'DONE' ELSE 'FAILED' END, "
        "revision = s.revision + 1, updated_at = now() FROM action_proposals p "
        "WHERE p.tenant_id = s.tenant_id AND p.step_id = s.id AND s.tenant_id = %s AND s.run_id = %s "
        "AND s.state NOT IN ('DONE','SKIPPED','FAILED') "
        "AND p.status IN ('VERIFIED_SUCCESS','VERIFIED_NO_EFFECT','FAILED','DENIED','CANCELLED')",
        (row.tenant_id, row.id),
    )


def record_dispatch(conn: Conn, rec: DispatchRecord) -> WaitDecision:
    """Apply the result of `dispatch.action`. The stored action state decides, the reported one is a hint."""
    tid, rid, aid = uuid.UUID(rec.tenant_id), uuid.UUID(rec.run_id), uuid.UUID(rec.action_id)
    row = run_db.load_run(conn, tid, rid, lock=True)
    if row.status not in (RunStatus.EXECUTING, RunStatus.VERIFYING):
        return WaitDecision(
            row.snapshot()
        )  # a command moved the run, or this result was already applied
    verifying = row.status is RunStatus.VERIFYING
    state = conn.execute(
        "SELECT status, status_reason FROM action_proposals WHERE tenant_id = %s AND id = %s",
        (tid, aid),
    ).fetchone()
    status = "MISSING" if state is None else str(state[0])
    if (
        rec.error_type in _RECOVERY_ERRORS
    ):  # reconcile-only mode: claim nothing, wait for the operator
        return WaitDecision(row.snapshot(), RECOVERY_WAIT_MS)
    if status == "VERIFIED_SUCCESS":
        if verifying:
            return WaitDecision(row.snapshot())  # next_action moves on
        moved = run_db.transition(
            conn, row, RunEvent.ADAPTER_RESULT, key=f"adapter_result:{row.control_revision}"
        )
        return WaitDecision(moved.snapshot())
    if status == "OUTCOME_UNKNOWN" or (
        status == "DISPATCHING" and rec.status == "NEEDS_RECONCILIATION"
    ):
        event = RunEvent.VERIFICATION_DISCREPANCY if verifying else RunEvent.UNCERTAIN_EFFECT
        return WaitDecision(_route_uncertain(conn, row, event, "uncertain").snapshot())
    if status == "DISPATCHING" and rec.status == "SUCCESS_REPORTED":
        if verifying:  # sent, receipt recorded, no verifier yet: ask again later, never send
            return WaitDecision(row.snapshot(), NOT_FINAL_WAIT_MS)
        moved = run_db.transition(
            conn, row, RunEvent.ADAPTER_RESULT, key=f"adapter_result:{row.control_revision}"
        )
        return WaitDecision(moved.snapshot())
    if status in _FAILED or status == "MISSING":
        reason = _code(
            rec.reason_code if rec.reason_code else str(state[1]) if state and state[1] else None,
            "ACTION_FAILED",
        )
        if status == "VERIFIED_NO_EFFECT":
            reason = "ACTION_NO_EFFECT"
        return WaitDecision(
            _fail_or_reconcile(conn, row, reason, f"action_{status.lower()}").snapshot()
        )
    if (
        status in ("AUTHORIZED", "INTENT_RECORDED")
        and rec.status in ("NOT_SENT", "ABORTED_PRE_SEND", "DEFINITIVE_FAILURE")
        and not verifying
    ):
        # nothing was sent, the claim was released: a bounded retry with backoff (STM-R-17)
        moved = run_db.transition(
            conn, row, RunEvent.TRANSIENT_FAILURE, key=f"transient:{row.control_revision}",
            reason=_code(rec.reason_code, "NOT_SENT"),
        )  # fmt: skip
        return WaitDecision(moved.snapshot())
    if rec.status == "RESOURCE_CONFLICT" or rec.status == "DENIED":
        return WaitDecision(
            _fail_or_reconcile(
                conn, row, _code(rec.reason_code, rec.status), f"refused_{rec.status.lower()}"
            ).snapshot()
        )
    if rec.status == "ERROR" and status in ("AUTHORIZED", "INTENT_RECORDED"):
        # a typed refusal before any claim: nothing was sent, nothing is held
        return WaitDecision(
            _fail_or_reconcile(
                conn, row, _code(rec.error_type, "DISPATCH_ERROR"), "dispatch_error"
            ).snapshot()
        )
    return WaitDecision(
        row.snapshot(), NOT_FINAL_WAIT_MS
    )  # in flight elsewhere, or not dispatchable yet


# ---------------------------------------------------------------- retry
def retry_begin(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> WaitDecision:
    """RETRY_WAIT: charge one retry under a stable key and return the backoff. Out of retries, fail."""
    row = run_db.load_run(conn, tenant_id, run_id, lock=True)
    if row.status is not RunStatus.RETRY_WAIT:
        return WaitDecision(row.snapshot())
    key = f"dispatch_retry:{row.control_revision}"
    previous = conn.execute(
        "SELECT count(*) FROM budget_reservations WHERE tenant_id = %s AND run_id = %s AND kind = 'RETRIES' "
        "AND reservation_key LIKE 'dispatch\\_retry:%%' AND reservation_key <> %s",
        (tenant_id, run_id, key),
    ).fetchone()[0]
    if not run_db.reserve_budget(conn, tenant_id, run_id, "RETRIES", 1, key):
        return WaitDecision(
            run_db.fail(conn, row, "BUDGET_EXHAUSTED", f"budget_exhausted:{key}").snapshot()
        )
    run_db.settle_budget(conn, tenant_id, run_id, "RETRIES", key, 1)
    backoff = min(RETRY_BACKOFF_CAP_MS, RETRY_BACKOFF_BASE_MS * 2 ** min(int(previous), 16))
    return WaitDecision(row.snapshot(), backoff)


def retry_fire(conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID) -> run_db.RunRow:
    row = run_db.load_run(conn, tenant_id, run_id, lock=True)
    if row.status is not RunStatus.RETRY_WAIT:
        return row
    return run_db.transition(
        conn, row, RunEvent.RETRY_TIMER_FIRED, key=f"retry_fired:{row.control_revision}"
    )


# ---------------------------------------------------------------- reconciliation
def reconcile_state(
    conn: Conn, tenant_id: uuid.UUID, run_id: uuid.UUID, write_path: bool
) -> ActionPlan:
    """NEEDS_RECONCILIATION: while an action is unresolved, hand it to `dispatch.reconcile`. When every
    action is resolved, apply what was resolved to the run (STM-R-23, STM-R-24)."""
    row = run_db.load_run(conn, tenant_id, run_id, lock=True)
    if row.status is not RunStatus.NEEDS_RECONCILIATION:
        return ActionPlan(row.snapshot())
    open_action = conn.execute(
        _ACTION
        + "AND p.status IN ('OUTCOME_UNKNOWN','DISPATCHING') ORDER BY p.created_at, p.id LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    if open_action is not None:
        return ActionPlan(row.snapshot(), _brief(open_action), write_path)
    flying, unknown = run_db.in_flight(conn, tenant_id, run_id)
    if flying or unknown or row.unresolved_effect_count:
        return ActionPlan(
            row.snapshot()
        )  # an effect without an action row to look up: wait for an operator
    last = conn.execute(
        "SELECT status, resolution_basis FROM action_proposals WHERE tenant_id = %s AND run_id = %s "
        "AND status IN ('VERIFIED_SUCCESS','VERIFIED_NO_EFFECT','FAILED','DENIED','CANCELLED') "
        "ORDER BY updated_at DESC, id LIMIT 1",
        (tenant_id, run_id),
    ).fetchone()
    status, basis = (None, None) if last is None else (str(last[0]), last[1])
    key = f"reconciled:{row.control_revision}"
    if row.cancel_requested:  # STM-R-24: with a cancel pending only CANCELLED or FAILED
        moved = run_db.transition(
            conn,
            row,
            RunEvent.RECONCILED_RESOLUTION,
            key=key,
            to=RunStatus.CANCELLED,
            reason="CANCELLED",
        )
    elif status == "VERIFIED_SUCCESS" and basis == "VERIFIED":
        moved = run_db.transition(conn, row, RunEvent.RECONCILED_VERIFIED, key=key)
    elif status in ("FAILED", "DENIED", None):
        moved = run_db.transition(
            conn,
            row,
            RunEvent.RECONCILED_RESOLUTION,
            key=key,
            to=RunStatus.FAILED,
            reason="ACTION_FAILED",
        )
    else:  # no effect, or a manual attestation: never completes the run, the planner decides what follows
        moved = run_db.transition(
            conn, row, RunEvent.RECONCILED_RESOLUTION, key=key, to=RunStatus.PLANNING
        )
    return ActionPlan(moved.snapshot())

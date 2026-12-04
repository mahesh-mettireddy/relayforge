"""Run workflow activities (L1: read-only steps). Run as rf_worker. All database I/O of the run lives here.

Each activity is one short transaction with the tenant set first (A2-01), taken from the workflow input that
the relay wrote from the `runs` row. A row of another tenant is invisible (RLS), so a wrong tenant
fails closed.
Each activity is idempotent: a retry after a lost result finds the transition key or the step state and
returns
the current state without a second side effect (STM-G-03).

Write dispatch does not exist here. A WRITE step ends the run FAILED with `WRITE_NOT_REGISTERED` (the write
capability stays unregistered until the ADR-22 list is VERIFIED, TASK-34, TASK-53).
"""

import asyncio
import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

import psycopg
from temporalio import activity

from relayforge.domain.errors import StateConflict
from relayforge.domain.run import TERMINAL, RunEvent, RunStatus
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.worker.activities import run_actions, run_db
from relayforge.worker.activities.run_commands import apply_pending
from relayforge.worker.activities.run_db import Conn, RunRow
from relayforge.worker.workflows.run import (
    APPLY,
    BEGIN_PLAN,
    CHECK_APPROVAL,
    COMPLETE_PLAN,
    EXECUTE_STEP,
    FINISH,
    FINISH_RUN,
    LIMITS,
    NEXT_ACTION,
    NEXT_STEP,
    PROPOSAL_FINISH,
    RECONCILE_STATE,
    RECORD_DISPATCH,
    REPLAN,
    RETRY,
    RETRY_BEGIN,
    RETRY_FIRE,
    REVALIDATE,
    SETTLE_CANCEL,
    SETTLE_PAUSE,
    START,
    ActionPlan,
    ApplyInput,
    ApplyResult,
    DispatchRecord,
    NextStep,
    PlanBegin,
    PlanDecision,
    PlanOutcome,
    RunRef,
    RunSnapshot,
    StepRef,
    WaitDecision,
)
from relayforge.worker.workflows.run import (
    TERMINAL as TERMINAL_ACTION,
)

T = TypeVar("T")

CONTEXT_STALE = "CONTEXT_STALE"
RETRY_BACKOFF_BASE_MS = 1_000
RETRY_BACKOFF_CAP_MS = 30_000
READ_ONLY_KINDS = frozenset({"CONTEXT", "POLICY", "READ", "VERIFY"})  # PLAN steps belong to begin_plan
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


@dataclass(frozen=True)
class ReadStepResult:
    ok: bool
    failure_code: str | None = None
    output_bytes: int = 0
    tool_calls: int | None = None  # the reads that were made. None: the reservation stands (a failed attempt)


class ReadStepExecutor(Protocol):
    """Port for READ steps. The adapter call happens outside any database transaction (INV-02)."""

    async def execute(
        self, tenant_id: uuid.UUID, run_id: uuid.UUID, step_id: uuid.UUID
    ) -> ReadStepResult: ...


class DeterministicRunner(Protocol):
    """Port for the steps of a deterministic run (ADR-29). `role` comes from the stored step."""

    async def execute(
        self, tenant_id: uuid.UUID, run_id: uuid.UUID, step_id: uuid.UUID, role: str
    ) -> ReadStepResult: ...


ROLE_KEY = "deterministic_role"
# Reads one deterministic step makes through the Forge registry. Each read is one TOOL_CALLS unit (B1-04).
DETERMINISTIC_READS = {"INPUTS": 4, "COMPUTE": 1, "COMPARE": 0}

# Proposal outcomes of `planner.plan_next` whose consumer does not exist yet. Each fails the run closed with a
# typed reason instead of being dropped or guessed: propose_action needs validate_proposal, policy and
# approval (AGENT_HARNESS 7), clarify needs the clarification wait, replan needs create_plan_revision
# (section 6.4).
UNHANDLED_PROPOSALS = {
    "PROPOSAL_ACTION": "PROPOSAL_ACTION_NOT_ENABLED",
    "PROPOSAL_CLARIFY": "PROPOSAL_CLARIFY_NOT_ENABLED",
    "PROPOSAL_REPLAN": "PROPOSAL_REPLAN_NOT_ENABLED",
}


def decide(outcome: str, retryable: bool) -> str | None:
    """Pure decision on a planner outcome. None means the run fails with `_reason(outcome)`.

    PROPOSAL_FINISH is a claim: `run.finish` completes only when no step or effect is open. CONTEXT_STALE
    plans again. A retryable typed failure retries within the RETRIES budget. Everything else fails closed."""
    if outcome == PROPOSAL_FINISH:
        return FINISH_RUN
    if outcome == CONTEXT_STALE:
        return REPLAN
    if outcome in UNHANDLED_PROPOSALS:
        return None
    return RETRY if retryable else None


def _reason(outcome: str) -> str:
    if outcome in UNHANDLED_PROPOSALS:
        return UNHANDLED_PROPOSALS[outcome]
    return outcome if _CODE.match(outcome) else "PLANNER_OUTCOME_UNKNOWN"


class _Refused(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _try_reserve(conn: Conn, row: RunRow, wanted: list[tuple[str, int]], key: str) -> str | None:
    """Reserve under the logical key (`step:<id>`, `retry:<id>`). A repeat reserves nothing more."""
    try:
        with conn.transaction():  # savepoint: a refusal rolls back the kinds reserved before it
            for kind, amount in wanted:
                if not run_db.reserve_budget(conn, row.tenant_id, row.id, kind, amount, key):
                    raise _Refused(kind)
    except _Refused as refused:
        return refused.kind
    return None


class RunActivities:
    def __init__(
        self,
        dsn: str,
        read_executor: ReadStepExecutor | None = None,
        *,
        write_path: bool = False,
        deterministic: DeterministicRunner | None = None,
    ) -> None:
        """`write_path` says that this worker also registers the dispatch activities (ADR-22, TASK-41). It is
        False in every production composition until that gate is satisfied, and then a run that reaches a
        write action fails closed with WRITE_NOT_REGISTERED. Tests set it on their own worker."""
        self._dsn = dsn
        self._reader = read_executor
        self._write_path = write_path
        self._deterministic = deterministic

    async def _tx(self, tenant_id: str, work: Callable[[Conn, uuid.UUID], T]) -> T:
        tid = uuid.UUID(tenant_id)

        def run() -> T:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, tid):
                return work(conn, tid)

        return await asyncio.to_thread(run)

    # ---------------------------------------------------------------- start and commands
    @activity.defn(name=START)
    async def start(self, ref: RunRef) -> RunSnapshot:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            if row.status is RunStatus.QUEUED:  # STM-R-02
                row = run_db.transition(
                    conn, row, RunEvent.WORKFLOW_STARTED, key="workflow_started", to=RunStatus.PLANNING
                )
            return row.snapshot()

        return await self._tx(ref.tenant_id, work)

    @activity.defn(name=APPLY)
    async def apply_pending_commands(self, inp: ApplyInput) -> ApplyResult:
        rid = uuid.UUID(inp.run_id)
        return await self._tx(inp.tenant_id, lambda conn, tid: apply_pending(conn, tid, rid, inp.boundary))

    # ---------------------------------------------------------------- limits
    @activity.defn(name=LIMITS)
    async def enforce_limits(self, ref: RunRef) -> RunSnapshot:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            if row.status in TERMINAL or row.status is RunStatus.CREATED or row.cancel_requested:
                return row.snapshot()  # cancel dominates, and a terminal run has nothing to enforce
            try:
                if row.seconds_to_deadline is not None and row.seconds_to_deadline <= 0:  # STM-R-34
                    return run_db.transition(
                        conn, row, RunEvent.RUN_DEADLINE_ELAPSED, key="run_deadline", reason="RUN_DEADLINE"
                    ).snapshot()
                conn.execute(
                    "UPDATE run_budgets SET consumed = GREATEST(consumed, %s), updated_at = now() "
                    "WHERE tenant_id = %s AND run_id = %s AND kind = 'WALL_TIME_MS'",
                    (int(row.age_ms), tid, rid),
                )
                kind = run_db.exhausted_kind(conn, tid, rid)
                if kind is not None:  # STM-R-09, DSP-13
                    return run_db.fail(conn, row, "BUDGET_EXHAUSTED", "budget_exhausted").snapshot()
            except (
                StateConflict
            ):  # STM-G-04: an unresolved effect blocks a terminal status, so it resolves first
                return row.snapshot()
            return row.snapshot()

        return await self._tx(ref.tenant_id, work)

    # ---------------------------------------------------------------- pause and cancel at the boundary
    @activity.defn(name=SETTLE_PAUSE)
    async def settle_pause(self, ref: RunRef) -> RunSnapshot:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            if row.status is not RunStatus.PAUSING:
                return row.snapshot()
            flying, unknown = run_db.in_flight(conn, tid, rid)
            if unknown > 0 or row.unresolved_effect_count > 0:  # STM-R-28: never PAUSED over a hidden effect
                return run_db.transition(
                    conn, row, RunEvent.UNKNOWN_EFFECT_FOUND, key=f"pause_unknown:{row.control_revision}"
                ).snapshot()
            if flying > 0:  # A2-03: wait for the DSP-08 result
                return row.snapshot()
            return run_db.transition(
                conn, row, RunEvent.SAFE_BOUNDARY_REACHED, key=f"safe_boundary:{row.control_revision}"
            ).snapshot()  # STM-R-26

        return await self._tx(ref.tenant_id, work)

    @activity.defn(name=SETTLE_CANCEL)
    async def settle_cancel(self, ref: RunRef) -> RunSnapshot:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            if row.status is not RunStatus.CANCEL_REQUESTED:
                return row.snapshot()
            flying, unknown = run_db.in_flight(conn, tid, rid)
            if (
                unknown > 0 or row.unresolved_effect_count > 0
            ):  # STM-R-31: no claim of rollback or cancellation
                return run_db.transition(
                    conn, row, RunEvent.EFFECT_UNRESOLVED, key="cancel_unresolved"
                ).snapshot()
            if flying > 0:
                return row.snapshot()
            return run_db.transition(
                conn, row, RunEvent.PENDING_EFFECTS_RESOLVED, key="cancel_settled", reason="CANCELLED"
            ).snapshot()  # STM-R-30

        return await self._tx(ref.tenant_id, work)

    # ---------------------------------------------------------------- read-only steps
    @activity.defn(name=NEXT_STEP)
    async def next_step(self, ref: RunRef) -> NextStep:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> NextStep:
            row = run_db.load_run(conn, tid, rid)
            if row.status is not RunStatus.PLANNING or row.current_plan_revision is None:
                return NextStep(row.snapshot())
            found = conn.execute(
                "SELECT s.id, s.kind FROM steps s WHERE s.tenant_id = %s AND s.run_id = %s "
                "AND s.plan_revision_no = %s AND s.kind <> 'PLAN' AND s.state IN ('PENDING','ACTIVE') "
                "AND NOT EXISTS (SELECT 1 FROM step_dependencies d JOIN steps dep "
                "  ON dep.tenant_id = d.tenant_id AND dep.id = d.depends_on_step_id "
                "  WHERE d.tenant_id = s.tenant_id AND d.step_id = s.id "
                "  AND dep.state NOT IN ('DONE','SKIPPED')) "
                "ORDER BY s.step_no LIMIT 1",
                (tid, rid, row.current_plan_revision),
            ).fetchone()
            return NextStep(row.snapshot(), str(found[0]), found[1]) if found else NextStep(row.snapshot())

        return await self._tx(ref.tenant_id, work)

    @activity.defn(name=EXECUTE_STEP)
    async def execute_step(self, ref: StepRef) -> RunSnapshot:
        rid, sid = uuid.UUID(ref.run_id), uuid.UUID(ref.step_id)

        role: str | None = None

        def begin(conn: Conn, tid: uuid.UUID) -> tuple[RunSnapshot, str | None]:
            nonlocal role
            row = run_db.load_run(conn, tid, rid, lock=True)
            step = conn.execute(
                "SELECT kind, state, expected_versions->>%s FROM steps"
                " WHERE tenant_id = %s AND run_id = %s AND id = %s FOR UPDATE",
                (ROLE_KEY, tid, rid, sid),
            ).fetchone()
            if (
                row.status is not RunStatus.PLANNING
                or step is None
                or step[1] in ("DONE", "SKIPPED", "FAILED")
            ):
                return row.snapshot(), None
            kind, state, role = step
            if kind == "WRITE":  # the write capability is unregistered at L1
                self._mark(conn, tid, sid, "FAILED")
                return run_db.fail(conn, row, "WRITE_NOT_REGISTERED", f"step_failed:{sid}").snapshot(), None
            if kind not in READ_ONLY_KINDS:
                self._mark(conn, tid, sid, "FAILED")
                return run_db.fail(conn, row, "UNSUPPORTED_STEP_KIND", f"step_failed:{sid}").snapshot(), None
            if state == "PENDING":
                reads = DETERMINISTIC_READS.get(role or "", 0) if role is not None else 1
                wanted = [("STEPS", 1)] + ([("TOOL_CALLS", reads)] if kind == "READ" and reads else [])
                if _try_reserve(conn, row, wanted, f"step:{sid}") is not None:
                    self._mark(conn, tid, sid, "FAILED")
                    return run_db.fail(
                        conn, row, "BUDGET_EXHAUSTED", f"budget_exhausted:{sid}"
                    ).snapshot(), None
                self._mark(conn, tid, sid, "ACTIVE")
                run_db.append_event(conn, tid, rid, row.control_revision, "step.started", {"kind": kind}, sid)
            return row.snapshot(), kind

        snap, kind = await self._tx(ref.tenant_id, begin)
        if kind is None:
            return snap
        result = ReadStepResult(True)
        if role is not None:  # a step of a deterministic run: only its own executor may run it
            if self._deterministic is None:
                result = ReadStepResult(False, "DETERMINISTIC_EXECUTOR_UNAVAILABLE")
            else:
                result = await self._deterministic.execute(uuid.UUID(ref.tenant_id), rid, sid, role)
        elif kind == "READ":
            if self._reader is None:  # explicit failure, no demo data (INV-20)
                result = ReadStepResult(False, "READ_EXECUTOR_UNAVAILABLE")
            else:
                result = await self._reader.execute(uuid.UUID(ref.tenant_id), rid, sid)

        def finish(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            step = conn.execute(
                "SELECT state FROM steps WHERE tenant_id = %s AND id = %s FOR UPDATE", (tid, sid)
            ).fetchone()
            if step is None or step[0] != "ACTIVE":
                return row.snapshot()  # a retry after the result was recorded
            run_db.settle_budget(conn, tid, rid, "STEPS", f"step:{sid}", 1)
            if kind == "READ":
                held = DETERMINISTIC_READS.get(role or "", 0) if role is not None else 1
                made = held if result.tool_calls is None else result.tool_calls
                run_db.settle_budget(conn, tid, rid, "TOOL_CALLS", f"step:{sid}", made)
                if result.output_bytes:
                    run_db.settle_budget(conn, tid, rid, "OUTPUT_BYTES", f"step:{sid}", result.output_bytes)
            self._mark(conn, tid, sid, "DONE" if result.ok else "FAILED")
            run_db.append_event(
                conn, tid, rid, row.control_revision, "step.finished",
                {"kind": kind, "ok": result.ok, "reason_code": result.failure_code}, sid,
            )  # fmt: skip
            if result.ok:
                return row.snapshot()
            return run_db.fail(
                conn, row, _reason(result.failure_code or "STEP_FAILED"), f"step_failed:{sid}"
            ).snapshot()

        return await self._tx(ref.tenant_id, finish)

    @staticmethod
    def _mark(conn: Conn, tid: uuid.UUID, step_id: uuid.UUID, state: str) -> None:
        conn.execute(
            "UPDATE steps SET state = %s, revision = revision + 1, updated_at = now() "
            "WHERE tenant_id = %s AND id = %s",
            (state, tid, step_id),
        )

    # ---------------------------------------------------------------- planning rounds
    @activity.defn(name=BEGIN_PLAN)
    async def begin_plan(self, ref: RunRef) -> PlanBegin:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> PlanBegin:
            row = run_db.load_run(conn, tid, rid, lock=True)
            if row.status is not RunStatus.PLANNING:
                return PlanBegin(row.snapshot())
            revision = row.current_plan_revision
            if revision is None:
                revision = self._first_plan_revision(conn, tid, rid)
            existing = conn.execute(
                "SELECT id FROM steps WHERE tenant_id = %s AND run_id = %s AND plan_revision_no = %s "
                "AND kind = 'PLAN' AND state = 'ACTIVE' ORDER BY step_no LIMIT 1",
                (tid, rid, revision),
            ).fetchone()
            if existing:  # a retry or a restarted worker: the reservation was made with the step
                return PlanBegin(row.snapshot(), str(existing[0]))
            step_id = uuid.uuid4()
            if _try_reserve(conn, row, [("STEPS", 1), ("MODEL_CALLS", 1)], f"step:{step_id}") is not None:
                return PlanBegin(
                    run_db.fail(
                        conn, row, "BUDGET_EXHAUSTED", f"budget_exhausted:plan:{row.control_revision}"
                    ).snapshot()
                )
            conn.execute(
                "INSERT INTO steps (tenant_id, id, run_id, plan_revision_no, step_no, kind, state) "
                "SELECT %s, %s, %s, %s, COALESCE(max(step_no), 0) + 1, 'PLAN', 'ACTIVE' FROM steps "
                "WHERE tenant_id = %s AND run_id = %s AND plan_revision_no = %s",
                (tid, step_id, rid, revision, tid, rid, revision),
            )
            run_db.append_event(
                conn, tid, rid, row.control_revision, "step.started", {"kind": "PLAN"}, step_id
            )
            return PlanBegin(row.snapshot(), str(step_id))

        return await self._tx(ref.tenant_id, work)

    @staticmethod
    def _first_plan_revision(conn: Conn, tid: uuid.UUID, rid: uuid.UUID) -> int:
        """Revision 1 records only that planning started. The steps come from the planner, never from here."""
        plan: dict[str, Any] = {"source": "run_workflow", "steps": []}
        digest = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).digest()
        conn.execute(
            "INSERT INTO plan_revisions (tenant_id, id, run_id, revision_no, goal_revision, plan, plan_hash, "
            "created_by_kind) SELECT tenant_id, %s, id, 1, goal_revision, %s, %s, 'PLANNER' FROM runs "
            "WHERE tenant_id = %s AND id = %s",
            (uuid.uuid4(), json.dumps(plan), digest, tid, rid),
        )
        conn.execute(
            "UPDATE runs SET current_plan_revision = 1, updated_at = now() WHERE tenant_id = %s AND id = %s",
            (tid, rid),
        )
        return 1

    @activity.defn(name=COMPLETE_PLAN)
    async def complete_plan(self, out: PlanOutcome) -> PlanDecision:
        rid, sid = uuid.UUID(out.run_id), uuid.UUID(out.step_id)
        action = decide(out.outcome, out.retryable)

        def work(conn: Conn, tid: uuid.UUID) -> PlanDecision:
            row = run_db.load_run(conn, tid, rid, lock=True)
            step = conn.execute(
                "SELECT state FROM steps WHERE tenant_id = %s AND id = %s FOR UPDATE", (tid, sid)
            ).fetchone()
            if row.status in TERMINAL:
                return PlanDecision(TERMINAL_ACTION, row.snapshot())
            retries = self._retries_consumed(conn, tid, rid)
            backoff = min(RETRY_BACKOFF_CAP_MS, RETRY_BACKOFF_BASE_MS * 2**retries) if action == RETRY else 0
            if step is None or step[0] != "ACTIVE" or row.status is not RunStatus.PLANNING:
                # a retry after this result was recorded, or a command moved the run: decide again
                return PlanDecision(action or TERMINAL_ACTION, row.snapshot(), backoff)
            self._settle_plan(conn, tid, rid, sid, out)
            self._mark(conn, tid, sid, "DONE" if action == FINISH_RUN else "FAILED")
            run_db.append_event(
                conn, tid, rid, row.control_revision, "step.finished",
                {"kind": "PLAN", "outcome": _reason(out.outcome)}, sid,
            )  # fmt: skip
            if (
                action is None
            ):  # MODEL_UNAVAILABLE and every other typed failure: surfaced, never replaced by a plan
                failed = run_db.fail(conn, row, _reason(out.outcome), f"plan_failed:{sid}")
                return PlanDecision(TERMINAL_ACTION, failed.snapshot())
            if action in (RETRY, REPLAN):
                if _try_reserve(conn, row, [("RETRIES", 1)], f"retry:{sid}") is not None:
                    failed = run_db.fail(conn, row, "BUDGET_EXHAUSTED", f"budget_exhausted:retry:{sid}")
                    return PlanDecision(TERMINAL_ACTION, failed.snapshot())
                run_db.settle_budget(conn, tid, rid, "RETRIES", f"retry:{sid}", 1)
            return PlanDecision(action, row.snapshot(), backoff)

        return await self._tx(out.tenant_id, work)

    @staticmethod
    def _retries_consumed(conn: Conn, tid: uuid.UUID, rid: uuid.UUID) -> int:
        row = conn.execute(
            "SELECT consumed FROM run_budgets WHERE tenant_id = %s AND run_id = %s AND kind = 'RETRIES'",
            (tid, rid),
        ).fetchone()
        return 0 if row is None else min(int(row[0]), 16)

    @staticmethod
    def _settle_plan(conn: Conn, tid: uuid.UUID, rid: uuid.UUID, sid: uuid.UUID, out: PlanOutcome) -> None:
        key = f"step:{sid}"
        run_db.settle_budget(conn, tid, rid, "STEPS", key, 1)
        call = None
        if out.model_call_id:
            call = conn.execute(
                "SELECT reserved_tokens, input_tokens, input_tokens_state, output_tokens, "
                "output_tokens_state "
                "FROM model_calls WHERE tenant_id = %s AND run_id = %s AND id = %s",
                (tid, rid, uuid.UUID(out.model_call_id)),
            ).fetchone()
        if call is None:  # no call was recorded (context, privacy or budget stopped it): charge no call
            run_db.settle_budget(conn, tid, rid, "MODEL_CALLS", key, 0)
            held = conn.execute(
                "SELECT 1 FROM budget_reservations WHERE tenant_id = %s AND run_id = %s "
                "AND reservation_key = %s AND kind = 'TOKENS' AND state = 'RESERVED'",
                (tid, rid, key),
            ).fetchone()
            if held is not None:  # tokens were reserved, so a call may have happened: never free (DSP-13)
                run_db.settle_budget(conn, tid, rid, "TOKENS", key, 0, unknown=True)
            return
        run_db.settle_budget(conn, tid, rid, "MODEL_CALLS", key, 1)
        reserved, in_tokens, in_state, out_tokens, out_state = call
        if in_state == "ACTUAL" and out_state == "ACTUAL":
            run_db.settle_budget(conn, tid, rid, "TOKENS", key, int(in_tokens or 0) + int(out_tokens or 0))
        else:  # unknown usage settles at the reserved amount, never at zero (DSP-13)
            run_db.settle_budget(conn, tid, rid, "TOKENS", key, int(reserved), unknown=True)

    # ---------------------------------------------------------------- completion
    @activity.defn(name=FINISH)
    async def finish(self, ref: RunRef) -> RunSnapshot:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            if row.status is not RunStatus.PLANNING or row.current_plan_revision is None:
                return row.snapshot()
            if run_actions.manual_attestation_exists(conn, tid, rid):  # D-A23: never COMPLETED
                reason = "MANUAL_ATTESTATION_NOT_COMPLETABLE"
                return run_db.fail(conn, row, reason, "finish_attested").snapshot()
            open_steps = conn.execute(
                "SELECT count(*) FROM steps WHERE tenant_id = %s AND run_id = %s AND plan_revision_no = %s "
                "AND state IN ('PENDING','ACTIVE')",
                (tid, rid, row.current_plan_revision),
            ).fetchone()[0]
            if open_steps or row.unresolved_effect_count:
                return row.snapshot()  # steps are still open: the loop runs them first
            row = run_db.transition(conn, row, RunEvent.PROPOSAL_FINISH, key="finish_proposed")  # STM-R-04
            return run_db.transition(
                conn, row, RunEvent.ALL_OUTCOMES_VERIFIED, key="all_outcomes_verified", reason="COMPLETED"
            ).snapshot()  # STM-R-21: read-only runs have no write outcome to verify

        return await self._tx(ref.tenant_id, work)

    # ---------------------------------------------------------------- L2 (approval, dispatch, reconcile)
    @activity.defn(name=CHECK_APPROVAL)
    async def check_approval(self, ref: RunRef) -> ActionPlan:
        rid = uuid.UUID(ref.run_id)
        return await self._tx(ref.tenant_id, lambda conn, tid: run_actions.check_approval(conn, tid, rid))

    @activity.defn(name=REVALIDATE)
    async def revalidate(self, ref: RunRef) -> ActionPlan:
        rid = uuid.UUID(ref.run_id)
        return await self._tx(ref.tenant_id, lambda conn, tid: run_actions.revalidate(conn, tid, rid))

    @activity.defn(name=NEXT_ACTION)
    async def next_action(self, ref: RunRef) -> ActionPlan:
        rid = uuid.UUID(ref.run_id)
        return await self._tx(
            ref.tenant_id, lambda conn, tid: run_actions.next_action(conn, tid, rid, self._write_path)
        )

    @activity.defn(name=RECORD_DISPATCH)
    async def record_dispatch(self, rec: DispatchRecord) -> WaitDecision:
        return await self._tx(rec.tenant_id, lambda conn, tid: run_actions.record_dispatch(conn, rec))

    @activity.defn(name=RETRY_BEGIN)
    async def retry_begin(self, ref: RunRef) -> WaitDecision:
        rid = uuid.UUID(ref.run_id)
        return await self._tx(ref.tenant_id, lambda conn, tid: run_actions.retry_begin(conn, tid, rid))

    @activity.defn(name=RETRY_FIRE)
    async def retry_fire(self, ref: RunRef) -> RunSnapshot:
        rid = uuid.UUID(ref.run_id)
        return await self._tx(
            ref.tenant_id, lambda conn, tid: run_actions.retry_fire(conn, tid, rid).snapshot()
        )

    @activity.defn(name=RECONCILE_STATE)
    async def reconcile_state(self, ref: RunRef) -> ActionPlan:
        rid = uuid.UUID(ref.run_id)
        return await self._tx(
            ref.tenant_id, lambda conn, tid: run_actions.reconcile_state(conn, tid, rid, self._write_path)
        )


def run_activity_functions(a: RunActivities) -> list[Callable[..., object]]:
    return [
        a.start,
        a.apply_pending_commands,
        a.enforce_limits,
        a.settle_pause,
        a.settle_cancel,
        a.next_step,
        a.execute_step,
        a.begin_plan,
        a.complete_plan,
        a.finish,
        a.check_approval,
        a.revalidate,
        a.next_action,
        a.record_dispatch,
        a.retry_begin,
        a.retry_fire,
        a.reconcile_state,
    ]

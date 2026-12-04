"""Run workflow (LLD REC-W-01..W-11, OBX-I-05, OBX-I-06). L1: read-only steps. L2 (TASK-53): approval wait,
write dispatch states and reconciliation paths.

Deterministic: no database, clock, randomness or network access here. Every decision is a function of activity
results, and everything else is an activity called by name, so this module imports nothing from
infrastructure.
Payloads are IDs, status codes and counters only (REC-W-02).

Control flow, per iteration of the loop (REC-W-03):

1. `run.apply_pending_commands` at a safe boundary (OBX-I-06). Signals only wake the loop (REC-W-10). The
   persisted command rows are authoritative, so a lost or duplicated signal changes nothing.
2. `run.enforce_limits`: run deadline (EXPIRED) and exhausted budgets (FAILED, BUDGET_EXHAUSTED).
3. By status: PAUSING and CANCEL_REQUESTED settle once no effect is in flight, PAUSED and the other waiting
   statuses sleep until a wake-up or the poll timer, PLANNING runs the next pending read step or plans.

L2 (behind `workflow.patched(L2_PATCH)`, so histories recorded before it still replay):

- AWAITING_APPROVAL waits for the `approval_decision` signal (or the poll timer) at the AWAITING_APPROVAL
  boundary and then reads the approval row (`run.check_approval`). The signal only wakes the loop.
- EXECUTING and VERIFYING call `dispatch.action` for the next unresolved action. The activity loads the
  state by logical action ID first, so a retry after a crash never sends a second time. The workflow
  retries only what the activity raises as retryable (a live claim, a lock timeout, an audit outage).
  An uncertain outcome is a returned status: it moves the run to NEEDS_RECONCILIATION, never to a second send.
- NEEDS_RECONCILIATION calls `dispatch.reconcile` (reads only) until the action is resolved, then
  `run.reconcile_state` applies the resolution to the run. It never calls `dispatch.action`.
- RETRY_WAIT sleeps a backoff counted against the RETRIES budget, then returns to EXECUTING.
`dispatch.*` activities exist only on a worker that registers the write capability (ADR-22, TASK-41). A worker
without them runs with `write_path` off: `run.next_action` then fails the run closed, and nothing here
schedules a dispatch activity.

Deterministic mode (ADR-29, behind `workflow.patched(DETERMINISTIC_PATCH)`): when no step is ready, the
`run.deterministic_plan` activity reads the stored step graph of the run's contract revision. A contract that
declares `execution_mode: deterministic` gets its steps created once (read inputs, compute, compare) and
they run through `run.execute_step`. An optional AI explanation step follows only when the contract asks
for it, and `run.finish` completes the run. No planner call is made. Any other contract continues with the
planner below.

Planning never invents a plan. The planner activity returns a typed outcome: a gateway failure code (for
example MODEL_UNAVAILABLE, which ends the run FAILED with that reason), a context outcome, or one of
PROPOSAL_ACTION, PROPOSAL_CLARIFY, PROPOSAL_FINISH, PROPOSAL_REPLAN for a strictly parsed proposal (TASK-26).
The workflow passes the outcome code to `run.complete_plan`, which decides (`run_lifecycle.decide`). Only
PROPOSAL_FINISH continues to `run.finish`. The other proposal kinds fail the run closed with a typed
`*_NOT_ENABLED` reason until their consumers exist. The proposal body never enters workflow history
(REC-W-02), so this decision changed no workflow command and needs no patch marker.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from relayforge.worker.activities.dispatch import (
        DISPATCH_ACTIVITY,
        RECONCILE_ACTIVITY,
        DispatchInput,
        DispatchOutput,
    )

RUN_WORKFLOW_TYPE = "RunWorkflow"

# Activity names, registered by `relayforge.worker.registry`.
START = "run.start"
APPLY = "run.apply_pending_commands"
LIMITS = "run.enforce_limits"
SETTLE_PAUSE = "run.settle_pause"
SETTLE_CANCEL = "run.settle_cancel"
NEXT_STEP = "run.next_step"
EXECUTE_STEP = "run.execute_step"
BEGIN_PLAN = "run.begin_plan"
COMPLETE_PLAN = "run.complete_plan"
FINISH = "run.finish"
PLANNER = "planner.plan_next"
CHECK_APPROVAL = "run.check_approval"
NEXT_ACTION = "run.next_action"
RECORD_DISPATCH = "run.record_action_result"
RETRY_BEGIN = "run.retry_begin"
RETRY_FIRE = "run.retry_fire"
RECONCILE_STATE = "run.reconcile_state"
REVALIDATE = "run.revalidate"
DETERMINISTIC_PLAN = "run.deterministic_plan"
DETERMINISTIC_EXPLAIN = "run.deterministic_explain"
DETERMINISTIC_SKIP_EXPLAIN = "run.deterministic_skip_explain"
L2_PATCH = "run-l2-write-path"
DETERMINISTIC_PATCH = "run-deterministic-plan"
BOUNDED_STEP_PATCH = "run-bounded-step-retry"  # B1-03
EXPLAIN_SKIP_PATCH = "run-explain-skip"  # B1-07
L2_STATUSES = frozenset(
    {"VALIDATING", "AWAITING_APPROVAL", "EXECUTING", "VERIFYING", "NEEDS_RECONCILIATION", "RETRY_WAIT"}
)

# Safe boundaries (OBX-I-06).
BEFORE_STEP = "BEFORE_STEP"
AWAITING_APPROVAL = "AWAITING_APPROVAL"
RETRY_WAIT = "RETRY_WAIT"
PAUSED_BOUNDARY = "PAUSED"
AFTER_RESULT = "AFTER_RESULT"

# Planner outcomes the loop acts on (the full set is in worker/activities/planner.py).
PROPOSAL_FINISH = "PROPOSAL_FINISH"
CONTEXT_STALE = "CONTEXT_STALE"

# Plan decisions returned by run.complete_plan.
RETRY, REPLAN, FINISH_RUN, TERMINAL = "RETRY", "REPLAN", "FINISH", "TERMINAL"

POLL_SECONDS = 60.0  # a waiting run re-reads the database at least this often (missed signals, deadlines)
SETTLE_POLL_SECONDS = 2.0  # waiting for an in-flight effect before PAUSED or CANCELLED
RECONCILE_POLL_SECONDS = 30.0  # an unresolved effect is looked up again at least this often
DISPATCH_PAUSE_SECONDS = 5.0  # a dispatch that is not final yet is asked again after this
RECOVERY_POLL_SECONDS = 30.0  # reconcile-only mode: wait for the operator, claim nothing
MAX_LOOPS_PER_EXECUTION = 200  # then Continue-As-New at the loop top (REC-W-05)

_DB_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1), backoff_coefficient=2.0, maximum_interval=timedelta(seconds=30)
)
_DB_TIMEOUT = timedelta(seconds=60)
_STEP_TIMEOUT = timedelta(minutes=10)
_PLANNER_TIMEOUT = timedelta(seconds=120)
_DISPATCH_TIMEOUT = timedelta(seconds=120)
# Only what the activity raises as retryable is retried (a live claim, RETRY_LATER, an audit outage), and a
# timed out or crashed attempt, which the executor resolves from the stored state and never by sending again
# (REC-07).
_DISPATCH_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=15),
    maximum_attempts=6,
)
_RECONCILE_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=15),
    maximum_attempts=3,
)
# A step that keeps failing is not retried without end: after five attempts, or at once for a stored-data
# fault, the workflow goes back to the loop top, where cancel, pause, the deadline and budgets apply (B1-03).
_STEP_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
    non_retryable_error_types=["ArtifactCorrupt", "KeyError", "TypeError", "ValueError", "StopIteration"],
)
STEP_FAULT_WAIT_SECONDS = 30.0
_PLANNER_RETRY = RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=2))


@dataclass
class RunRef:
    tenant_id: str
    run_id: str


@dataclass
class RunSnapshot:
    status: str
    control_revision: int
    terminal: bool
    pause_requested: bool = False
    cancel_requested: bool = False
    seconds_to_deadline: float | None = None
    reason: str | None = None


@dataclass
class ApplyInput:
    tenant_id: str
    run_id: str
    boundary: str


@dataclass
class ApplyResult:
    snapshot: RunSnapshot
    applied: int = 0
    rejected: int = 0
    deferred: int = 0


@dataclass
class NextStep:
    snapshot: RunSnapshot
    step_id: str | None = None
    kind: str | None = None


@dataclass
class StepRef:
    tenant_id: str
    run_id: str
    step_id: str


@dataclass
class PlanBegin:
    snapshot: RunSnapshot
    step_id: str | None = None


@dataclass
class PlanOutcome:
    """Mirror of `PlannerResult` plus the step it belongs to. JSON compatible with the planner activity."""

    tenant_id: str
    run_id: str
    step_id: str
    outcome: str
    retryable: bool = False
    model_call_id: str | None = None


@dataclass
class PlannerReply:
    outcome: str
    retryable: bool = False
    envelope_id: str | None = None
    model_call_id: str | None = None
    detail: list[str] = field(default_factory=list)
    proposal_id: str | None = None  # set for a PROPOSAL_* outcome. The body never enters history (REC-W-02)


@dataclass
class PlanDecision:
    action: str
    snapshot: RunSnapshot
    retry_after_ms: int = 0


@dataclass
class ActionBrief:
    """What a dispatch activity needs, read from the action and approval rows by `run.next_action`."""

    action_id: str
    action_hash: str  # hex
    dependency_vector_hash: str  # hex
    approval_id: str | None
    status: str


@dataclass
class ActionPlan:
    snapshot: RunSnapshot
    action: ActionBrief | None = None
    can_dispatch: bool = False  # the worker registers the write capability (ADR-22)


@dataclass
class DispatchRecord:
    """The outcome of one dispatch activity, or the error that ended it. `run.record_action_result` decides
    from the stored action row and uses this only as a hint."""

    tenant_id: str
    run_id: str
    action_id: str
    status: str
    reason_code: str | None = None
    error_type: str | None = None


@dataclass
class DeterministicReply:
    """`mode` is "planner" (the contract does not opt in: the planner path is unchanged) or "deterministic".
    `open_steps` counts the steps that still have to run, without the optional explanation step."""

    snapshot: RunSnapshot
    mode: str = "planner"
    created: bool = False
    open_steps: int = 0
    explain_step_id: str | None = None


@dataclass
class WaitDecision:
    snapshot: RunSnapshot
    wait_ms: int = 0


def expected_workflow_id(tenant_id: str, run_id: str) -> str:
    """OBX-03. Mirrors `infrastructure.outbox` (workflow code cannot import infrastructure)."""
    return f"rf-run-{tenant_id}-{run_id}"


@workflow.defn(name=RUN_WORKFLOW_TYPE)
class RunWorkflow:
    def __init__(self) -> None:
        self._wake = False
        self._wakeups = 0
        self._boundary = BEFORE_STEP

    @workflow.signal
    def command_wakeup(self, wake: dict[str, Any]) -> None:
        self._poke()

    @workflow.signal
    def approval_decision(self, wake: dict[str, Any]) -> None:
        self._poke()

    @workflow.signal
    def invalidation(self, wake: dict[str, Any]) -> None:
        self._poke()

    @workflow.signal
    def reconciliation_requested(self, wake: dict[str, Any]) -> None:
        self._poke()

    @workflow.query
    def wakeups(self) -> int:
        return self._wakeups

    def _poke(self) -> None:
        self._wake = True
        self._wakeups += 1

    async def _call(self, name: str, arg: Any, result_type: type, limit: timedelta = _DB_TIMEOUT) -> Any:
        return await workflow.execute_activity(
            name, arg, result_type=result_type, start_to_close_timeout=limit, retry_policy=_DB_RETRY
        )

    async def _wait(self, seconds: float, snap: RunSnapshot | None = None) -> None:
        """Sleep until a wake-up or the timer. Holds no worker. A deadline shortens the wait."""
        if snap is not None and snap.seconds_to_deadline is not None:
            seconds = min(seconds, max(snap.seconds_to_deadline, 0.0) + 0.5)
        try:
            await workflow.wait_condition(lambda: self._wake, timeout=timedelta(seconds=max(seconds, 0.05)))
        except TimeoutError:
            pass

    @workflow.run
    async def run(self, inp: dict[str, str]) -> str:
        tenant_id, run_id = inp.get("tenant_id"), inp.get("run_id")
        if (
            not tenant_id
            or not run_id
            or workflow.info().workflow_id != expected_workflow_id(tenant_id, run_id)
        ):
            raise ApplicationError("WORKFLOW_ID_MISMATCH", non_retryable=True)
        ref = RunRef(tenant_id, run_id)
        snap: RunSnapshot = await self._call(START, ref, RunSnapshot)
        loops = 0
        while True:
            if loops >= MAX_LOOPS_PER_EXECUTION or workflow.info().is_continue_as_new_suggested():
                # Safe checkpoint: no activity in flight, signals are flags only, commands live in PostgreSQL.
                workflow.continue_as_new(inp)
            loops += 1
            self._wake = False
            applied: ApplyResult = await self._call(
                APPLY, ApplyInput(tenant_id, run_id, self._boundary), ApplyResult
            )
            snap = applied.snapshot
            self._boundary = BEFORE_STEP
            if snap.terminal:
                return snap.status
            snap = await self._call(LIMITS, ref, RunSnapshot)
            if snap.terminal:
                return snap.status
            final = await self._dispatch(ref, snap)
            if final is not None:
                return final

    async def _dispatch(self, ref: RunRef, snap: RunSnapshot) -> str | None:
        """One step of the loop for the current status. Returns the terminal status, or None to loop."""
        status = snap.status
        if status == "PAUSING":
            snap = await self._call(SETTLE_PAUSE, ref, RunSnapshot)
            if snap.status == "PAUSING":  # an effect is in flight: wait for its result
                await self._wait(SETTLE_POLL_SECONDS, snap)
                self._boundary = AFTER_RESULT
            return snap.status if snap.terminal else None
        if status == "CANCEL_REQUESTED":
            snap = await self._call(SETTLE_CANCEL, ref, RunSnapshot)
            if snap.status == "CANCEL_REQUESTED":
                await self._wait(SETTLE_POLL_SECONDS, snap)
                self._boundary = AFTER_RESULT
            return snap.status if snap.terminal else None
        if status in L2_STATUSES and workflow.patched(L2_PATCH):
            return await self._l2(ref, snap)
        if status in ("PAUSED", "NEEDS_RECONCILIATION", "AWAITING_APPROVAL", "RETRY_WAIT"):
            await self._wait(POLL_SECONDS, snap)
            self._boundary = {
                "PAUSED": PAUSED_BOUNDARY,
                "AWAITING_APPROVAL": AWAITING_APPROVAL,
                "RETRY_WAIT": RETRY_WAIT,
            }.get(status, BEFORE_STEP)
            return None
        if status == "PLANNING":
            return await self._plan_or_step(ref)
        # VALIDATING belongs to the proposal path (TASK-26), EXECUTING and VERIFYING to L2 above.
        raise ApplicationError(f"UNSUPPORTED_STATUS:{status}", non_retryable=True)

    async def _plan_or_step(self, ref: RunRef) -> str | None:
        nxt: NextStep = await self._call(NEXT_STEP, ref, NextStep)
        if nxt.snapshot.terminal:
            return nxt.snapshot.status
        if nxt.step_id is not None:
            step_ref = StepRef(ref.tenant_id, ref.run_id, nxt.step_id)
            if workflow.patched(BOUNDED_STEP_PATCH):
                try:
                    snap: RunSnapshot = await workflow.execute_activity(
                        EXECUTE_STEP, step_ref, result_type=RunSnapshot,
                        start_to_close_timeout=_STEP_TIMEOUT, retry_policy=_STEP_RETRY,
                    )  # fmt: skip
                except ActivityError:
                    self._boundary = AFTER_RESULT
                    await self._wait(STEP_FAULT_WAIT_SECONDS)  # then the loop applies commands and limits
                    return None
            else:
                snap = await self._call(EXECUTE_STEP, step_ref, RunSnapshot, _STEP_TIMEOUT)
            self._boundary = AFTER_RESULT
            return snap.status if snap.terminal else None
        if workflow.patched(DETERMINISTIC_PATCH):
            handled, final = await self._deterministic(ref)
            if handled:
                return final
        begin: PlanBegin = await self._call(BEGIN_PLAN, ref, PlanBegin)
        if begin.snapshot.terminal:
            return begin.snapshot.status
        if begin.step_id is None:  # the status changed under us: read it again
            return None
        reply: PlannerReply = await workflow.execute_activity(
            PLANNER,
            {
                "tenant_id": ref.tenant_id,
                "run_id": ref.run_id,
                "step_id": begin.step_id,
                "request_id": workflow.uuid4().hex,
            },
            result_type=PlannerReply,
            start_to_close_timeout=_PLANNER_TIMEOUT,
            retry_policy=_PLANNER_RETRY,
        )
        decision: PlanDecision = await self._call(
            COMPLETE_PLAN,
            PlanOutcome(
                ref.tenant_id, ref.run_id, begin.step_id, reply.outcome, reply.retryable, reply.model_call_id
            ),
            PlanDecision,
        )
        self._boundary = AFTER_RESULT
        if decision.snapshot.terminal:
            return decision.snapshot.status
        if decision.action == RETRY:
            await self._wait(decision.retry_after_ms / 1000.0, decision.snapshot)
            self._boundary = RETRY_WAIT
        elif decision.action == FINISH_RUN:
            done: RunSnapshot = await self._call(FINISH, ref, RunSnapshot)
            return done.status if done.terminal else None
        return None

    # ---------------------------------------------------------------- deterministic mode (ADR-29)
    async def _deterministic(self, ref: RunRef) -> tuple[bool, str | None]:
        """No step is ready. A contract that declares the deterministic mode gets its steps from the stored
        step graph (once), runs them through `run.execute_step`, optionally asks for the AI explanation and
        then finishes. No planner call is made. Returns (handled, terminal status). Any other contract is
        not handled and the caller takes the planner path."""
        reply: DeterministicReply = await self._call(DETERMINISTIC_PLAN, ref, DeterministicReply)
        if reply.snapshot.terminal:
            return True, reply.snapshot.status
        if reply.mode != "deterministic":
            return False, None
        self._boundary = AFTER_RESULT
        if reply.open_steps > 0:
            if not reply.created:  # a step is open but not ready: never spin
                await self._wait(SETTLE_POLL_SECONDS, reply.snapshot)
            return True, None
        if reply.explain_step_id is not None:
            explain_ref = StepRef(ref.tenant_id, ref.run_id, reply.explain_step_id)
            try:
                explained: RunSnapshot = await workflow.execute_activity(
                    DETERMINISTIC_EXPLAIN,
                    explain_ref,
                    result_type=RunSnapshot,
                    start_to_close_timeout=_PLANNER_TIMEOUT,
                    retry_policy=_PLANNER_RETRY,
                )
            except ActivityError:
                if not workflow.patched(EXPLAIN_SKIP_PATCH):
                    raise
                # The explanation is advisory: close its step as SKIPPED and go on to the verdict (B1-07).
                explained = await self._call(DETERMINISTIC_SKIP_EXPLAIN, explain_ref, RunSnapshot)
            return True, explained.status if explained.terminal else None
        done: RunSnapshot = await self._call(FINISH, ref, RunSnapshot)
        return True, done.status if done.terminal else None

    # ---------------------------------------------------------------- L2 (TASK-53)
    async def _l2(self, ref: RunRef, snap: RunSnapshot) -> str | None:
        status = snap.status
        if status == "VALIDATING":  # a resume or a retry of an existing action (the proposal path is TASK-26)
            checked: ActionPlan = await self._call(REVALIDATE, ref, ActionPlan)
            return checked.snapshot.status if checked.snapshot.terminal else None
        if status == "AWAITING_APPROVAL":
            plan: ActionPlan = await self._call(CHECK_APPROVAL, ref, ActionPlan)
            if plan.snapshot.terminal:
                return plan.snapshot.status
            if plan.snapshot.status == "AWAITING_APPROVAL":
                await self._wait(POLL_SECONDS, plan.snapshot)  # approval_decision wakes this
                self._boundary = AWAITING_APPROVAL
            return None
        if status in ("EXECUTING", "VERIFYING"):
            return await self._execute(ref)
        if status == "RETRY_WAIT":
            return await self._retry(ref)
        return await self._reconcile(ref)

    async def _execute(self, ref: RunRef) -> str | None:
        plan: ActionPlan = await self._call(NEXT_ACTION, ref, ActionPlan)
        if plan.snapshot.terminal:
            return plan.snapshot.status
        action = plan.action
        if plan.snapshot.status not in ("EXECUTING", "VERIFYING"):
            return None  # the run moved on: read it again
        if action is None or not plan.can_dispatch:
            await self._wait(DISPATCH_PAUSE_SECONDS, plan.snapshot)  # nothing to send now: never spin
            return None
        inp = DispatchInput(
            ref.tenant_id,
            ref.run_id,
            action.action_id,
            action.action_hash,
            action.dependency_vector_hash,
            action.approval_id,
            plan.snapshot.control_revision,
        )
        try:
            out: DispatchOutput = await workflow.execute_activity(
                DISPATCH_ACTIVITY,
                inp,
                result_type=DispatchOutput,
                start_to_close_timeout=_DISPATCH_TIMEOUT,
                retry_policy=_DISPATCH_RETRY,
            )
            record = DispatchRecord(ref.tenant_id, ref.run_id, action.action_id, out.status, out.reason_code)
        except ActivityError as exc:
            # A typed refusal or exhausted retries. The record activity decides from the stored action state,
            # never from a guess that nothing was sent.
            cause = exc.cause
            kind = cause.type if isinstance(cause, ApplicationError) and cause.type else "ACTIVITY_FAILED"
            record = DispatchRecord(ref.tenant_id, ref.run_id, action.action_id, "ERROR", None, kind)
        decision: WaitDecision = await self._call(RECORD_DISPATCH, record, WaitDecision)
        self._boundary = AFTER_RESULT
        if decision.snapshot.terminal:
            return decision.snapshot.status
        if decision.wait_ms > 0:
            await self._wait(decision.wait_ms / 1000.0, decision.snapshot)
        return None

    async def _retry(self, ref: RunRef) -> str | None:
        begun: WaitDecision = await self._call(RETRY_BEGIN, ref, WaitDecision)
        if begun.snapshot.terminal:
            return begun.snapshot.status
        if begun.snapshot.status != "RETRY_WAIT":
            return None
        await self._wait(begun.wait_ms / 1000.0, begun.snapshot)
        self._boundary = RETRY_WAIT
        if self._wake:  # a command or signal arrived: apply it first, the timer restarts afterwards
            return None
        fired: RunSnapshot = await self._call(RETRY_FIRE, ref, RunSnapshot)
        return fired.status if fired.terminal else None

    async def _reconcile(self, ref: RunRef) -> str | None:
        plan: ActionPlan = await self._call(RECONCILE_STATE, ref, ActionPlan)
        if plan.snapshot.terminal:
            return plan.snapshot.status
        if plan.snapshot.status != "NEEDS_RECONCILIATION":
            return None
        action = plan.action
        if action is not None and plan.can_dispatch:
            inp = DispatchInput(
                ref.tenant_id,
                ref.run_id,
                action.action_id,
                action.action_hash,
                action.dependency_vector_hash,
                action.approval_id,
                plan.snapshot.control_revision,
            )
            try:  # reads only: a lookup and a verification, never a write
                out: DispatchOutput = await workflow.execute_activity(
                    RECONCILE_ACTIVITY,
                    inp,
                    result_type=DispatchOutput,
                    start_to_close_timeout=_DISPATCH_TIMEOUT,
                    retry_policy=_RECONCILE_RETRY,
                )
                if out.status in ("VERIFIED_SUCCESS", "VERIFIED_NO_EFFECT", "ALREADY_RESOLVED"):
                    return None  # resolved: run.reconcile_state applies it on the next pass
            except ActivityError:
                pass  # nothing to reconcile yet, or the lookup failed: wait and look again
        await self._wait(RECONCILE_POLL_SECONDS, plan.snapshot)
        self._boundary = AFTER_RESULT
        return None

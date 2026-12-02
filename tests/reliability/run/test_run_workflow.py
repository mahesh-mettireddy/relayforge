"""TASK-33 run workflow core against real PostgreSQL and a real Temporal server (T05, T14).

Oracles come from LLD (STM-R, OBX-I-05, OBX-I-06, DSP-13) and TEST_STRATEGY, not from observed behaviour.
"""
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from fakes import ScriptedPlanner, ScriptedReader, failure, finish
from harness import run_worker, signal_wakeup, start_run, until
from rundb import (
    add_action,
    add_command,
    add_plan,
    budget,
    command_row,
    event_types,
    make_run,
    run_row,
    set_action_status,
    step_states,
)
from temporalio.client import Client

from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.worker.activities.run_commands import apply_pending
from relayforge.worker.activities.run_lifecycle import ReadStepResult, RunActivities
from relayforge.worker.workflows.run import PlanOutcome, RunRef

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


def status(admin: "psycopg.Connection", run: uuid.UUID) -> str:
    return str(run_row(admin, run)["status"])


# ---------------------------------------------------------------- planning outcomes
async def test_model_unavailable_fails_the_run_and_invents_no_plan(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    planner = ScriptedPlanner([failure("MODEL_UNAVAILABLE")])
    async with run_worker(client, db, task_queue, planner):
        handle = await start_run(client, tenant, run, task_queue)
        assert await handle.result() == "FAILED"
    row = run_row(admin, run)
    assert (row["status"], row["status_reason"], row["terminal"]) == ("FAILED", "MODEL_UNAVAILABLE", True)
    assert planner.calls == 1  # not retried: MODEL_UNAVAILABLE is not retryable
    assert step_states(admin, run) == [("PLAN", "FAILED")]  # the only step is the planning step: nothing invented
    assert budget(admin, run, "STEPS")["consumed"] == 1 and budget(admin, run, "STEPS")["reserved"] == 0
    assert budget(admin, run, "MODEL_CALLS")["consumed"] == 0  # no model call row: the reservation is released
    assert budget(admin, run, "MODEL_CALLS")["reserved"] == 0
    assert "run.status_changed" in event_types(admin, run)
    audited = admin.execute("SELECT reason_code FROM audit_events WHERE run_id = %s AND event_type = 'run.failed'", (run,))
    assert [r[0] for r in audited.fetchall()] == ["MODEL_UNAVAILABLE"]


async def test_unknown_planner_outcome_code_fails_closed(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    async with run_worker(client, db, task_queue, ScriptedPlanner([failure("not a code!")])):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert run_row(admin, run)["status_reason"] == "PLANNER_OUTCOME_UNKNOWN"


async def test_read_steps_run_then_the_planner_finishes_the_run(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    add_plan(admin, tenant, run, ["CONTEXT", "READ", "VERIFY"])
    planner, reader = ScriptedPlanner([finish()]), ScriptedReader([ReadStepResult(True, None, 10)])
    async with run_worker(client, db, task_queue, planner, reader):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "COMPLETED"
    assert step_states(admin, run) == [("CONTEXT", "DONE"), ("READ", "DONE"), ("VERIFY", "DONE"), ("PLAN", "DONE")]
    assert len(reader.calls) == 1 and planner.calls == 1
    assert [budget(admin, run, k)["consumed"] for k in ("STEPS", "TOOL_CALLS", "OUTPUT_BYTES")] == [4, 1, 10]
    seqs = [r[0] for r in admin.execute("SELECT sequence FROM run_events WHERE run_id = %s ORDER BY sequence", (run,))]
    assert seqs == list(range(1, len(seqs) + 1))  # a gapless event sequence
    assert run_row(admin, run)["last_event_sequence"] == len(seqs)
    # every transition has a recorded key (STM-G-03)
    keys = {r[0] for r in admin.execute("SELECT event_key FROM transition_keys WHERE aggregate_id = %s", (run,))}
    assert {"workflow_started", "finish_proposed", "all_outcomes_verified"} <= keys


async def test_a_write_step_is_refused_because_the_write_capability_is_unregistered(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, mode="live")
    add_plan(admin, tenant, run, ["READ", "WRITE"])
    planner, reader = ScriptedPlanner([finish()]), ScriptedReader()
    async with run_worker(client, db, task_queue, planner, reader):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert run_row(admin, run)["status_reason"] == "WRITE_NOT_REGISTERED"
    assert step_states(admin, run) == [("READ", "DONE"), ("WRITE", "FAILED")]
    assert len(reader.calls) == 1 and planner.calls == 0  # nothing dispatched, no planner call after the refusal
    assert admin.execute("SELECT count(*) FROM action_proposals WHERE run_id = %s", (run,)).fetchone() == (0,)


async def test_a_read_step_without_an_executor_fails_explicitly(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    add_plan(admin, tenant, run, ["READ"])
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()]), None):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert run_row(admin, run)["status_reason"] == "READ_EXECUTOR_UNAVAILABLE"


async def test_a_failing_read_step_fails_the_run_with_the_adapter_code(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    add_plan(admin, tenant, run, ["READ"])
    reader = ScriptedReader([ReadStepResult(False, "CONNECTOR_TIMEOUT")])
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()]), reader):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert run_row(admin, run)["status_reason"] == "CONNECTOR_TIMEOUT"
    assert step_states(admin, run) == [("READ", "FAILED")]


# ---------------------------------------------------------------- retries and budgets
async def test_context_stale_replans_once_and_then_finishes(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    planner = ScriptedPlanner([failure("CONTEXT_STALE", True), finish()])
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "COMPLETED"
    assert planner.calls == 2
    assert budget(admin, run, "RETRIES")["consumed"] == 1
    assert step_states(admin, run) == [("PLAN", "FAILED"), ("PLAN", "DONE")]


async def test_retryable_failures_stop_when_the_retry_budget_is_consumed(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, limits={"RETRIES": 2})
    planner = ScriptedPlanner([failure("MODEL_TIMEOUT", True)])
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    # two retries are scheduled and consumed. consumed >= limit fails the run at the next boundary (DSP-13, STM-R-09)
    assert planner.calls == 2
    assert run_row(admin, run)["status_reason"] == "BUDGET_EXHAUSTED"
    retries = budget(admin, run, "RETRIES")
    assert (retries["consumed"], retries["reserved"]) == (2, 0)


async def test_wall_time_budget_is_consumed_by_elapsed_time(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, limits={"WALL_TIME_MS": 1})
    planner = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert planner.calls == 0 and run_row(admin, run)["status_reason"] == "BUDGET_EXHAUSTED"
    assert budget(admin, run, "WALL_TIME_MS")["consumed"] >= 1


async def test_a_retry_that_cannot_be_reserved_ends_the_run(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, limits={"RETRIES": 0})
    planner = ScriptedPlanner([failure("MODEL_TIMEOUT", True)])
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert planner.calls == 1 and run_row(admin, run)["status_reason"] == "BUDGET_EXHAUSTED"


async def test_unknown_token_usage_settles_at_the_reserved_amount_never_zero(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    planner = ScriptedPlanner(
        [failure("MODEL_UNAVAILABLE", usage={"input": None, "output": None, "reserved": 77})],
        admin_dsn=db.dsn["rf_admin"], tenant=tenant,
    )
    async with run_worker(client, db, task_queue, planner):
        await (await start_run(client, tenant, run, task_queue)).result()
    tokens = budget(admin, run, "TOKENS")
    assert (tokens["consumed"], tokens["unknown"]) == (77, 77)
    assert budget(admin, run, "MODEL_CALLS")["consumed"] == 1


async def test_actual_token_usage_is_charged_and_an_exhausted_budget_stops_the_next_call(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, limits={"TOKENS": 50})
    planner = ScriptedPlanner(
        [failure("CONTEXT_STALE", True, usage={"input": 30, "output": 30})], admin_dsn=db.dsn["rf_admin"], tenant=tenant
    )
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert planner.calls == 1  # consumed 60 >= limit 50: stopped at the next boundary, no second model call
    assert run_row(admin, run)["status_reason"] == "BUDGET_EXHAUSTED"
    tokens = budget(admin, run, "TOKENS")
    assert (tokens["consumed"], tokens["unknown"]) == (60, 0)
    overrun = admin.execute("SELECT overrun FROM run_budgets WHERE run_id = %s AND kind = 'TOKENS'", (run,)).fetchone()
    assert overrun == (10,)  # the overrun is recorded, not hidden (DSP-13)


async def test_a_refused_reservation_fails_the_run_and_leaves_nothing_reserved(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, limits={"MODEL_CALLS": 0})
    planner = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert planner.calls == 0
    assert run_row(admin, run)["status_reason"] == "BUDGET_EXHAUSTED"
    assert budget(admin, run, "STEPS")["reserved"] == 0  # the STEPS reservation made first was rolled back


async def test_a_missing_budget_row_refuses_the_reservation(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    admin.execute("DELETE FROM run_budgets WHERE run_id = %s AND kind = 'MODEL_CALLS'", (run,))
    planner = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "FAILED"
    assert planner.calls == 0 and run_row(admin, run)["status_reason"] == "BUDGET_EXHAUSTED"


async def test_the_run_deadline_expires_the_run(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, deadline_at="2000-01-01T00:00:00Z")
    planner = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "EXPIRED"
    assert run_row(admin, run)["status_reason"] == "RUN_DEADLINE" and planner.calls == 0  # STM-R-34


# ---------------------------------------------------------------- pause, resume, cancel at safe boundaries (T14)
async def test_pause_applies_only_after_the_in_flight_attempt_result_and_resume_continues(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    import asyncio

    run = make_run(admin, tenant)
    gate = asyncio.Event()
    planner = ScriptedPlanner([failure("MODEL_TIMEOUT", True), finish()], hold=gate)
    async with run_worker(client, db, task_queue, planner):
        handle = await start_run(client, tenant, run, task_queue)
        await asyncio.wait_for(planner.entered.wait(), 30)
        pause = add_command(admin, tenant, run, "PAUSE")
        await signal_wakeup(handle)
        await asyncio.sleep(1.0)
        # T14 (1): the command is committed, and it stays pending while the attempt is in flight (OBX-I-06)
        assert command_row(admin, pause) == ("PERSISTED", None)
        assert status(admin, run) == "PLANNING"
        gate.set()  # the attempt result is recorded, then the boundary applies the command
        await until(lambda: status(admin, run) == "PAUSED")
        assert command_row(admin, pause) == ("APPLIED", None)
        calls_at_pause = planner.calls
        row = run_row(admin, run)
        assert row["pause_requested"] is True and row["applied_command_seq"] == 1
        await asyncio.sleep(1.5)
        assert planner.calls == calls_at_pause  # T14 (2): nothing new starts while PAUSED
        resume = add_command(admin, tenant, run, "RESUME", expected_revision=row["control_revision"])
        await signal_wakeup(handle)
        assert await handle.result() == "COMPLETED"
    assert command_row(admin, resume) == ("APPLIED", None)
    final = run_row(admin, run)
    assert final["pause_requested"] is False and final["applied_command_seq"] == 2


async def test_cancel_while_an_attempt_is_in_flight_settles_to_cancelled(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    import asyncio

    run = make_run(admin, tenant)
    gate = asyncio.Event()
    planner = ScriptedPlanner([failure("MODEL_TIMEOUT", True), finish()], hold=gate)
    async with run_worker(client, db, task_queue, planner):
        handle = await start_run(client, tenant, run, task_queue)
        await asyncio.wait_for(planner.entered.wait(), 30)
        cancel = add_command(admin, tenant, run, "CANCEL")
        await signal_wakeup(handle)
        gate.set()
        assert await handle.result() == "CANCELLED"
    assert command_row(admin, cancel) == ("APPLIED", None)
    row = run_row(admin, run)
    assert row["status"] == "CANCELLED" and row["cancel"] is True and row["terminal"] is True
    assert planner.calls == 1  # no second planner call after the cancel applied
    types = event_types(admin, run)
    assert types.count("run.status_changed") >= 3 and "command.applied" in types


async def test_pause_then_cancel_from_paused(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, status="PAUSED", pause_requested=True)
    pause_again = add_command(admin, tenant, run, "PAUSE")
    cancel = add_command(admin, tenant, run, "CANCEL")
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()])):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "CANCELLED"
    assert command_row(admin, pause_again) == ("APPLIED", None)  # an idempotent no-op on a paused run
    assert command_row(admin, cancel) == ("APPLIED", None)
    assert run_row(admin, run)["applied_command_seq"] == 2


async def test_stale_expected_revision_is_rejected_and_the_run_stays_paused(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    import asyncio

    run = make_run(admin, tenant, status="PAUSED", pause_requested=True, control_revision=5)
    stale = add_command(admin, tenant, run, "RESUME", expected_revision=4)
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()])):
        handle = await start_run(client, tenant, run, task_queue)
        await until(lambda: command_row(admin, stale)[0] == "REJECTED")
        assert command_row(admin, stale) == ("REJECTED", "STALE_REVISION")  # T14 (7)
        assert status(admin, run) == "PAUSED" and run_row(admin, run)["applied_command_seq"] == 1
        good = add_command(admin, tenant, run, "RESUME", expected_revision=5)
        await signal_wakeup(handle)
        assert await asyncio.wait_for(handle.result(), 30) == "COMPLETED"
    assert command_row(admin, good) == ("APPLIED", None)


async def test_commands_apply_in_sequence_and_unsupported_ones_are_rejected_with_a_reason(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, status="PAUSED", pause_requested=True)
    revise = add_command(admin, tenant, run, "REVISE_GOAL", expected_revision=1)
    resume = add_command(admin, tenant, run, "RESUME", expected_revision=1)
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()])):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "COMPLETED"
    assert command_row(admin, revise) == ("REJECTED", "UNSUPPORTED_COMMAND")
    assert command_row(admin, resume) == ("APPLIED", None)
    assert run_row(admin, run)["applied_command_seq"] == 2


async def test_adjust_budget_respects_the_ceiling_and_revoke_marks_the_revocation_applied(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant, status="PAUSED", pause_requested=True, limits={"STEPS": 100})  # ceiling 200
    ok = add_command(admin, tenant, run, "ADJUST_BUDGET", expected_revision=1, payload={"kind": "STEPS", "limit": "150"})
    high = add_command(admin, tenant, run, "ADJUST_BUDGET", expected_revision=1, payload={"kind": "STEPS", "limit": "999"})
    bad = add_command(admin, tenant, run, "ADJUST_BUDGET", expected_revision=1, payload={"kind": "NOPE", "limit": "1"})
    revoke = add_command(admin, tenant, run, "REVOKE_CAPABILITY", payload={"capability_id": str(tenant.write_cap)})
    missing = add_command(admin, tenant, run, "REVOKE_CAPABILITY", payload={"capability_id": str(uuid.uuid4())})
    admin.execute(
        "INSERT INTO run_capability_revocations (tenant_id, run_id, capability_id, command_id, revoked_by, reason) "
        "VALUES (%s, %s, %s, %s, %s, 'test')", (tenant.tenant, run, tenant.write_cap, revoke, tenant.maker))
    with psycopg.connect(db.dsn["rf_worker"]) as conn, tenant_transaction(conn, tenant.tenant):
        result = apply_pending(conn, tenant.tenant, run, "PAUSED")
    assert (result.applied, result.rejected) == (2, 3)
    assert command_row(admin, ok) == ("APPLIED", None)
    assert command_row(admin, high) == ("REJECTED", "BUDGET_OUT_OF_RANGE")
    assert command_row(admin, bad) == ("REJECTED", "INVALID_PAYLOAD")
    assert command_row(admin, revoke) == ("APPLIED", None)
    assert command_row(admin, missing) == ("REJECTED", "REVOCATION_NOT_FOUND")
    assert budget(admin, run, "STEPS")["limit"] == 150
    applied_at = admin.execute("SELECT applied_at FROM run_capability_revocations WHERE run_id = %s", (run,)).fetchone()
    assert applied_at is not None and applied_at[0] is not None


# ---------------------------------------------------------------- safe boundary with an effect in flight (OBX-I-05, A2-03)
def _worker_apply(db: SimpleNamespace, t: SimpleNamespace, run: uuid.UUID, boundary: str = "BEFORE_STEP"):  # type: ignore[no-untyped-def]
    with psycopg.connect(db.dsn["rf_worker"]) as conn, tenant_transaction(conn, t.tenant):
        return apply_pending(conn, t.tenant, run, boundary)


def _inflight_run(admin: "psycopg.Connection", t: SimpleNamespace, action_status: str) -> tuple[uuid.UUID, uuid.UUID]:
    run = make_run(admin, t, status="PLANNING", mode="live")
    step = add_plan(admin, t, run, ["READ"])[0]
    return run, add_action(admin, t, run, step, action_status)


async def test_pause_is_deferred_while_an_action_is_dispatching_and_applies_after_its_result(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run, action = _inflight_run(admin, tenant, "DISPATCHING")
    pause = add_command(admin, tenant, run, "PAUSE")
    first = _worker_apply(db, tenant, run)
    assert (first.applied, first.deferred) == (0, 1)
    assert command_row(admin, pause) == ("PERSISTED", None) and status(admin, run) == "PLANNING"
    set_action_status(admin, action, "VERIFIED_SUCCESS")  # the DSP-08 result is recorded
    second = _worker_apply(db, tenant, run, "AFTER_RESULT")
    assert second.applied == 1 and second.snapshot.status == "PAUSING"
    assert command_row(admin, pause) == ("APPLIED", None)


async def test_pausing_never_becomes_paused_over_an_unknown_outcome(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run, action = _inflight_run(admin, tenant, "OUTCOME_UNKNOWN")
    add_command(admin, tenant, run, "PAUSE")
    assert _worker_apply(db, tenant, run).snapshot.status == "PAUSING"
    acts = RunActivities(db.dsn["rf_worker"])
    snap = await acts.settle_pause(RunRef(str(tenant.tenant), str(run)))
    assert snap.status == "NEEDS_RECONCILIATION"  # STM-R-28, T14 (4): the unresolved action stays visible
    assert admin.execute("SELECT status FROM action_proposals WHERE id = %s", (action,)).fetchone() == ("OUTCOME_UNKNOWN",)


async def test_pausing_waits_for_an_in_flight_result_before_it_pauses(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run, action = _inflight_run(admin, tenant, "VERIFIED_SUCCESS")
    add_command(admin, tenant, run, "PAUSE")
    assert _worker_apply(db, tenant, run).snapshot.status == "PAUSING"
    admin.execute("UPDATE action_proposals SET status = 'DISPATCHING', resolution_basis = NULL WHERE id = %s", (action,))
    acts = RunActivities(db.dsn["rf_worker"])
    ref = RunRef(str(tenant.tenant), str(run))
    assert (await acts.settle_pause(ref)).status == "PAUSING"
    set_action_status(admin, action, "VERIFIED_SUCCESS")
    assert (await acts.settle_pause(ref)).status == "PAUSED"


async def test_cancel_with_an_unknown_outcome_goes_to_reconciliation_not_cancelled(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run, _ = _inflight_run(admin, tenant, "OUTCOME_UNKNOWN")
    add_command(admin, tenant, run, "CANCEL")
    assert _worker_apply(db, tenant, run).snapshot.status == "CANCEL_REQUESTED"
    snap = await RunActivities(db.dsn["rf_worker"]).settle_cancel(RunRef(str(tenant.tenant), str(run)))
    assert snap.status == "NEEDS_RECONCILIATION" and snap.terminal is False  # STM-R-31, T14 (5)


async def test_a_command_behind_the_applied_sequence_is_rejected_as_a_sequence_regression(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run = make_run(admin, tenant, status="PLANNING", applied_command_seq=5, command_seq_next=6)
    late = add_command(admin, tenant, run, "PAUSE", seq=3)
    result = _worker_apply(db, tenant, run)
    assert (result.applied, result.rejected) == (0, 1)
    assert command_row(admin, late) == ("REJECTED", "SEQUENCE_REGRESSION")
    assert run_row(admin, run)["applied_command_seq"] == 5  # never moves backwards


async def test_a_gap_in_the_sequence_stops_the_batch(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run = make_run(admin, tenant, status="PLANNING")
    ahead = add_command(admin, tenant, run, "PAUSE", seq=2)  # sequence 1 is missing
    result = _worker_apply(db, tenant, run)
    assert (result.applied, result.rejected, result.deferred) == (0, 0, 0)
    assert command_row(admin, ahead) == ("PERSISTED", None)


# ---------------------------------------------------------------- idempotence and tenancy (STM-G-03, INV-18)
async def test_applying_twice_changes_nothing_the_second_time(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run = make_run(admin, tenant, status="PLANNING")
    add_command(admin, tenant, run, "PAUSE")
    first = _worker_apply(db, tenant, run)
    events = event_types(admin, run)
    again = _worker_apply(db, tenant, run)
    assert first.applied == 1 and again.applied == 0
    assert event_types(admin, run) == events and again.snapshot.control_revision == first.snapshot.control_revision


async def test_a_retried_plan_completion_settles_budgets_once(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    run = make_run(admin, tenant)
    acts = RunActivities(db.dsn["rf_worker"])
    ref = RunRef(str(tenant.tenant), str(run))
    await acts.start(ref)
    begin = await acts.begin_plan(ref)
    again = await acts.begin_plan(ref)
    assert begin.step_id is not None and again.step_id == begin.step_id  # a retry reuses the step
    assert budget(admin, run, "STEPS")["reserved"] == 1
    out = PlanOutcome(ref.tenant_id, ref.run_id, begin.step_id, "MODEL_UNAVAILABLE")
    first = await acts.complete_plan(out)
    second = await acts.complete_plan(out)
    assert first.snapshot.status == second.snapshot.status == "FAILED"
    steps = budget(admin, run, "STEPS")
    assert (steps["consumed"], steps["reserved"]) == (1, 0)
    assert event_types(admin, run).count("run.status_changed") == 2  # QUEUED to PLANNING, PLANNING to FAILED


async def test_another_tenants_run_is_not_visible_to_the_activities(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    from dbseed import seed_tenant  # type: ignore[import-not-found]

    with psycopg.connect(db.dsn["rf_admin"]) as c:
        other = seed_tenant(c, "x")
        c.commit()
    run = make_run(admin, tenant)
    acts = RunActivities(db.dsn["rf_worker"])
    with pytest.raises(LookupError):
        await acts.start(RunRef(str(other.tenant), str(run)))
    assert status(admin, run) == "QUEUED"

"""T05 worker termination, resume and replay for the run workflow, on real PostgreSQL and a real Temporal server.

TEST_STRATEGY T05 oracles checked here: (1) the run ID, workflow ID, run revision and pending state are identical
before and after the kill, (2) the run reaches the expected terminal state, (3) no already-verified step is run
again, (4) replay of recorded histories passes and a deliberately non-deterministic change makes replay fail,
(5) Temporal history holds IDs and bounded codes only.
"""
import asyncio
import base64
import json
import os
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from fakes import ScriptedPlanner, ScriptedReader, failure, finish
from harness import run_worker, signal_wakeup, start_run, until
from mutated import ReorderedRunWorkflow
from rundb import add_command, add_plan, budget, make_run, run_row, step_states, workflow_id
from temporalio.client import Client, WorkflowFailureError, WorkflowHistory
from temporalio.worker import Replayer
from temporalio.workflow import NondeterminismError

from relayforge.worker.activities.run_lifecycle import ReadStepResult, RunActivities, run_activity_functions
from relayforge.worker.workflows.run import RunWorkflow

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "histories"
UPDATE = os.environ.get("RF_UPDATE_HISTORIES") == "1"


def status(admin: "psycopg.Connection", run: object) -> str:
    return str(run_row(admin, run)["status"])  # type: ignore[arg-type]


async def test_kill_while_paused_then_resume_on_a_new_worker(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    gate = asyncio.Event()
    planner = ScriptedPlanner([failure("MODEL_TIMEOUT", True), finish()], hold=gate)
    async with run_worker(client, db, task_queue, planner):
        handle = await start_run(client, tenant, run, task_queue)
        await asyncio.wait_for(planner.entered.wait(), 30)
        add_command(admin, tenant, run, "PAUSE")
        await signal_wakeup(handle)
        gate.set()
        await until(lambda: status(admin, run) == "PAUSED")
    # the worker is gone while the run is PAUSED: the same run state is still in PostgreSQL
    before = run_row(admin, run)
    assert before["status"] == "PAUSED"
    resume = add_command(admin, tenant, run, "RESUME", expected_revision=before["control_revision"])
    await signal_wakeup(handle)  # delivered to a workflow with no worker: it waits in Temporal
    assert run_row(admin, run) == before  # nothing moved without a worker
    planner2 = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner2):
        assert await handle.result() == "COMPLETED"
    assert planner2.calls == 1
    after = run_row(admin, run)
    assert after["applied_command_seq"] == 2 and after["status"] == "COMPLETED"
    seqs = [r[0] for r in admin.execute("SELECT sequence FROM run_events WHERE run_id = %s ORDER BY sequence", (run,))]
    assert seqs == list(range(1, len(seqs) + 1))
    state = admin.execute("SELECT state FROM commands WHERE command_id = %s", (resume,)).fetchone()
    assert state == ("APPLIED",)
    assert handle.id == workflow_id(tenant, run)  # the same workflow execution lineage


async def test_kill_mid_planner_activity_resumes_without_a_second_plan_step_or_budget_charge(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    planner1 = ScriptedPlanner([finish()], hold=asyncio.Event())  # never released: the attempt dies with the worker
    async with run_worker(client, db, task_queue, planner1):
        handle = await start_run(client, tenant, run, task_queue)
        await asyncio.wait_for(planner1.entered.wait(), 30)
        mid = run_row(admin, run)
        steps_mid = step_states(admin, run)
    assert steps_mid == [("PLAN", "ACTIVE")] and mid["status"] == "PLANNING"
    assert budget(admin, run, "STEPS")["reserved"] == 1
    planner2 = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner2):
        assert await asyncio.wait_for(handle.result(), 60) == "COMPLETED"
    assert step_states(admin, run) == [("PLAN", "DONE")]  # the attempt reused the same step
    steps = budget(admin, run, "STEPS")
    assert (steps["consumed"], steps["reserved"]) == (1, 0)  # reserved once, settled once
    assert budget(admin, run, "MODEL_CALLS")["reserved"] == 0


async def test_kill_mid_read_step_reruns_the_read_but_charges_the_step_once(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    add_plan(admin, tenant, run, ["READ"])
    reader1 = ScriptedReader(hold=asyncio.Event())
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()]), reader1):
        handle = await start_run(client, tenant, run, task_queue)
        await asyncio.wait_for(reader1.entered.wait(), 30)
        assert step_states(admin, run) == [("READ", "ACTIVE")]
    reader2 = ScriptedReader([ReadStepResult(True, None, 5)])
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()]), reader2):
        assert await asyncio.wait_for(handle.result(), 60) == "COMPLETED"
    assert len(reader2.calls) == 1  # a read has no side effect, so the retry is safe
    assert step_states(admin, run) == [("READ", "DONE"), ("PLAN", "DONE")]
    assert budget(admin, run, "TOOL_CALLS")["consumed"] == 1 and budget(admin, run, "TOOL_CALLS")["reserved"] == 0


async def test_a_verified_step_is_not_run_again_after_a_restart(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    add_plan(admin, tenant, run, ["READ", "READ"])
    reader1 = ScriptedReader([ReadStepResult(True, None, 1)])
    gate = asyncio.Event()
    planner1 = ScriptedPlanner([finish()], hold=gate)  # the planner is reached after both reads
    async with run_worker(client, db, task_queue, planner1, reader1):
        handle = await start_run(client, tenant, run, task_queue)
        await asyncio.wait_for(planner1.entered.wait(), 30)
        assert len(reader1.calls) == 2
    reader2 = ScriptedReader()
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()]), reader2):
        assert await asyncio.wait_for(handle.result(), 60) == "COMPLETED"
    assert reader2.calls == []  # both DONE steps stay done
    assert budget(admin, run, "TOOL_CALLS")["consumed"] == 2


async def test_a_lost_signal_is_recovered_by_the_persisted_command_on_the_next_boundary(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    planner = ScriptedPlanner([failure("MODEL_TIMEOUT", True), failure("MODEL_TIMEOUT", True), finish()])
    add_command(admin, tenant, run, "CANCEL")  # committed before the workflow starts, and never signalled
    async with run_worker(client, db, task_queue, planner):
        assert await (await start_run(client, tenant, run, task_queue)).result() == "CANCELLED"
    assert planner.calls == 0  # the command applied at the first boundary, before any planning


# ---------------------------------------------------------------- replay (REC-W-07)
async def _capture(client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace,
                   task_queue: str, kind: str) -> WorkflowHistory:
    """Run a scenario to completion and return its recorded history."""
    run = make_run(admin, tenant)
    if kind == "read_steps":
        add_plan(admin, tenant, run, ["CONTEXT", "READ", "VERIFY"])
        planner, reader = ScriptedPlanner([finish()]), ScriptedReader()
        async with run_worker(client, db, task_queue, planner, reader):
            handle = await start_run(client, tenant, run, task_queue)
            assert await handle.result() == "COMPLETED"
    else:
        planner = ScriptedPlanner([failure("MODEL_TIMEOUT", True), finish()], hold=asyncio.Event())
        async with run_worker(client, db, task_queue, planner):
            handle = await start_run(client, tenant, run, task_queue)
            await asyncio.wait_for(planner.entered.wait(), 30)
            add_command(admin, tenant, run, "PAUSE")
            await signal_wakeup(handle)
            assert planner.hold is not None
            planner.hold.set()
            await until(lambda: status(admin, run) == "PAUSED")
            resume = add_command(admin, tenant, run, "RESUME", expected_revision=run_row(admin, run)["control_revision"])
            assert resume
            await signal_wakeup(handle)
            assert await handle.result() == "COMPLETED"
    return await handle.fetch_history()


def _load(path: Path) -> WorkflowHistory:
    """The workflow checks the OBX-03 ID equation, so a replay needs the original workflow ID. It is derived from
    the recorded start input (tenant and run IDs), the same way the relay derives it."""
    assert path.exists(), f"missing {path}: regenerate with RF_UPDATE_HISTORIES=1"  # a missing file is a failure
    text = path.read_text(encoding="utf-8")
    started = json.loads(text)["events"][0]["workflowExecutionStartedEventAttributes"]
    arg = json.loads(base64.b64decode(started["input"]["payloads"][0]["data"]))
    return WorkflowHistory.from_json(f"rf-run-{arg['tenant_id']}-{arg['run_id']}", text)


def _sanitized(history: WorkflowHistory) -> str:
    text = json.dumps(history.to_json_dict(), indent=1, sort_keys=True)
    assert "password" not in text.lower() and "secret" not in text.lower()
    return text


@pytest.mark.parametrize("kind", ["read_steps", "pause_resume"])
async def test_recorded_histories_replay_against_the_current_workflow_code(
    kind: str, client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace,
    task_queue: str
) -> None:
    history = await _capture(client, db, admin, tenant, task_queue, kind)
    await Replayer(workflows=[RunWorkflow]).replay_workflow(history)
    # T05 (5): the history carries IDs, codes and counters, never goal text or other business data
    text = _sanitized(history)
    assert "synthetic goal" not in text and tenant.marker not in text
    path = FIXTURES / f"run_{kind}.json"
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")


@pytest.mark.parametrize("kind", ["read_steps", "pause_resume", "deterministic"])
async def test_committed_histories_still_replay(kind: str) -> None:
    """`run_deterministic.json` is recorded by the journey test (ADR-29) with RF_UPDATE_HISTORIES=1. The other two
    were recorded before the deterministic patch marker existed, so they prove the old path replays."""
    await Replayer(workflows=[RunWorkflow]).replay_workflow(_load(FIXTURES / f"run_{kind}.json"))


async def test_a_non_deterministic_change_fails_replay() -> None:
    history = _load(FIXTURES / "run_read_steps.json")
    with pytest.raises(NondeterminismError):
        await Replayer(workflows=[ReorderedRunWorkflow]).replay_workflow(history)


async def test_a_workflow_started_with_a_mismatched_id_fails_without_touching_the_database(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str
) -> None:
    run = make_run(admin, tenant)
    async with run_worker(client, db, task_queue, ScriptedPlanner([finish()])):
        handle = await client.start_workflow(
            "RunWorkflow", {"tenant_id": str(tenant.tenant), "run_id": str(run)},
            id=f"rf-run-{tenant.tenant}-not-the-run", task_queue=task_queue,
        )
        with pytest.raises(WorkflowFailureError) as failed:
            await handle.result()
        assert "WORKFLOW_ID_MISMATCH" in str(failed.value.cause)
    assert status(admin, run) == "QUEUED"  # REC-W-09: the ID equation holds or nothing happens


async def test_the_registered_workflow_and_activity_names_are_the_documented_ones(
    db: SimpleNamespace,
) -> None:
    acts = RunActivities(db.dsn["rf_worker"])
    names = {fn.__temporal_activity_definition.name for fn in run_activity_functions(acts)}  # type: ignore[attr-defined]
    assert names == {
        "run.start", "run.apply_pending_commands", "run.enforce_limits", "run.settle_pause", "run.settle_cancel",
        "run.next_step", "run.execute_step", "run.begin_plan", "run.complete_plan", "run.finish",
        # L2 (TASK-53): database state changes only, none of them sends a write
        "run.check_approval", "run.revalidate", "run.next_action", "run.record_action_result", "run.retry_begin",
        "run.retry_fire", "run.reconcile_state",
    }

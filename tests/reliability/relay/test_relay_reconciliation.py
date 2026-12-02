"""T15 reconciliation: orphan runs, unapplied commands and the Temporal Schedule (REC-06, OBX-11).

The reconciler runs as rf_worker inside real Temporal activities against real PostgreSQL.
"""
import asyncio
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from helpers import (
    add_command,
    add_outbox,
    command_state,
    make_run,
    queue,
    run_workflow_id,
)
from psycopg import errors
from stubs import RunWorkflowStub
from temporalio.client import Client
from temporalio.testing import ActivityEnvironment
from temporalio.worker import Replayer

from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig, recovery_workflow_id
from relayforge.worker.schedule import ensure_reconciliation_schedule, reconciliation_schedule
from relayforge.worker.workflows.reconciliation import (
    RECONCILIATION_SCHEDULE_ID,
    ReconciliationWorkflow,
    RunRecoveryWorkflow,
    SweepInput,
)

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture()
def acts(db: Any, client: Client, task_queue: str) -> ReconcileActivities:
    cfg = ReconcileConfig(task_queue=task_queue, recheck_seconds=3600.0, resignal_age_seconds=0.0)
    return ReconcileActivities(db.dsn["rf_worker"], client, cfg)


async def sweep(acts: ReconcileActivities, batch: int = 10) -> Any:
    return await ActivityEnvironment().run(acts.sweep, batch)


def queue_row(admin: Any, qid: Any) -> tuple[bool, int]:
    done, attempts = admin.execute("SELECT done_at IS NOT NULL, attempts FROM reconcile_queue WHERE id = %s", (qid,)).fetchone()
    return done, attempts


async def test_queued_run_without_an_outbox_row_gets_one_and_is_then_resolved(admin, tenant, acts, db, client, task_queue):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "QUEUED")
    qid = queue(admin, tenant, "RUN_START", run, run)
    assert (await sweep(acts)).processed == 1
    rows = admin.execute("SELECT kind, state, workflow_id FROM outbox WHERE run_id = %s", (run,)).fetchall()
    assert rows == [("START_RUN", "PENDING", run_workflow_id(tenant, run))]
    assert queue_row(admin, qid) == (False, 1)  # still watched until the start is delivered
    admin.execute("UPDATE reconcile_queue SET due_at = now() WHERE id = %s", (qid,))
    await sweep(acts)
    assert admin.execute("SELECT count(*) FROM outbox WHERE run_id = %s", (run,)).fetchone() == (1,)  # idempotent
    with psycopg.connect(db.dsn["rf_relay"]) as rc:  # the relay delivers what the reconciler ensured
        stats = await OutboxRelay(TemporalGateway(client), RelayConfig("r", task_queue)).run_once(rc)
    assert stats.delivered == 1
    admin.execute("UPDATE reconcile_queue SET due_at = now() WHERE id = %s", (qid,))
    await sweep(acts)
    assert queue_row(admin, qid)[0] is True
    audits = admin.execute("SELECT count(*) FROM audit_events WHERE run_id = %s AND event_type = 'RECONCILER_OUTBOX_ENSURED'", (run,)).fetchone()
    assert audits == (1,)  # audit only when the job changed state


async def test_command_on_a_terminal_run_is_rejected_without_resurrecting_the_run(admin, tenant, acts):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "CANCELLED")
    row, _ = add_command(admin, tenant, run, 1, "DELIVERED")
    qid = queue(admin, tenant, "COMMAND_UNAPPLIED", row, run)
    await sweep(acts)
    assert command_state(admin, row) == "REJECTED"
    assert admin.execute("SELECT reject_reason_code FROM commands WHERE id = %s", (row,)).fetchone() == ("RUN_TERMINAL",)
    assert admin.execute("SELECT status FROM runs WHERE id = %s", (run,)).fetchone() == ("CANCELLED",)
    assert queue_row(admin, qid)[0] is True
    await sweep(acts)  # a second sweep changes nothing
    assert admin.execute("SELECT count(*) FROM audit_events WHERE run_id = %s AND event_type = 'COMMAND_REJECTED'", (run,)).fetchone() == (1,)


async def test_delivered_but_unapplied_command_is_resignalled_once(admin, tenant, acts):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "EXECUTING")
    row, cid = add_command(admin, tenant, run, 1, "DELIVERED")
    qid = queue(admin, tenant, "COMMAND_UNAPPLIED", row, run)
    await sweep(acts)
    signals = admin.execute("SELECT kind, state, command_id, payload FROM outbox WHERE run_id = %s", (run,)).fetchall()
    assert [(k, s, c) for k, s, c, _ in signals] == [("SIGNAL_COMMAND", "PENDING", cid)]
    assert signals[0][3] == {"watermark": 1}
    admin.execute("UPDATE reconcile_queue SET due_at = now() WHERE id = %s", (qid,))
    await sweep(acts)
    assert admin.execute("SELECT count(*) FROM outbox WHERE run_id = %s", (run,)).fetchone() == (1,)  # no signal storm
    assert command_state(admin, row) == "DELIVERED" and queue_row(admin, qid)[0] is False


async def test_persisted_command_without_any_outbox_row_gets_a_signal(admin, tenant, acts):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "EXECUTING")
    row, cid = add_command(admin, tenant, run, 1, "PERSISTED")
    queue(admin, tenant, "COMMAND_UNAPPLIED", row, run)
    await sweep(acts)
    assert admin.execute("SELECT command_id FROM outbox WHERE run_id = %s", (run,)).fetchall() == [(cid,)]


async def test_orphan_run_gets_a_recovery_workflow_and_fails_when_no_effect_is_unresolved(admin, tenant, acts, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "EXECUTING")
    oid = add_outbox(admin, tenant, run, "START_RUN")
    admin.execute("UPDATE outbox SET state = 'DELIVERED', delivered_at = now() WHERE id = %s", (oid,))
    qid = queue(admin, tenant, "RUN_LIVENESS", run, run)  # the run workflow was delivered but does not exist
    await sweep(acts)
    recovery = client.get_workflow_handle(recovery_workflow_id(tenant.tenant, run, 1))
    assert await recovery.result() == "FAILED"
    assert admin.execute("SELECT status, status_reason, terminal_at IS NOT NULL FROM runs WHERE id = %s", (run,)).fetchone() == (
        "FAILED", "WORKFLOW_LOST", True)
    assert queue_row(admin, qid)[0] is True
    # the closed run workflow ID is never reused by the recovery
    assert recovery.id != run_workflow_id(tenant, run) and recovery.id.startswith("recon:")


async def test_orphan_run_with_an_unresolved_effect_needs_reconciliation(admin, tenant, acts, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "VERIFYING", unresolved_effect_count=1)
    oid = add_outbox(admin, tenant, run, "START_RUN")
    admin.execute("UPDATE outbox SET state = 'DELIVERED', delivered_at = now() WHERE id = %s", (oid,))
    queue(admin, tenant, "RUN_LIVENESS", run, run)
    await sweep(acts)
    result = await client.get_workflow_handle(recovery_workflow_id(tenant.tenant, run, 1)).result()
    assert result == "NEEDS_RECONCILIATION"
    assert admin.execute("SELECT status, terminal_at IS NULL FROM runs WHERE id = %s", (run,)).fetchone() == (
        "NEEDS_RECONCILIATION", True)


async def test_live_run_workflow_is_left_alone(admin, tenant, acts, client, task_queue, worker):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "EXECUTING")
    oid = add_outbox(admin, tenant, run, "START_RUN")
    admin.execute("UPDATE outbox SET state = 'DELIVERED', delivered_at = now() WHERE id = %s", (oid,))
    handle = await client.start_workflow(RunWorkflowStub.run, {"tenant_id": "x"}, id=run_workflow_id(tenant, run), task_queue=task_queue)
    qid = queue(admin, tenant, "RUN_LIVENESS", run, run)
    await sweep(acts)
    assert admin.execute("SELECT status FROM runs WHERE id = %s", (run,)).fetchone() == ("EXECUTING",)
    assert queue_row(admin, qid) == (False, 1)
    await handle.signal(RunWorkflowStub.finish)


async def test_a_recovery_that_already_ran_is_not_started_twice(admin, tenant, acts, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "VERIFYING", unresolved_effect_count=1)
    oid = add_outbox(admin, tenant, run, "START_RUN")
    admin.execute("UPDATE outbox SET state = 'DELIVERED', delivered_at = now() WHERE id = %s", (oid,))
    qid = queue(admin, tenant, "RUN_LIVENESS", run, run)
    await sweep(acts)
    first = await client.get_workflow_handle(recovery_workflow_id(tenant.tenant, run, 1)).describe()
    # simulate a crash between the start and the queue update: the item is due again with the same attempt number
    admin.execute("UPDATE reconcile_queue SET done_at = NULL, attempts = 0, due_at = now() WHERE id = %s", (qid,))
    await sweep(acts)
    again = await client.get_workflow_handle(recovery_workflow_id(tenant.tenant, run, 1)).describe()
    assert again.run_id == first.run_id and queue_row(admin, qid)[0] is True


async def test_reconciler_cannot_read_other_tenants_business_rows_through_its_queue_access(db, admin, tenant):  # type: ignore[no-untyped-def]
    queue(admin, tenant, "RUN_START", make_run(admin, tenant), None)
    with psycopg.connect(db.dsn["rf_worker"]) as c:
        assert c.execute("SELECT count(*) FROM reconcile_queue").fetchone() == (1,)  # IDs and due times, any tenant
        assert c.execute("SELECT count(*) FROM runs").fetchone() == (0,)  # no tenant set: no business row
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute("INSERT INTO outbox (tenant_id, id, kind, workflow_id, state, run_id) VALUES (gen_random_uuid(), gen_random_uuid(), 'START_RUN', 'x', 'PENDING', NULL)")


async def test_schedule_is_idempotent_skips_overlap_and_runs_bounded_batches(admin, tenant, db, client, task_queue, worker):  # type: ignore[no-untyped-def]
    runs = [make_run(admin, tenant, "QUEUED") for _ in range(5)]
    for r in runs:
        queue(admin, tenant, "RUN_START", r, r)
    sweep = SweepInput(batch_size=2, max_batches=2)
    await ensure_reconciliation_schedule(client, task_queue, timedelta(hours=1), sweep)
    await ensure_reconciliation_schedule(client, task_queue, timedelta(hours=1), sweep)  # second call is a no-op
    handle = client.get_schedule_handle(RECONCILIATION_SCHEDULE_ID)
    desc = await handle.describe()
    assert desc.schedule.policy.overlap.name == "SKIP"
    await handle.trigger()
    outbox_count = 0
    for _ in range(100):
        outbox_count = admin.execute("SELECT count(*) FROM outbox WHERE kind = 'START_RUN'").fetchone()[0]
        if outbox_count >= 4:
            break
        await asyncio.sleep(0.2)
    await asyncio.sleep(1)
    assert outbox_count == 4  # two batches of two: bounded, the fifth item waits for the next tick
    await handle.delete()


async def test_reconciliation_history_replays_against_current_workflow_code(admin, tenant, acts, client, task_queue, worker):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "QUEUED")
    queue(admin, tenant, "RUN_START", run, run)
    handle = await client.start_workflow(ReconciliationWorkflow.run, SweepInput(batch_size=5, max_batches=3),
                                         id=f"recon-replay-{run}", task_queue=task_queue)
    result = await handle.result()
    assert result.processed >= 1 and result.batches <= 3
    history = await handle.fetch_history()
    await Replayer(workflows=[ReconciliationWorkflow, RunRecoveryWorkflow]).replay_workflow(history)


async def test_schedule_definition_skips_overlap(task_queue):  # type: ignore[no-untyped-def]
    sched = reconciliation_schedule(task_queue, timedelta(minutes=1), SweepInput())
    assert sched.policy is not None and sched.policy.overlap.name == "SKIP"

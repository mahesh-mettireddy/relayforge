"""TASK-53: run workflow L2 (approval wait, dispatch states, reconciliation paths) against real PostgreSQL, a real
Temporal dev server and the real example ticket service. The dispatch activities are registered on a private test
worker only: the write capability stays unregistered in production (ADR-22).
"""
import asyncio
import base64
import json
import os
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from dsp_support import (
    FaultyAdapter,
    FixedPolicy,
    Scenario,
    TicketAdapter,
    action_status,
    add_command,
    count,
    decide_approval,
    make_scenario,
    run_status,
    store,
)
from temporalio import activity
from temporalio.client import Client, WorkflowHandle, WorkflowHistory
from temporalio.worker import Replayer, Worker

from relayforge.application.dispatch import DispatchExecutor
from relayforge.infrastructure.dispatch.recovery import enter_recovery_mode
from relayforge.worker.activities.deterministic import (
    DeterministicActivities,
    deterministic_activity_functions,
)
from relayforge.worker.activities.dispatch import DispatchActivities, dispatch_activity_functions
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.workflows.run import RunWorkflow

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "histories"
UPDATE = os.environ.get("RF_UPDATE_HISTORIES") == "1"


class FinishPlanner:
    """Stands in for the planner activity: the only success outcome the run understands is PROPOSAL_FINISH."""

    def __init__(self) -> None:
        self.calls = 0

    @activity.defn(name="planner.plan_next")
    async def plan_next(self, inp: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return {"outcome": "PROPOSAL_FINISH"}


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


@asynccontextmanager
async def run_worker(
    client: Client, db: SimpleNamespace, adapter: Any, writer: Any = None, *, write_path: bool = True,
    register_dispatch: bool = True, boundary: Any = None,
) -> AsyncIterator[SimpleNamespace]:
    queue = "l2-" + uuid.uuid4().hex[:8]
    planner = FinishPlanner()
    ex = DispatchExecutor(store(db), writer or adapter, FixedPolicy(), worker_id="w-l2", adapter_timeout=2.0, claim_margin=2.0,
                          verifier=adapter, reconciler=adapter, boundary=boundary)
    acts = [*run_activity_functions(RunActivities(db.dsn["rf_worker"], None, write_path=write_path)), planner.plan_next,
            *deterministic_activity_functions(DeterministicActivities(db.dsn["rf_worker"]))]
    if register_dispatch:
        acts += dispatch_activity_functions(DispatchActivities(ex))
    async with Worker(client, task_queue=queue, workflows=[RunWorkflow], activities=acts):
        yield SimpleNamespace(queue=queue, planner=planner)


async def start(client: Client, sc: Scenario, queue: str) -> WorkflowHandle[Any, Any]:
    return await client.start_workflow(
        "RunWorkflow", {"tenant_id": str(sc.t.tenant), "run_id": str(sc.run)},
        id=f"rf-run-{sc.t.tenant}-{sc.run}", task_queue=queue)


async def until(predicate: Callable[[], bool], limit: float = 40.0) -> None:
    end = asyncio.get_running_loop().time() + limit
    while asyncio.get_running_loop().time() < end:
        if predicate():
            return
        await asyncio.sleep(0.1)
    raise AssertionError("condition not reached in time")


async def dispatch_attempts(handle: WorkflowHandle[Any, Any], name: str) -> int:
    n = 0
    async for e in handle.fetch_history_events():
        if e.HasField("activity_task_scheduled_event_attributes"):
            n += e.activity_task_scheduled_event_attributes.activity_type.name == name
    return n


async def finished(handle: WorkflowHandle[Any, Any], admin: "psycopg.Connection", sc: Scenario, limit: float = 90.0) -> str:
    """The workflow result, or a failure that names the stored state instead of hanging the suite."""
    try:
        return str(await asyncio.wait_for(handle.result(), limit))
    except TimeoutError:
        events = [r[0] + ":" + str(r[1]) for r in admin.execute(
            "SELECT type, data->>'to' FROM run_events WHERE run_id = %s ORDER BY sequence", (sc.run,))]
        raise AssertionError(f"run did not finish: {run_status(admin, sc)} action={action_status(admin, sc)} {events}") from None


def scenario(admin: "psycopg.Connection", tenant: SimpleNamespace, **kw: Any) -> Scenario:
    return make_scenario(admin, tenant, **kw)


# ---------------------------------------------------------------- the happy path and replay
async def test_an_approved_action_is_dispatched_verified_and_the_run_completes(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant)
    async with run_worker(client, db, adapter) as w:
        handle = await start(client, sc, w.queue)
        assert await finished(handle, admin, sc) == "COMPLETED"
        assert await dispatch_attempts(handle, "dispatch.action") >= 1
        assert await dispatch_attempts(handle, "dispatch.reconcile") == 0
        assert w.planner.calls == 1
    assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1
    assert action_status(admin, sc) == "VERIFIED_SUCCESS"
    assert [r[0] for r in admin.execute("SELECT state FROM steps WHERE run_id = %s AND kind = 'WRITE'", (sc.run,))] == ["DONE"]
    assert run_status(admin, sc)[:2] == ("COMPLETED", "COMPLETED")
    history = await handle.fetch_history()
    await Replayer(workflows=[RunWorkflow]).replay_workflow(history)
    text = json.dumps(history.to_json_dict(), indent=1, sort_keys=True)
    assert "password" not in text.lower() and "secret" not in text.lower() and sc.args["title"] not in text
    path = FIXTURES / "run_l2_write_path.json"
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")


async def test_the_committed_l2_history_still_replays() -> None:
    path = FIXTURES / "run_l2_write_path.json"
    assert path.exists(), f"missing {path}: regenerate with RF_UPDATE_HISTORIES=1"
    text = path.read_text(encoding="utf-8")
    started = json.loads(text)["events"][0]["workflowExecutionStartedEventAttributes"]
    arg = json.loads(base64.b64decode(started["input"]["payloads"][0]["data"]))
    await Replayer(workflows=[RunWorkflow]).replay_workflow(
        WorkflowHistory.from_json(f"rf-run-{arg['tenant_id']}-{arg['run_id']}", text))


# ---------------------------------------------------------------- approval
async def test_the_run_waits_for_the_approval_decision_signal_and_then_executes(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant, status="AWAITING_APPROVAL", run_status="AWAITING_APPROVAL", approval_status="PENDING")
    async with run_worker(client, db, adapter) as w:
        handle = await start(client, sc, w.queue)
        await asyncio.sleep(2.0)
        assert run_status(admin, sc)[0] == "AWAITING_APPROVAL" and adapter.sent == []  # nothing is sent unapproved
        decide_approval(admin, sc, "APPROVE", tenant.checker)
        await handle.signal("approval_decision", {"tenant_id": None, "run_id": None, "watermark": 1})
        assert await finished(handle, admin, sc) == "COMPLETED"
    assert adapter.sent == [sc.key]


async def test_a_rejected_approval_denies_the_run_and_sends_nothing(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant, status="AWAITING_APPROVAL", run_status="AWAITING_APPROVAL", approval_status="PENDING")
    async with run_worker(client, db, adapter) as w:
        handle = await start(client, sc, w.queue)
        await asyncio.sleep(1.0)
        decide_approval(admin, sc, "REJECT", tenant.checker)
        await handle.signal("approval_decision", {"tenant_id": None, "run_id": None, "watermark": 1})
        assert await finished(handle, admin, sc) == "DENIED"
    assert run_status(admin, sc)[:2] == ("DENIED", "APPROVAL_REJECTED")
    assert action_status(admin, sc) == "DENIED" and adapter.sent == []


async def test_pause_at_the_approval_boundary_then_resume_returns_to_the_approval_wait(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant, status="AWAITING_APPROVAL", run_status="AWAITING_APPROVAL", approval_status="PENDING")
    async with run_worker(client, db, adapter) as w:
        handle = await start(client, sc, w.queue)
        add_command(admin, sc, "PAUSE")
        await handle.signal("command_wakeup", {"tenant_id": None, "run_id": None, "watermark": 1})
        await until(lambda: run_status(admin, sc)[0] == "PAUSED")
        add_command(admin, sc, "RESUME", run_status(admin, sc)[2])
        await handle.signal("command_wakeup", {"tenant_id": None, "run_id": None, "watermark": 2})
        await until(lambda: run_status(admin, sc)[0] == "AWAITING_APPROVAL")  # VALIDATING found the pending approval
        assert adapter.sent == []
        decide_approval(admin, sc, "APPROVE", tenant.checker)
        await handle.signal("approval_decision", {"tenant_id": None, "run_id": None, "watermark": 3})
        assert await finished(handle, admin, sc) == "COMPLETED"
    assert adapter.sent == [sc.key]


# ---------------------------------------------------------------- uncertain outcomes
async def test_a_lost_response_is_reconciled_by_lookup_and_the_write_is_never_sent_again(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant)
    lost = FaultyAdapter(adapter, "after_send")  # the ticket is created, the response never arrives
    async with run_worker(client, db, adapter, lost) as w:
        handle = await start(client, sc, w.queue)
        assert await finished(handle, admin, sc) == "COMPLETED"
        assert await dispatch_attempts(handle, "dispatch.action") == 1  # an uncertain outcome is returned, not retried
        assert await dispatch_attempts(handle, "dispatch.reconcile") >= 1
    assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1
    assert action_status(admin, sc) == "VERIFIED_SUCCESS"
    assert [r[0] for r in admin.execute("SELECT status FROM runs WHERE id = %s", (sc.run,))] == ["COMPLETED"]


async def test_without_a_trustworthy_lookup_the_run_waits_and_a_manual_attestation_never_completes_it(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant, reconcile_support="NONE")
    lost = FaultyAdapter(adapter, "after_send")
    async with run_worker(client, db, adapter, lost) as w:
        handle = await start(client, sc, w.queue)
        await until(lambda: run_status(admin, sc)[0] == "NEEDS_RECONCILIATION")
        await asyncio.sleep(1.5)
        assert run_status(admin, sc)[0] == "NEEDS_RECONCILIATION"  # waiting, not re-sent, not failed
        assert await dispatch_attempts(handle, "dispatch.action") == 1
        rid = uuid.uuid4()
        admin.execute(
            "INSERT INTO reconciliations (tenant_id, id, action_id, run_id, request_no, resolution, state, reason, "
            "evidence_refs, requested_by, request_hash) VALUES (%s, %s, %s, %s, 1, 'CONFIRM_SUCCESS', 'PERSISTED', "
            "'checked the ticket system by hand', '[\"ticket:1\"]', %s, %s)",
            (sc.t.tenant, rid, sc.action, sc.run, tenant.checker, os.urandom(32)))
        res = await DispatchExecutor(store(db), lost, FixedPolicy(), worker_id="op").apply_resolution(sc.ref, rid)
        assert res.applied
        await handle.signal("reconciliation_requested", {"tenant_id": None, "run_id": None, "watermark": 1})
        # the attestation moved the run to VERIFYING, the planner finishes, and `finish` refuses to complete it (D-A23)
        assert await finished(handle, admin, sc) == "FAILED"
    assert run_status(admin, sc)[:2] == ("FAILED", "MANUAL_ATTESTATION_NOT_COMPLETABLE")
    assert adapter.sent == [sc.key]  # the attestation never called the target


async def test_cancel_while_the_outcome_is_unknown_waits_for_reconciliation_then_cancels(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant, reconcile_support="NONE")
    lost = FaultyAdapter(adapter, "after_send")
    async with run_worker(client, db, adapter, lost) as w:
        handle = await start(client, sc, w.queue)
        await until(lambda: run_status(admin, sc)[0] == "NEEDS_RECONCILIATION")
        add_command(admin, sc, "CANCEL")
        await handle.signal("command_wakeup", {"tenant_id": None, "run_id": None, "watermark": 1})
        await asyncio.sleep(1.5)
        assert run_status(admin, sc)[0] in ("NEEDS_RECONCILIATION", "CANCEL_REQUESTED")  # no claim of cancellation
        assert action_status(admin, sc) == "OUTCOME_UNKNOWN"
        admin.execute(
            "INSERT INTO reconciliations (tenant_id, id, action_id, run_id, request_no, resolution, state, reason, "
            "evidence_refs, requested_by, request_hash) VALUES (%s, %s, %s, %s, 1, 'CONFIRM_NO_EFFECT', 'PERSISTED', "
            "'checked the ticket system by hand', '[\"ticket:none\"]', %s, %s)",
            (sc.t.tenant, (rid := uuid.uuid4()), sc.action, sc.run, tenant.checker, os.urandom(32)))
        await DispatchExecutor(store(db), lost, FixedPolicy(), worker_id="op").apply_resolution(sc.ref, rid)
        await handle.signal("reconciliation_requested", {"tenant_id": None, "run_id": None, "watermark": 2})
        assert await finished(handle, admin, sc) == "CANCELLED"
    assert adapter.sent == [sc.key]


# ---------------------------------------------------------------- retry and recovery mode
async def test_a_send_that_never_left_is_retried_after_a_backoff_within_the_retry_budget(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant)
    flaky = FaultyAdapter(adapter, "never_connect")  # NOT_SENT: proven that nothing left
    async with run_worker(client, db, adapter, flaky) as w:
        handle = await start(client, sc, w.queue)
        await until(lambda: run_status(admin, sc)[0] == "RETRY_WAIT")
        flaky.fault = None  # the target is reachable again
        assert await finished(handle, admin, sc) == "COMPLETED"
    assert flaky.calls == 2 and adapter.sent == [sc.key]
    retries = admin.execute(
        "SELECT consumed FROM run_budgets WHERE run_id = %s AND kind = 'RETRIES'", (sc.run,)).fetchone()
    assert retries is not None and int(retries[0]) == 1


async def test_reconcile_only_mode_claims_nothing_and_a_cancel_still_ends_the_run(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant)
    enter_recovery_mode(admin, tenant_id=None, entered_by="operator-a", backup_id="b1", reason="restore drill")
    async with run_worker(client, db, adapter) as w:
        handle = await start(client, sc, w.queue)
        await asyncio.sleep(3.0)
        assert run_status(admin, sc)[0] == "EXECUTING" and adapter.sent == []
        assert count(admin, "action_intents", sc) == 0 and count(admin, "action_attempts", sc) == 0
        add_command(admin, sc, "CANCEL")
        await handle.signal("command_wakeup", {"tenant_id": None, "run_id": None, "watermark": 1})
        assert await finished(handle, admin, sc) == "CANCELLED"
    assert adapter.sent == []


# ---------------------------------------------------------------- the production default
async def test_without_the_write_path_a_run_that_reaches_a_write_action_fails_closed(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = scenario(admin, tenant)
    async with run_worker(client, db, adapter, write_path=False, register_dispatch=False) as w:
        handle = await start(client, sc, w.queue)
        assert await finished(handle, admin, sc) == "FAILED"
        assert await dispatch_attempts(handle, "dispatch.action") == 0
    assert run_status(admin, sc)[:2] == ("FAILED", "WRITE_NOT_REGISTERED")
    assert adapter.sent == [] and count(admin, "action_intents", sc) == 0

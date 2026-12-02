"""T12 with real Temporal: duplicate activity delivery, retry after a failure that happened after the send, and typed
refusals that are not retried. The activities are registered on a private test worker only (ADR-22)."""
import asyncio
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import FaultyAdapter, FixedPolicy, TicketAdapter, action_status, count, make_scenario, store
from dsp_workflow import DispatchProbe, ReconcileProbe
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.worker import Worker

from relayforge.application.dispatch import DispatchExecutor
from relayforge.infrastructure.dispatch.recovery import enter_recovery_mode
from relayforge.worker.activities.dispatch import (
    DispatchActivities,
    DispatchInput,
    DispatchOutput,
    dispatch_activity_functions,
)

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


def input_for(sc) -> DispatchInput:  # type: ignore[no-untyped-def]
    return DispatchInput(str(sc.t.tenant), str(sc.run), str(sc.action), sc.expected.action_hash.hex(),
                         sc.expected.dependency_vector_hash.hex(), str(sc.approval), 1)


def worker(client: Client, db: SimpleNamespace, adapter, queue: str, *, boundary=None, name: str = "w1") -> Worker:  # type: ignore[no-untyped-def]
    ex = DispatchExecutor(store(db), adapter, FixedPolicy(), worker_id=name, adapter_timeout=0.4, claim_margin=0.4,
                          verifier=adapter, reconciler=adapter, boundary=boundary)
    return Worker(client, task_queue=queue, workflows=[DispatchProbe, ReconcileProbe],
                  activities=dispatch_activity_functions(DispatchActivities(ex)))


async def test_activity_retry_after_a_failure_following_the_send_never_sends_again(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant)
    adapter = TicketAdapter(tickets.base, tickets.read, tickets.write)
    failures = {"left": 1}

    async def boundary(name: str) -> None:
        if name == "after_send" and failures["left"]:
            failures["left"] -= 1
            raise RuntimeError("worker lost after the send")  # Temporal retries the activity: a second delivery

    queue = "dsp-" + uuid.uuid4().hex[:8]
    async with worker(client, db, adapter, queue, boundary=boundary):
        out = await client.execute_workflow("DispatchProbe", input_for(sc), id=f"dsp-{sc.action}", task_queue=queue,
                                            result_type=DispatchOutput)
        assert out.status == "NEEDS_RECONCILIATION"  # the redelivery found a claim without receipt: never re-sent
        assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1
        rec = await client.execute_workflow("ReconcileProbe", input_for(sc), id=f"rec-{sc.action}", task_queue=queue,
                                            result_type=DispatchOutput)
        assert rec.status == "VERIFIED_SUCCESS"
    assert action_status(admin, sc) == "VERIFIED_SUCCESS" and count(admin, "action_attempts", sc) == 1


async def test_two_workflows_delivering_the_same_action_send_once(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant)
    adapter = TicketAdapter(tickets.base, tickets.read, tickets.write)
    queue = "dsp-" + uuid.uuid4().hex[:8]
    async with worker(client, db, adapter, queue):
        outs = await asyncio.gather(*[
            client.execute_workflow("DispatchProbe", input_for(sc), id=f"dup-{i}-{sc.action}", task_queue=queue,
                                    result_type=DispatchOutput) for i in range(4)])
    statuses = sorted(o.status for o in outs)
    assert statuses.count("VERIFIED_SUCCESS") == 1, statuses
    assert set(statuses) <= {"VERIFIED_SUCCESS", "ALREADY_RESOLVED"}, statuses  # losers retried until it was resolved
    assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1
    assert count(admin, "action_attempts", sc) == 1


async def test_recovery_mode_refusal_is_typed_and_not_retried_while_reconciliation_continues(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    unknown = make_scenario(admin, tenant)  # an unknown outcome that exists before the mode starts
    sc = make_scenario(admin, tenant)
    adapter = TicketAdapter(tickets.base, tickets.read, tickets.write)
    lost = DispatchExecutor(store(db), FaultyAdapter(adapter, "after_send"), FixedPolicy(), worker_id="w0")
    assert (await lost.dispatch(unknown.ref, unknown.expected)).status.value == "NEEDS_RECONCILIATION"
    enter_recovery_mode(admin, tenant_id=None, entered_by="operator-a", backup_id="b", reason="restore")
    queue = "dsp-" + uuid.uuid4().hex[:8]
    async with worker(client, db, adapter, queue):
        with pytest.raises(WorkflowFailureError) as err:
            await client.execute_workflow("DispatchProbe", input_for(sc), id=f"rm-{sc.action}", task_queue=queue)
        cause = err.value.cause
        assert isinstance(cause, ActivityError) and isinstance(cause.cause, ApplicationError)
        assert cause.cause.type == "RECOVERY_MODE_ACTIVE" and cause.cause.non_retryable
        handle = client.get_workflow_handle(f"rm-{sc.action}")
        attempts = [e async for e in handle.fetch_history_events() if e.HasField("activity_task_started_event_attributes")]
        assert len(attempts) == 1  # refused once, not retried
        rec = await client.execute_workflow("ReconcileProbe", input_for(unknown), id=f"rmr-{unknown.action}",
                                            task_queue=queue, result_type=DispatchOutput)
        assert rec.status == "VERIFIED_SUCCESS"  # reconciliation reads continue
    assert action_status(admin, unknown) == "VERIFIED_SUCCESS"
    assert adapter.sent == [unknown.key] and count(admin, "action_intents", sc) == 0

"""TASK-53, TASK-39: the relay's START_RECONCILIATION kind starts the real ActionReconciliationWorkflow, which runs
the real reconcile activity against PostgreSQL and the example ticket service. Reads and verification only: no
workflow or activity here can send a write, and the activities are the reconcile set (`dispatch.action` is absent)."""
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import (
    FaultyAdapter,
    TicketAdapter,
    action_status,
    audit_types,
    executor,
    make_scenario,
    reservation,
    row,
)
from temporalio.client import Client
from temporalio.worker import Worker
from test_reconciliation import request, unknown_action

from relayforge.application.dispatch import DispatchStatus
from relayforge.infrastructure.outbox.relay import START_KINDS
from relayforge.worker.activities.dispatch import DispatchActivities, reconcile_activity_functions
from relayforge.worker.workflows.action_reconciliation import (
    ActionReconciliationResult,
    ActionReconciliationWorkflow,
)

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


def relay_args(sc, ref=None):  # type: ignore[no-untyped-def]
    """Exactly what `OutboxRelay._send_args` sends for a START_RECONCILIATION row."""
    args = {"tenant_id": str(sc.t.tenant), "run_id": str(sc.run), "subject_type": "ACTION", "subject_id": str(sc.action)}
    if ref is not None:
        args["ref_id"] = str(ref)
    return args


def worker(client: Client, db: SimpleNamespace, adapter, queue: str) -> Worker:  # type: ignore[no-untyped-def]
    ex = executor(db, adapter, verifier=adapter, reconciler=adapter)
    return Worker(client, task_queue=queue, workflows=[ActionReconciliationWorkflow],
                  activities=reconcile_activity_functions(DispatchActivities(ex)))


async def test_the_relay_kind_names_the_workflow_type() -> None:
    assert START_KINDS["START_RECONCILIATION"] == "ActionReconciliationWorkflow"


async def test_a_lost_response_is_found_and_verified_without_a_second_send(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    first = await executor(db, FaultyAdapter(adapter, "after_send")).dispatch(sc.ref, sc.expected)
    assert first.status is DispatchStatus.NEEDS_RECONCILIATION and action_status(admin, sc) == "OUTCOME_UNKNOWN"
    queue = "rec-" + uuid.uuid4().hex[:8]
    async with worker(client, db, adapter, queue):
        result = await client.execute_workflow(
            START_KINDS["START_RECONCILIATION"], relay_args(sc), id=f"recon:{sc.t.tenant}:{sc.action}:1",
            task_queue=queue, result_type=ActionReconciliationResult)
    assert (result.action_id, result.status) == (str(sc.action), "VERIFIED_SUCCESS")
    assert action_status(admin, sc) == "VERIFIED_SUCCESS"
    assert len(adapter.tickets_for(sc.args["reference"])) == 1  # the target holds the one original effect
    assert adapter.sent == [sc.key]  # this process sent once, the workflow never sent


async def test_an_operator_attestation_request_is_applied_by_the_workflow_and_audited(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)  # no trustworthy lookup
    rid = request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker)
    queue = "rec-" + uuid.uuid4().hex[:8]
    async with worker(client, db, adapter, queue):
        result = await client.execute_workflow(
            START_KINDS["START_RECONCILIATION"], relay_args(sc, rid), id=f"recon:{sc.t.tenant}:{sc.action}:2",
            task_queue=queue, result_type=ActionReconciliationResult)
    assert result.status == "VERIFIED_NO_EFFECT"
    assert row(admin, "SELECT state, resolution_basis FROM reconciliations WHERE id = %s", rid) == (
        "APPLIED", "MANUAL_ATTESTATION")
    assert reservation(admin, sc)[0] == "RELEASED"  # type: ignore[index]
    assert "reconciliation.resolved" in audit_types(admin, sc)
    assert adapter.sent == [sc.key]


async def test_a_rejected_attestation_leaves_the_outcome_unknown(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    rid = request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker, evidence=[])  # no evidence: REC-03 refuses
    queue = "rec-" + uuid.uuid4().hex[:8]
    async with worker(client, db, adapter, queue):
        result = await client.execute_workflow(
            START_KINDS["START_RECONCILIATION"], relay_args(sc, rid), id=f"recon:{sc.t.tenant}:{sc.action}:3",
            task_queue=queue, result_type=ActionReconciliationResult)
    assert result.status == "OUTCOME_UNKNOWN"
    assert row(admin, "SELECT state, reject_reason_code FROM reconciliations WHERE id = %s", rid) == (
        "REJECTED", "EVIDENCE_REQUIRED")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"


async def test_a_start_without_a_run_is_a_typed_failure_and_runs_no_activity(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    from temporalio.client import WorkflowFailureError  # noqa: PLC0415

    sc = make_scenario(admin, tenant)
    args = relay_args(sc)
    del args["run_id"]
    queue = "rec-" + uuid.uuid4().hex[:8]
    async with worker(client, db, adapter, queue):
        with pytest.raises(WorkflowFailureError):
            await client.execute_workflow(START_KINDS["START_RECONCILIATION"], args, id=f"recon:{sc.action}:bad",
                                          task_queue=queue)
    assert action_status(admin, sc) == "AUTHORIZED"

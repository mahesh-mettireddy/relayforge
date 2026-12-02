"""T15 outbox and command delivery faults against real PostgreSQL and a real Temporal server.

Oracles (TEST_STRATEGY T15): (1) a duplicate send is applied once, (3) outbox and command acknowledgements are
separate, (5) no in-memory dedupe across restart. Crashes are injected around the gateway in test code only.
"""
import uuid
from collections.abc import Mapping
from typing import Any

import psycopg
import pytest
from helpers import (
    add_command,
    add_outbox,
    command_state,
    expire_lease,
    make_run,
    outbox_row,
    run_workflow_id,
)
from psycopg import errors
from stubs import RunWorkflowStub
from temporalio.client import Client

from relayforge.infrastructure.outbox.gateway import SendOutcome, TemporalGateway, WorkflowGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


class SimulatedCrash(BaseException):
    """Stands in for a process kill. BaseException so the relay's retry handling cannot absorb it."""


class CrashingGateway:
    """Wraps a real gateway. Fault hooks live here, in test code only."""

    def __init__(self, inner: WorkflowGateway, *, before: bool = False, after: bool = False) -> None:
        self.inner, self.before, self.after = inner, before, after
        self.sent = 0

    async def start(self, workflow_id: str, workflow_type: str, argument: Mapping[str, Any], task_queue: str) -> SendOutcome:
        if self.before:
            raise SimulatedCrash
        out = await self.inner.start(workflow_id, workflow_type, argument, task_queue)
        self.sent += 1
        if self.after:
            raise SimulatedCrash
        return out

    async def signal(self, workflow_id: str, signal_name: str, argument: Mapping[str, Any]) -> SendOutcome:
        if self.before:
            raise SimulatedCrash
        out = await self.inner.signal(workflow_id, signal_name, argument)
        self.sent += 1
        if self.after:
            raise SimulatedCrash
        return out


class FailingGateway:
    def __init__(self, fail_workflow_ids: set[str], inner: WorkflowGateway) -> None:
        self.fail, self.inner = fail_workflow_ids, inner

    async def start(self, workflow_id: str, workflow_type: str, argument: Mapping[str, Any], task_queue: str) -> SendOutcome:
        if workflow_id in self.fail:
            raise ConnectionError("temporal unavailable")
        return await self.inner.start(workflow_id, workflow_type, argument, task_queue)

    async def signal(self, workflow_id: str, signal_name: str, argument: Mapping[str, Any]) -> SendOutcome:
        return await self.inner.signal(workflow_id, signal_name, argument)


@pytest.fixture()
def gw(client: Client, worker: Any) -> TemporalGateway:
    return TemporalGateway(client)


@pytest.fixture()
def cfg(task_queue: str) -> RelayConfig:
    return RelayConfig(owner="relay-test", task_queue=task_queue, batch_size=50, alert_attempts=3)


@pytest.fixture()
def relay_conn(db: Any):  # type: ignore[no-untyped-def]
    with psycopg.connect(db.dsn["rf_relay"]) as c:
        yield c


async def test_start_is_delivered_once_and_the_row_is_acknowledged(admin, tenant, relay_conn, gw, cfg, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant)
    oid = add_outbox(admin, tenant, run, "START_RUN")
    stats = await OutboxRelay(gw, cfg).run_once(relay_conn)
    assert stats.delivered == 1
    row = outbox_row(admin, oid)
    assert (row["state"], row["delivery_note"], row["lease_owner"]) == ("DELIVERED", None, None)
    desc = await client.get_workflow_handle(run_workflow_id(tenant, run)).describe()
    assert desc.status is not None and desc.status.name == "RUNNING"
    again = await OutboxRelay(gw, cfg).run_once(relay_conn)  # a delivered row is never sent again
    assert again.claimed == 0


async def test_crash_before_send_loses_nothing(admin, tenant, relay_conn, gw, cfg, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant)
    oid = add_outbox(admin, tenant, run, "START_RUN")
    with pytest.raises(SimulatedCrash):
        await OutboxRelay(CrashingGateway(gw, before=True), cfg).run_once(relay_conn)
    relay_conn.rollback()
    assert outbox_row(admin, oid)["state"] == "CLAIMED"  # the lease holds the row until it expires
    assert (await OutboxRelay(gw, cfg).run_once(relay_conn)).claimed == 0  # a live lease is respected
    expire_lease(admin, oid)
    assert (await OutboxRelay(gw, cfg).run_once(relay_conn)).delivered == 1  # OBX-07 a
    row = outbox_row(admin, oid)
    assert (row["state"], row["claim_generation"]) == ("DELIVERED", 2)
    await client.get_workflow_handle(run_workflow_id(tenant, run)).describe()


async def test_crash_after_send_before_ack_does_not_start_twice(admin, tenant, relay_conn, gw, cfg, client, db):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant)
    oid = add_outbox(admin, tenant, run, "START_RUN")
    handle = client.get_workflow_handle(run_workflow_id(tenant, run))
    crashing = CrashingGateway(gw, after=True)
    with pytest.raises(SimulatedCrash):
        await OutboxRelay(crashing, cfg).run_once(relay_conn)
    relay_conn.rollback()
    first_run_id = (await handle.describe()).run_id
    assert crashing.sent == 1 and outbox_row(admin, oid)["state"] == "CLAIMED"
    expire_lease(admin, oid)
    # a new relay process, no memory of the first send (T15 oracle 5)
    fresh_relay_conn = psycopg.connect(db.dsn["rf_relay"])
    try:
        assert (await OutboxRelay(gw, cfg).run_once(fresh_relay_conn)).delivered == 1  # OBX-07 b
    finally:
        fresh_relay_conn.close()
    assert outbox_row(admin, oid)["state"] == "DELIVERED"
    assert (await handle.describe()).run_id == first_run_id  # USE_EXISTING: the same execution, no second start


async def test_duplicate_signal_is_delivered_but_the_command_exists_once(admin, tenant, relay_conn, gw, cfg, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "EXECUTING")
    await client.start_workflow(RunWorkflowStub.run, {"tenant_id": str(tenant.tenant)}, id=run_workflow_id(tenant, run),
                                task_queue=cfg.task_queue)
    cmd_row, cmd_id = add_command(admin, tenant, run, seq=1)
    oid = add_outbox(admin, tenant, run, "SIGNAL_COMMAND", command_id=cmd_id)
    with pytest.raises(SimulatedCrash):
        await OutboxRelay(CrashingGateway(gw, after=True), cfg).run_once(relay_conn)
    relay_conn.rollback()
    assert command_state(admin, cmd_row) == "PERSISTED"  # the application acknowledgement did not happen
    expire_lease(admin, oid)
    await OutboxRelay(gw, cfg).run_once(relay_conn)
    assert command_state(admin, cmd_row) == "DELIVERED"  # delivery acknowledged, separately from APPLIED
    assert admin.execute("SELECT count(*) FROM commands WHERE tenant_id = %s AND run_id = %s AND command_id = %s",
                         (tenant.tenant, run, cmd_id)).fetchone() == (1,)
    handle = client.get_workflow_handle(run_workflow_id(tenant, run))
    assert await handle.query(RunWorkflowStub.wakeups) == 2  # the wake-up arrived twice; the inbox absorbs it
    with pytest.raises(errors.UniqueViolation):  # the same command ID cannot be accepted again
        add_command_with_id(admin, tenant, run, cmd_id)


def add_command_with_id(admin, t, run, cmd_id):  # type: ignore[no-untyped-def]
    import os
    admin.execute(
        "INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, request_hash, "
        "requested_by) VALUES (%s, %s, %s, %s, 99, 'PAUSE', 'PERSISTED', %s, %s)",
        (t.tenant, uuid.uuid4(), run, cmd_id, os.urandom(32), t.maker),
    )


async def test_stale_relay_cannot_acknowledge_a_row_it_no_longer_owns(admin, tenant, relay_conn, gw, cfg, db):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant)
    oid = add_outbox(admin, tenant, run, "START_RUN")
    relay_a = OutboxRelay(gw, cfg)
    stale = relay_a.claim(relay_conn)
    assert [r.id for r in stale] == [oid]
    expire_lease(admin, oid)
    with psycopg.connect(db.dsn["rf_relay"]) as conn_b:
        assert (await OutboxRelay(gw, cfg).run_once(conn_b)).delivered == 1
    assert relay_a.acknowledge(relay_conn, stale[0], SendOutcome.SENT) is False
    row = outbox_row(admin, oid)
    assert (row["state"], row["claim_generation"]) == ("DELIVERED", 2)


async def test_concurrent_relays_claim_disjoint_rows(admin, tenant, db, gw, cfg):  # type: ignore[no-untyped-def]
    ids = {add_outbox(admin, tenant, make_run(admin, tenant), "START_RUN") for _ in range(6)}
    small = RelayConfig(owner="r1", task_queue=cfg.task_queue, batch_size=3)
    with psycopg.connect(db.dsn["rf_relay"]) as c1, psycopg.connect(db.dsn["rf_relay"]) as c2:
        a = OutboxRelay(gw, small).claim(c1)
        b = OutboxRelay(gw, RelayConfig(owner="r2", task_queue=cfg.task_queue, batch_size=3)).claim(c2)
    assert len(a) == len(b) == 3
    assert {r.id for r in a}.isdisjoint({r.id for r in b}) and {r.id for r in a + b} == ids


async def test_start_for_a_closed_run_is_delivered_and_never_restarts_it(admin, tenant, relay_conn, gw, cfg, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant)
    wid = run_workflow_id(tenant, run)
    handle = await client.start_workflow(RunWorkflowStub.run, {"tenant_id": "x"}, id=wid, task_queue=cfg.task_queue)
    await handle.signal(RunWorkflowStub.finish)
    await handle.result()
    oid = add_outbox(admin, tenant, run, "START_RUN")
    await OutboxRelay(gw, cfg).run_once(relay_conn)
    row = outbox_row(admin, oid)
    assert (row["state"], row["delivery_note"]) == ("DELIVERED", "WORKFLOW_CLOSED")  # OBX-04
    assert (await client.get_workflow_handle(wid).describe()).status.name == "COMPLETED"  # type: ignore[union-attr]


async def test_signal_to_an_absent_workflow_is_delivered_with_a_note(admin, tenant, relay_conn, gw, cfg):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant, "EXECUTING")
    cmd_row, cmd_id = add_command(admin, tenant, run, seq=1)
    oid = add_outbox(admin, tenant, run, "SIGNAL_COMMAND", command_id=cmd_id)
    await OutboxRelay(gw, cfg).run_once(relay_conn)
    row = outbox_row(admin, oid)
    assert (row["state"], row["delivery_note"]) == ("DELIVERED", "WORKFLOW_ABSENT")  # OBX-05
    assert command_state(admin, cmd_row) == "DELIVERED"  # resolution is left to the reconciler


async def test_failing_row_backs_off_alerts_and_never_blocks_a_later_row(admin, tenant, relay_conn, gw, cfg):  # type: ignore[no-untyped-def]
    bad_run, good_run = make_run(admin, tenant), make_run(admin, tenant)
    bad = add_outbox(admin, tenant, bad_run, "START_RUN")
    good = add_outbox(admin, tenant, good_run, "START_RUN")
    relay = OutboxRelay(FailingGateway({run_workflow_id(tenant, bad_run)}, gw), cfg)
    stats = await relay.run_once(relay_conn)
    assert (stats.delivered, stats.failed) == (1, 1)
    assert outbox_row(admin, good)["state"] == "DELIVERED"
    row = outbox_row(admin, bad)
    assert (row["state"], row["attempt"], row["last_error_code"], row["backed_off"]) == ("PENDING", 1, "ConnectionError", True)
    for _ in range(2):  # reach the alert threshold: the row stays PENDING for operator action, never dropped
        admin.execute("UPDATE outbox SET next_attempt_at = now() WHERE id = %s", (bad,))
        stats = await relay.run_once(relay_conn)
    assert stats.alerts == 1 and outbox_row(admin, bad)["state"] == "PENDING"


async def test_start_row_with_a_foreign_workflow_id_is_not_sent(admin, tenant, relay_conn, gw, cfg, client):  # type: ignore[no-untyped-def]
    run = make_run(admin, tenant)
    oid = add_outbox(admin, tenant, run, "START_RUN", workflow_id=f"rf-run-{uuid.uuid4()}-{run}")
    stats = await OutboxRelay(gw, cfg).run_once(relay_conn)
    assert stats.failed == 1
    row = outbox_row(admin, oid)
    assert (row["state"], row["last_error_code"]) == ("PENDING", "WORKFLOW_ID_MISMATCH")


async def test_relay_serves_two_tenants_and_acknowledges_each_inside_its_own_tenant(admin, db, relay_conn, gw, cfg):  # type: ignore[no-untyped-def]
    from dbseed import seed_tenant
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        ta, tb = seed_tenant(c, "x"), seed_tenant(c, "y")
        c.commit()
    admin.execute("DELETE FROM outbox")
    ra, rb = make_run(admin, ta, "EXECUTING"), make_run(admin, tb, "EXECUTING")
    ca_row, ca = add_command(admin, ta, ra, 1)
    cb_row, cb = add_command(admin, tb, rb, 1)
    oa = add_outbox(admin, ta, ra, "SIGNAL_COMMAND", command_id=ca)
    # tenant B's row carries tenant A's command ID: the acknowledgement must not touch A's command
    ob = add_outbox(admin, tb, rb, "SIGNAL_COMMAND", command_id=ca)
    stats = await OutboxRelay(gw, cfg).run_once(relay_conn)
    assert stats.delivered == 2
    assert outbox_row(admin, oa)["state"] == outbox_row(admin, ob)["state"] == "DELIVERED"
    assert command_state(admin, ca_row) == "DELIVERED"
    assert command_state(admin, cb_row) == "PERSISTED"  # B's own command was never named by an outbox row


async def test_relay_connection_cannot_read_business_tables(relay_conn):  # type: ignore[no-untyped-def]
    for table in ("runs", "approvals", "action_proposals", "audit_events"):
        with pytest.raises(errors.InsufficientPrivilege):
            relay_conn.execute(f"SELECT count(*) FROM {table}")  # noqa: S608
        relay_conn.rollback()

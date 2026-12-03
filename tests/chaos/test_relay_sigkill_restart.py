"""Chaos: the outbox relay process is killed with SIGKILL after Temporal accepted the start and before the outbox
row was acknowledged (OBX-07 b, T15). A new relay process with no memory of the first one delivers the row again,
Temporal keeps the existing execution, and the real run workflow completes once.

Oracles: (1) the row stays CLAIMED until its lease expires, (2) the second relay acknowledges it as DELIVERED,
(3) exactly one workflow execution exists for the run, (4) the run completes once with one gap-free event
history, (5) nothing in the relay's database access reaches business rows.
"""
import asyncio
import os
import subprocess
import sys
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from chaosutil import HERE, helper_pythonpath
from fakes import ScriptedPlanner, finish
from harness import run_worker
from psycopg.types.json import Jsonb
from rundb import make_run, run_row, workflow_id
from temporalio.client import Client

from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


def add_start_row(admin: "psycopg.Connection", t: SimpleNamespace, run: object) -> object:
    oid = uuid.uuid4()
    admin.execute(
        "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, state, payload) "
        "VALUES (%s, %s, %s, 'START_RUN', %s, 'PENDING', %s)",
        (t.tenant, oid, run, f"rf-run-{t.tenant}-{run}", Jsonb({"watermark": 1})))
    return oid


def outbox_state(admin: "psycopg.Connection", oid: object) -> tuple[str, int]:
    r = admin.execute("SELECT state, claim_generation FROM outbox WHERE id = %s", (oid,)).fetchone()
    assert r is not None
    return str(r[0]), int(r[1])


def killed_relay(db: SimpleNamespace, target: str, task_queue: str) -> None:
    env = {**os.environ, "RF_CHAOS_TEMPORAL": target, "RF_CHAOS_RELAY_DSN": db.dsn["rf_relay"],
           "RF_CHAOS_QUEUE": task_queue, "PYTHONPATH": helper_pythonpath()}
    proc = subprocess.run([sys.executable, str(HERE / "chaos_relay.py")], env=env, timeout=60,  # noqa: S603
                          capture_output=True, check=False)
    assert proc.returncode == -9, proc.stderr.decode()[-2000:]


async def test_relay_killed_after_send_is_redelivered_by_a_new_relay_and_the_run_completes_once(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str,
    temporal_target: str,
) -> None:
    admin.execute("DELETE FROM outbox WHERE state <> 'DELIVERED'")  # the relay is cross-tenant by design
    run = make_run(admin, tenant)
    oid = add_start_row(admin, tenant, run)
    killed_relay(db, temporal_target, task_queue)
    # (1) the kill came after the send: the execution exists, the row is still claimed by the dead relay
    handle = client.get_workflow_handle(workflow_id(tenant, run))
    first = (await handle.describe()).run_id
    assert outbox_state(admin, oid) == ("CLAIMED", 1)
    cfg = RelayConfig(owner="relay-restarted", task_queue=task_queue, batch_size=50, alert_attempts=3)
    planner = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner):
        with psycopg.connect(db.dsn["rf_relay"]) as conn:
            assert (await OutboxRelay(TemporalGateway(client), cfg).run_once(conn)).claimed == 0  # live lease
            await asyncio.sleep(2.5)  # the dead relay's 2 s lease expires; nothing else frees the row
            stats = await OutboxRelay(TemporalGateway(client), cfg).run_once(conn)
        assert stats.delivered == 1
        assert await asyncio.wait_for(handle.result(), 60) == "COMPLETED"
    assert outbox_state(admin, oid) == ("DELIVERED", 2)  # (2)
    assert (await handle.describe()).run_id == first  # (3) USE_EXISTING: no second execution
    executions = [w async for w in client.list_workflows(f"WorkflowId = '{workflow_id(tenant, run)}'")]
    assert len(executions) == 1
    assert planner.calls == 1 and run_row(admin, run)["status"] == "COMPLETED"  # (4)
    seqs = [r[0] for r in admin.execute("SELECT sequence FROM run_events WHERE run_id = %s ORDER BY sequence", (run,))]
    assert seqs and seqs == list(range(1, len(seqs) + 1))  # one ordered history, nothing replayed twice
    # (5) the relay role holds no business access, even after a crash and restart
    with psycopg.connect(db.dsn["rf_relay"]) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("SELECT goal FROM runs LIMIT 1")

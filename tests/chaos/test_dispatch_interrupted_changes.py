"""Chaos: a real dispatch worker process is killed with SIGKILL at a boundary, the authority behind the action
changes while no worker lives, and the recovery worker must decide from the committed state (T09, T12, T13, T17,
INV-12, INV-13, INV-15).

The faults are committed through the same paths an operator or the system uses: the approval REVOKE decision, the
activation service revoke, a policy dependency revision change, and the connector store's revision revoke.
Duplicate delivery runs two real worker processes on the same action at the same time. The cross-tenant probe uses
the restricted worker role, as a compromised or misrouted worker would.

Oracles: a refused recovery holds nothing and sends nothing (STM-A-15), duplicate delivery produces exactly one
ticket at the target, and a foreign tenant can neither dispatch nor read the action.
"""
import asyncio
import json
import os
import subprocess
import sys
import uuid
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from chaosutil import TESTS, helper_pythonpath
from dsp_support import (
    FixedPolicy,
    Scenario,
    TicketAdapter,
    action_status,
    allow,
    assert_nothing_held,
    audit_types,
    count,
    executor,
    make_scenario,
    revoke_approval,
    row,
)
from evaldb import activation_stores, ctx_of

from relayforge.application.dispatch import ActionRef, DispatchStatus
from relayforge.domain.errors import NotFound
from relayforge.infrastructure.db.connector_store import ConnectorStore
from relayforge.infrastructure.db.mutations import Caller

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]
KILLWORKER = TESTS / "reliability" / "dispatch" / "dsp_killworker.py"


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


def _job(sc: Scenario, tickets: SimpleNamespace) -> str:
    assert sc.approval is not None
    return json.dumps({"base": tickets.base, "read": tickets.read, "write": tickets.write, "timeout": 0.5,
                       "margin": 0.5, "tenant": str(sc.t.tenant), "run": str(sc.run), "action": str(sc.action),
                       "hash": sc.expected.action_hash.hex(), "dep": sc.expected.dependency_vector_hash.hex(),
                       "approval": str(sc.approval)})


def _env(db: SimpleNamespace, sc: Scenario, tickets: SimpleNamespace, kill_at: str) -> dict[str, str]:
    return {**os.environ, "RF_CHAOS": _job(sc, tickets), "RF_CHAOS_DSN": db.dsn["rf_worker"],
            "RF_CHAOS_KILL_AT": kill_at, "PYTHONPATH": helper_pythonpath()}


def killed_dispatch(db: SimpleNamespace, sc: Scenario, tickets: SimpleNamespace, kill_at: str) -> None:
    proc = subprocess.run([sys.executable, str(KILLWORKER)], env=_env(db, sc, tickets, kill_at),  # noqa: S603
                          timeout=60, capture_output=True, check=False)
    assert proc.returncode == -9, proc.stderr.decode()[-2000:]


def concurrent_dispatches(db: SimpleNamespace, sc: Scenario, tickets: SimpleNamespace, n: int) -> list[int]:
    """n worker processes started together on the same action, as a duplicate activity delivery does."""
    procs = [subprocess.Popen([sys.executable, str(KILLWORKER)], env=_env(db, sc, tickets, ""),  # noqa: S603
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(n)]
    return [p.wait(timeout=60) for p in procs]


async def recover(db: SimpleNamespace, adapter: TicketAdapter, sc: Scenario) -> Any:
    ex = executor(db, adapter, worker="recovery", timeout=0.5, margin=0.5, verifier=adapter, reconciler=adapter,
                  policy=FixedPolicy(allow()))
    return await ex.dispatch(sc.ref, sc.expected)


def ticket_count(adapter: TicketAdapter, sc: Scenario) -> int:
    return len(adapter.tickets_for(sc.args["reference"]))


# ---------------------------------------------------------------- authority revoked while the worker is dead
async def test_approval_revoked_while_the_killed_worker_is_gone_refuses_the_recovery(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace,
    adapter: TicketAdapter,
) -> None:
    sc = make_scenario(admin, tenant)
    killed_dispatch(db, sc, tickets, "after_intent")
    assert action_status(admin, sc) == "INTENT_RECORDED"
    revoke_approval(admin, sc)  # the checker withdraws the grant of authority for this exact action
    report = await recover(db, adapter, sc)
    assert report.status is DispatchStatus.DENIED and report.reason_code == "APPROVAL_NOT_PENDING"
    assert action_status(admin, sc) == "DENIED"
    assert_nothing_held(admin, sc, adapter)
    assert "action.denied" in audit_types(admin, sc)


async def test_activation_revoked_while_the_killed_worker_is_gone_refuses_the_recovery(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace,
    adapter: TicketAdapter,
) -> None:
    sc = make_scenario(admin, tenant)
    killed_dispatch(db, sc, tickets, "after_policy")
    api, _ = activation_stores(db)
    revision = row(admin, "SELECT revision FROM activations WHERE id = %s", tenant.activation)
    assert revision is not None
    api.revoke(ctx_of(tenant, tenant.checker), tenant.activation, revision[0], "chaos revocation")
    report = await recover(db, adapter, sc)
    assert report.status is DispatchStatus.DENIED
    assert report.reason_code in {"ACTIVATION_NOT_EFFECTIVE", "APPROVAL_NOT_PENDING", "APPROVAL_STALE"}
    assert_nothing_held(admin, sc, adapter)


async def test_policy_revision_changed_while_the_killed_worker_is_gone_refuses_the_recovery(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace,
    adapter: TicketAdapter,
) -> None:
    sc = make_scenario(admin, tenant)
    killed_dispatch(db, sc, tickets, "after_policy")  # the dead worker had evaluated policy revision 1
    admin.execute("UPDATE dependency_versions SET current_revision_no = 2 WHERE tenant_id = %s AND dep_id = %s",
                  (tenant.tenant, tenant.policy))
    report = await recover(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "POLICY_CHANGED")
    assert_nothing_held(admin, sc, adapter)


async def test_connector_revision_revoked_while_the_killed_worker_is_gone_refuses_the_recovery(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace,
    adapter: TicketAdapter,
) -> None:
    """The revision the approved action was hashed against is no longer valid. The connector store revokes it,
    ends every activation that covers one of its capabilities and bumps the revocation epoch (STM-V-03)."""
    sc = make_scenario(admin, tenant)
    killed_dispatch(db, sc, tickets, "after_intent")
    admin.execute("INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, status, granted_by) "
                  "VALUES (%s, %s, %s, 'connector:revoke', 'workspace', 'ACTIVE', %s)",
                  (tenant.tenant, uuid.uuid4(), tenant.checker, tenant.maker))
    if_match = row(admin, "SELECT revision FROM connector_instances WHERE id = %s", tenant.connector)
    assert if_match is not None
    store = ConnectorStore(lambda: psycopg.connect(db.dsn["rf_api"]))
    out = store.revoke_revision(Caller(tenant.tenant, tenant.checker, "chaos-req"), tenant.connector,
                                tenant.connector_rev, f"chaos-{uuid.uuid4().hex}", int(if_match[0]), "stale revision")
    assert out.status == 200, out.body
    assert row(admin, "SELECT status FROM activations WHERE id = %s", tenant.activation) == ("REVOKED",)
    report = await recover(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "CONNECTOR_REVOKED")
    assert_nothing_held(admin, sc, adapter)


# ---------------------------------------------------------------- duplicate delivery across processes
async def test_the_same_dispatch_delivered_to_two_worker_processes_at_once_writes_one_ticket(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace,
    adapter: TicketAdapter,
) -> None:
    sc = make_scenario(admin, tenant)
    codes = concurrent_dispatches(db, sc, tickets, 2)
    assert all(c in (0, 3) for c in codes), codes
    # one claim won; the other saw a live claim or the final state, and neither sent twice
    assert ticket_count(adapter, sc) == 1
    assert count(admin, "action_intents", sc) == 1 and count(admin, "action_attempts", sc) == 1
    # a third, late redelivery after the result is recorded resolves from the stored state and sends nothing
    await asyncio.sleep(1.2)
    report = await recover(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.ALREADY_RESOLVED, "VERIFIED_SUCCESS")
    assert action_status(admin, sc) == "VERIFIED_SUCCESS"
    assert adapter.sent == [] and ticket_count(adapter, sc) == 1


# ---------------------------------------------------------------- cross-tenant probe on an interrupted action
async def test_a_foreign_tenant_cannot_recover_or_read_an_interrupted_action(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace,
    adapter: TicketAdapter,
) -> None:
    from dbseed import seed_tenant

    sc = make_scenario(admin, tenant)
    killed_dispatch(db, sc, tickets, "after_intent")
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        other = seed_tenant(c, "x")
        c.commit()
    with pytest.raises(NotFound):
        await recover(db, adapter, Scenario(other, sc.run, sc.action, sc.cap, sc.approval,
                                            ActionRef(other.tenant, sc.run, sc.action), sc.expected, sc.args, sc.key))
    with psycopg.connect(db.dsn["rf_worker"]) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, false)", (str(other.tenant),))
        probes = {"action_proposals": ("id", sc.action), "action_intents": ("action_id", sc.action),
                  "approvals": ("action_id", sc.action), "runs": ("id", sc.run)}
        for table, (column, value) in probes.items():
            visible = c.execute(f"SELECT count(*) FROM {table} WHERE {column} = %s", (value,)).fetchone()  # noqa: S608
            assert visible == (0,), table
    assert action_status(admin, sc) == "INTENT_RECORDED" and adapter.sent == []
    # the owning tenant still recovers it normally afterwards
    report = await recover(db, adapter, sc)
    assert report.status is DispatchStatus.VERIFIED_SUCCESS and ticket_count(adapter, sc) == 1

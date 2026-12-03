"""RF-B09, T15: reconcile-only recovery mode. Dispatch is refused with a typed error while reconciliation reads continue,
the persisted flag is read inside the claim transaction, and the mode ends only on verified conditions (DEP-RB-03,
the authorization record of scripts/ops/reopen_gate.py)."""
import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import psycopg
import pytest
from dbseed import seed_tenant
from dsp_support import (
    FaultyAdapter,
    TicketAdapter,
    action_status,
    assert_nothing_held,
    count,
    executor,
    make_scenario,
    row,
)

from relayforge.application.dispatch import (
    DispatchStatus,
    RecoveryConditionsNotMet,
    RecoveryModeActive,
    RecoveryModeUnavailable,
)
from relayforge.application.dispatch.recovery import AUTHORIZATION_SCOPE, RecoveryAuthorization
from relayforge.infrastructure.dispatch.recovery import (
    enter_recovery_mode,
    leave_recovery_mode,
    recovery_state,
)

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]
BACKUP = hashlib.sha256(b"manifest").hexdigest()


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


def epochs(admin: "psycopg.Connection", tenant: SimpleNamespace) -> dict[str, int]:
    return {str(i): int(e) for i, e in admin.execute("SELECT id, revocation_epoch FROM tenants WHERE id = %s",
                                                     (tenant.tenant,)).fetchall()}


def report_for(admin: "psycopg.Connection", tenant: SimpleNamespace, **over: object) -> bytes:
    body = {"queries_run": ["claims_without_outcome", "unknown_outcomes"], "unresolved_items": [], "backup_id": BACKUP,
            "target_db": "restored", "revocation_epochs": epochs(admin, tenant)} | over
    return json.dumps(body, sort_keys=True).encode()


def auth_for(report: bytes, **over: object) -> RecoveryAuthorization:
    fields = {"scope": AUTHORIZATION_SCOPE, "backup_id": BACKUP, "reconciliation_report_sha256":
              hashlib.sha256(report).hexdigest(), "unresolved_items_acknowledged": True, "authorized_by": "reviewer-b",
              "authorized_at": datetime.now(UTC)} | over
    return RecoveryAuthorization(**fields)  # type: ignore[arg-type]


def enter(admin: "psycopg.Connection", tenant: SimpleNamespace | None, by: str = "operator-a") -> None:
    assert enter_recovery_mode(admin, tenant_id=tenant.tenant if tenant else None, entered_by=by, backup_id=BACKUP,
                               reason="restore from backup")


# ---------------------------------------------------------------- refusal with a typed error
async def test_platform_reconcile_only_mode_refuses_dispatch_before_any_intent(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    enter(admin, None)
    with pytest.raises(RecoveryModeActive) as err:
        await executor(db, adapter).dispatch(sc.ref, sc.expected)
    assert err.value.reason_code == "RECOVERY_MODE_ACTIVE"
    assert count(admin, "action_intents", sc) == 0 and action_status(admin, sc) == "AUTHORIZED"
    assert_nothing_held(admin, sc, adapter)


async def test_tenant_scope_mode_refuses_that_tenant_only(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        other = seed_tenant(c, "o")
        c.commit()
    other.dsn = db.dsn
    mine, theirs = make_scenario(admin, tenant), make_scenario(admin, other)
    enter(admin, tenant)
    with pytest.raises(RecoveryModeActive):
        await executor(db, adapter).dispatch(mine.ref, mine.expected)
    ok = await executor(db, adapter, verifier=adapter).dispatch(theirs.ref, theirs.expected)
    assert ok.status is DispatchStatus.VERIFIED_SUCCESS
    assert adapter.sent == [theirs.key]


async def test_the_flag_is_read_inside_the_claim_transaction(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)

    async def switch(name: str) -> None:
        if name == "after_policy":  # the mode turns on after the intent and the policy evaluation
            enter(admin, None)

    with pytest.raises(RecoveryModeActive):
        await executor(db, adapter, boundary=switch).dispatch(sc.ref, sc.expected)
    assert action_status(admin, sc) == "INTENT_RECORDED"  # the intent exists, the claim was refused
    assert_nothing_held(admin, sc, adapter)
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", sc.approval) == ("APPROVED",)


async def test_mode_entered_after_the_claim_stops_the_send(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)

    async def switch(name: str) -> None:
        if name == "before_send":
            enter(admin, None)

    report = await executor(db, adapter, boundary=switch).dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.ABORTED_PRE_SEND, "RECOVERY_MODE_ACTIVE")
    assert adapter.sent == []


async def test_missing_flag_table_fails_closed(
    bare_db: SimpleNamespace, adapter: TicketAdapter
) -> None:
    with psycopg.connect(bare_db.dsn["rf_admin"], autocommit=True) as bare_admin:
        with psycopg.connect(bare_db.dsn["rf_admin"]) as c:
            t = seed_tenant(c, "b")
            c.commit()
        t.dsn = bare_db.dsn
        sc = make_scenario(bare_admin, t)
        with pytest.raises(RecoveryModeUnavailable) as err:
            await executor(bare_db, adapter).dispatch(sc.ref, sc.expected)
        assert err.value.reason_code == "RECOVERY_MODE_UNAVAILABLE"
        assert count(bare_admin, "action_intents", sc) == 0
    assert adapter.sent == []


async def _isolated_dispatch_fails_closed(env: SimpleNamespace, adapter: TicketAdapter) -> None:
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as env_admin:
        with psycopg.connect(env.dsn["rf_admin"]) as c:
            t = seed_tenant(c, "n")
            c.commit()
        t.dsn = env.dsn
        sc = make_scenario(env_admin, t)
        with pytest.raises(RecoveryModeUnavailable):
            await executor(env, adapter).dispatch(sc.ref, sc.expected)
        assert count(env_admin, "action_intents", sc) == 0
    assert adapter.sent == []


async def test_missing_platform_row_fails_closed(norow_db: SimpleNamespace, adapter: TicketAdapter) -> None:
    await _isolated_dispatch_fails_closed(norow_db, adapter)


async def test_unknown_recovery_state_fails_closed(badstate_db: SimpleNamespace, adapter: TicketAdapter) -> None:
    await _isolated_dispatch_fails_closed(badstate_db, adapter)


async def test_service_roles_read_only_the_scoped_columns(db: SimpleNamespace, tenant: SimpleNamespace) -> None:
    """The dispatch role sees tenant_id and state through the recovery_scope policy, nothing else."""
    with psycopg.connect(db.dsn["rf_worker"]) as w:
        w.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant.tenant),))
        assert w.execute("SELECT state FROM recovery_mode WHERE tenant_id IS NULL OR tenant_id = rf_current_tenant()"
                         ).fetchall() == [("NORMAL",)]
        for denied in ("SELECT * FROM recovery_mode", "SELECT reason FROM recovery_mode"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                w.execute(denied)
            w.rollback()
            w.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant.tenant),))


# ---------------------------------------------------------------- reads continue
async def test_reconciliation_reads_continue_in_reconcile_only_mode(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, FaultyAdapter(adapter, "after_send"), verifier=adapter, reconciler=adapter)
    assert (await ex.dispatch(sc.ref, sc.expected)).status is DispatchStatus.NEEDS_RECONCILIATION
    enter(admin, None)
    resolved = await ex.reconcile(sc.ref)  # lookup and read-back are reads: allowed
    assert resolved.status is DispatchStatus.VERIFIED_SUCCESS
    assert action_status(admin, sc) == "VERIFIED_SUCCESS"
    assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1


# ---------------------------------------------------------------- leaving the mode
async def test_mode_ends_only_with_independent_authorization_and_verified_state(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, FaultyAdapter(adapter, "after_send"), verifier=adapter, reconciler=adapter)
    await ex.dispatch(sc.ref, sc.expected)  # an unknown outcome exists
    enter(admin, tenant)
    rep = report_for(admin, tenant)

    def leave(report: bytes = rep, **over: object) -> None:
        leave_recovery_mode(admin, tenant_id=tenant.tenant, authorization=auth_for(report, **over), report=report)

    def refused(code: str, report: bytes = rep, **over: object) -> None:
        with pytest.raises(RecoveryConditionsNotMet) as e:
            leave(report, **over)
        assert code in e.value.failed, e.value.failed
        assert recovery_state(admin, tenant.tenant) == "RECONCILE_ONLY"  # a refusal changes nothing

    refused("AUTHORIZER_NOT_INDEPENDENT", authorized_by="operator-a")
    refused("SCOPE_MISMATCH", scope="reopen-everything")
    refused("BACKUP_MISMATCH", backup_id="other-backup")
    refused("AUTHORIZED_IN_FUTURE", authorized_at=datetime.now(UTC) + timedelta(hours=1))
    refused("AUTHORIZED_BEFORE_ENTRY", authorized_at=datetime.now(UTC) - timedelta(days=1))
    refused("REPORT_HASH_MISMATCH", reconciliation_report_sha256="0" * 64)
    refused("UNRESOLVED_NOT_ACKNOWLEDGED", unresolved_items_acknowledged=False)
    stale = report_for(admin, tenant, revocation_epochs={str(tenant.tenant): 99})
    refused("REVOCATION_EPOCH_NOT_VERIFIED", stale)
    refused("REPORT_QUERIES_MISSING", report_for(admin, tenant, queries_run=[]))
    refused("REPORT_BACKUP_MISMATCH", report_for(admin, tenant, backup_id="x"))
    # a revocation after the report was written invalidates it (DEP-RB-03 4e)
    admin.execute("UPDATE tenants SET revocation_epoch = revocation_epoch + 1 WHERE id = %s", (tenant.tenant,))
    refused("REVOCATION_EPOCH_NOT_VERIFIED")
    rep = report_for(admin, tenant)
    leave(rep)  # the unknown outcome is acknowledged and still holds its reservation: allowed
    assert recovery_state(admin, tenant.tenant) == "NORMAL"
    assert row(admin, "SELECT left_authorized_by FROM recovery_mode WHERE tenant_id = %s", tenant.tenant) == ("reviewer-b",)


async def test_a_claim_without_outcome_blocks_leaving(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    from dsp_support import WorkerCrash

    sc = make_scenario(admin, tenant)

    async def crash(name: str) -> None:
        if name == "after_claim":
            raise WorkerCrash(name)

    with pytest.raises(WorkerCrash):
        await executor(db, adapter, boundary=crash).dispatch(sc.ref, sc.expected)
    enter(admin, tenant)
    rep = report_for(admin, tenant)
    with pytest.raises(RecoveryConditionsNotMet) as e:
        leave_recovery_mode(admin, tenant_id=tenant.tenant, authorization=auth_for(rep), report=rep)
    assert "CLAIMS_WITHOUT_OUTCOME" in e.value.failed


async def test_unknown_outcome_without_a_held_reservation_blocks_leaving(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    await executor(db, FaultyAdapter(adapter, "after_send")).dispatch(sc.ref, sc.expected)
    admin.execute("UPDATE resource_reservations SET state = 'RELEASED', released_basis = 'AUTHORIZED_RESOLUTION', "
                  "holder_action_id = NULL, holder_run_id = NULL, lease_expires_at = NULL "
                  "WHERE tenant_id = %s AND resource_key = (SELECT resource_key FROM action_proposals WHERE id = %s)",
                  (tenant.tenant, sc.action))
    enter(admin, tenant)
    rep = report_for(admin, tenant)
    with pytest.raises(RecoveryConditionsNotMet) as e:
        leave_recovery_mode(admin, tenant_id=tenant.tenant, authorization=auth_for(rep), report=rep)
    assert "UNKNOWN_OUTCOME_NOT_HELD" in e.value.failed


async def test_platform_scope_cannot_be_left_by_a_tenant_restricted_role(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    enter(admin, None)
    rep = report_for(admin, tenant)
    with psycopg.connect(db.dsn["rf_worker"], autocommit=True) as worker:
        with pytest.raises(RecoveryConditionsNotMet) as e:
            leave_recovery_mode(worker, tenant_id=None, authorization=auth_for(rep), report=rep)
    assert e.value.failed == ("PLATFORM_SCOPE_NEEDS_CROSS_TENANT_ROLE",)
    assert recovery_state(admin, None) == "RECONCILE_ONLY"


async def test_workers_cannot_switch_the_mode(db: SimpleNamespace) -> None:
    with psycopg.connect(db.dsn["rf_worker"], autocommit=True) as worker:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            worker.execute("UPDATE recovery_mode SET state = 'NORMAL'")


async def test_dispatch_resumes_after_the_mode_is_left(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    enter(admin, tenant)
    with pytest.raises(RecoveryModeActive):
        await executor(db, adapter).dispatch(sc.ref, sc.expected)
    rep = report_for(admin, tenant)
    leave_recovery_mode(admin, tenant_id=tenant.tenant, authorization=auth_for(rep), report=rep)
    ok = await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)
    assert ok.status is DispatchStatus.VERIFIED_SUCCESS and adapter.sent == [sc.key]


async def test_entering_twice_keeps_the_first_entry(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    enter(admin, tenant, by="operator-a")
    assert not enter_recovery_mode(admin, tenant_id=tenant.tenant, entered_by="operator-z", backup_id="b2", reason="again")
    assert row(admin, "SELECT entered_by FROM recovery_mode WHERE tenant_id = %s", tenant.tenant) == ("operator-a",)


async def test_entering_waits_for_claims_in_progress_and_every_later_claim_sees_the_mode(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace
) -> None:
    import asyncio
    import time

    from relayforge.infrastructure.dispatch.recovery import assert_dispatch_allowed

    entered_at: list[float] = []

    def enter_in_thread() -> None:
        with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
            enter_recovery_mode(c, tenant_id=None, entered_by="operator-a", backup_id=BACKUP, reason="restore")
            entered_at.append(time.monotonic())

    with psycopg.connect(db.dsn["rf_worker"]) as claim:
        with claim.transaction():
            claim.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant.tenant),))
            assert_dispatch_allowed(claim, tenant.tenant)  # a claim that began before the flag commits
            task = asyncio.get_running_loop().run_in_executor(None, enter_in_thread)
            await asyncio.sleep(0.5)
            assert entered_at == []  # the flag cannot switch while that claim transaction is open
            released = time.monotonic()
        await task
    assert entered_at[0] >= released
    with psycopg.connect(db.dsn["rf_worker"]) as later, later.transaction():
        later.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant.tenant),))
        with pytest.raises(RecoveryModeActive):
            assert_dispatch_allowed(later, tenant.tenant)

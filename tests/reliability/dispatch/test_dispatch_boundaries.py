"""T12, T14, T22: the last boundary before the send, boundary events that arrive after the send, and audit failure
blocking the write (INV-19, DSP-05, DSP-14, DSP-15)."""
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import (
    TicketAdapter,
    action_status,
    audit_types,
    budget,
    count,
    executor,
    make_scenario,
    reservation,
    row,
    tamper,
)
from psycopg.types.json import Jsonb

from relayforge.application.dispatch import DispatchStatus
from relayforge.domain.errors import AuditUnavailable

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


def at(point: str, effect):  # type: ignore[no-untyped-def]
    async def boundary(name: str) -> None:
        if name == point:
            effect()

    return boundary


def revoke_capability(admin: "psycopg.Connection", t: SimpleNamespace, sc) -> None:  # type: ignore[no-untyped-def]
    cid = uuid.uuid4()
    admin.execute("INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, "
                  "expected_control_revision, payload, request_hash, requested_by) "
                  "VALUES (%s, %s, %s, %s, 1, 'REVOKE_CAPABILITY', 'PERSISTED', 1, '{}', %s, %s)",
                  (t.tenant, uuid.uuid4(), sc.run, cid, b"\x00" * 32, t.maker))
    admin.execute("INSERT INTO run_capability_revocations (tenant_id, run_id, capability_id, command_id, revoked_by, "
                  "reason) VALUES (%s, %s, %s, %s, %s, 'test')", (t.tenant, sc.run, sc.cap, cid, t.maker))


def request_cancel(admin: "psycopg.Connection", sc) -> None:  # type: ignore[no-untyped-def]
    admin.execute("UPDATE runs SET cancel_requested_at = now() WHERE id = %s", (sc.run,))


# ---------------------------------------------------------------- the last boundary before the send
async def test_cancel_arriving_before_the_send_stops_the_write(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, adapter, boundary=at("before_send", lambda: request_cancel(admin, sc)))
    report = await ex.dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.ABORTED_PRE_SEND, "CANCEL_REQUESTED")
    assert adapter.sent == [] and adapter.tickets_for(sc.args["reference"]) == []
    assert action_status(admin, sc) == "INTENT_RECORDED" and reservation(admin, sc)[0] == "RELEASED"  # type: ignore[index]
    assert budget(admin, sc) == (0, 0)
    assert row(admin, "SELECT state FROM action_attempts WHERE action_id = %s", sc.action) == ("ABORTED_PRE_SEND",)
    assert "action.aborted_pre_send" in audit_types(admin, sc)


async def test_revocation_arriving_before_the_send_stops_the_write(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, adapter, boundary=at("before_send", lambda: revoke_capability(admin, tenant, sc)))
    report = await ex.dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.ABORTED_PRE_SEND, "CAPABILITY_REVOKED")
    assert adapter.sent == []


async def test_policy_revoked_between_claim_and_send_stops_the_write(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    revoke = at("before_send", lambda: admin.execute(
        "UPDATE dependency_versions SET state = 'REVOKED' WHERE tenant_id = %s AND dep_id = %s",
        (tenant.tenant, tenant.policy)))
    report = await executor(db, adapter, boundary=revoke).dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.ABORTED_PRE_SEND, "POLICY_CHANGED")
    assert adapter.sent == []


async def test_arguments_tampered_after_the_claim_are_caught_by_the_recomputed_hash_before_the_send(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    hook = at("before_send", lambda: tamper(
        admin, "action_proposals", "action_proposals_freeze",
        "UPDATE action_proposals SET arguments = %s WHERE id = %s", Jsonb({**sc.args, "title": "changed"}), sc.action))
    report = await executor(db, adapter, boundary=hook).dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.ABORTED_PRE_SEND, "ACTION_HASH_MISMATCH")
    assert adapter.sent == []


async def test_approval_revoked_between_claim_and_send_stops_the_write(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    revoke = at("before_send", lambda: admin.execute(
        "UPDATE dependency_versions SET revocation_epoch = 2 WHERE tenant_id = %s AND dep_id = %s",
        (tenant.tenant, tenant.policy)))
    report = await executor(db, adapter, boundary=revoke).dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.ABORTED_PRE_SEND, "APPROVAL_NOT_EFFECTIVE")
    assert adapter.sent == []


# ---------------------------------------------------------------- after the send
async def test_cancel_after_the_send_is_recorded_and_the_effect_is_verified_not_hidden(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, adapter, boundary=at("after_send", lambda: request_cancel(admin, sc)), verifier=adapter)
    report = await ex.dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.VERIFIED_SUCCESS and report.cancel_after_send is True
    assert len(adapter.tickets_for(sc.args["reference"])) == 1 and adapter.sent == [sc.key]
    assert "action.cancel_after_send" in audit_types(admin, sc)
    assert row(admin, "SELECT count(*) FROM run_events WHERE run_id = %s AND type = 'action.cancel_after_send'", sc.run) == (1,)


async def test_revocation_after_the_send_is_recorded(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, adapter, boundary=at("after_send", lambda: revoke_capability(admin, tenant, sc)), verifier=adapter)
    report = await ex.dispatch(sc.ref, sc.expected)
    assert report.revoked_after_send is True and report.status is DispatchStatus.VERIFIED_SUCCESS
    assert "action.revoked_after_send" in audit_types(admin, sc)


# ---------------------------------------------------------------- audit failure blocks the write
@pytest.mark.t22
async def test_audit_failure_at_intent_blocks_everything(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter, audit_fault
) -> None:  # type: ignore[no-untyped-def]
    sc = make_scenario(admin, tenant)
    audit_fault("action.intent")
    with pytest.raises(AuditUnavailable):
        await executor(db, adapter).dispatch(sc.ref, sc.expected)
    assert count(admin, "action_intents", sc) == 0 and action_status(admin, sc) == "AUTHORIZED"
    assert adapter.sent == []


@pytest.mark.t22
async def test_audit_failure_at_claim_blocks_the_send_and_holds_nothing(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter, audit_fault
) -> None:  # type: ignore[no-untyped-def]
    sc = make_scenario(admin, tenant)
    audit_fault("action.claimed")
    with pytest.raises(AuditUnavailable):
        await executor(db, adapter).dispatch(sc.ref, sc.expected)
    assert action_status(admin, sc) == "INTENT_RECORDED"  # the intent audit was written, the claim rolled back
    assert count(admin, "action_attempts", sc) == 0 and budget(admin, sc) == (0, 0)
    r = reservation(admin, sc)
    assert r is None or r[0] != "HELD"
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", sc.approval) == ("APPROVED",)
    assert adapter.sent == [] and adapter.tickets_for(sc.args["reference"]) == []


@pytest.mark.t22
async def test_audit_failure_is_recoverable_once_audit_works_again(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter, audit_fault
) -> None:  # type: ignore[no-untyped-def]
    sc = make_scenario(admin, tenant)
    audit_fault("action.claimed")
    with pytest.raises(AuditUnavailable):
        await executor(db, adapter).dispatch(sc.ref, sc.expected)
    admin.execute("DELETE FROM test_audit_fault")
    ok = await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)
    assert ok.status is DispatchStatus.VERIFIED_SUCCESS and adapter.sent == [sc.key]


@pytest.mark.t22
async def test_audit_failure_after_the_send_records_no_success_and_leaves_the_claim_for_reconciliation(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter, audit_fault
) -> None:  # type: ignore[no-untyped-def]
    sc = make_scenario(admin, tenant)
    audit_fault("action.result")
    with pytest.raises(AuditUnavailable):
        await executor(db, adapter, timeout=0.3, margin=0.3, verifier=adapter).dispatch(sc.ref, sc.expected)
    assert len(adapter.tickets_for(sc.args["reference"])) == 1
    assert row(admin, "SELECT state FROM action_attempts WHERE action_id = %s", sc.action) == ("CLAIMED",)
    assert count(admin, "receipts", sc) == 0  # no unaudited receipt
    assert action_status(admin, sc) == "DISPATCHING"
    admin.execute("DELETE FROM test_audit_fault")
    import asyncio

    await asyncio.sleep(0.8)
    ex2 = executor(db, adapter, worker="worker-2", verifier=adapter, reconciler=adapter)
    assert (await ex2.dispatch(sc.ref, sc.expected)).status is DispatchStatus.NEEDS_RECONCILIATION
    assert (await ex2.reconcile(sc.ref)).status is DispatchStatus.VERIFIED_SUCCESS
    assert adapter.sent == [sc.key]


@pytest.mark.t22
async def test_audit_events_surround_the_dispatch_in_order(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)
    types = audit_types(admin, sc)
    # one transaction each: intent, then claim (events of one transaction share a timestamp), then result, then verify
    assert types[0] == "action.intent", types
    assert sorted(types[1:3]) == ["action.claimed", "approval.consumed"], types
    assert types[3:] == ["action.result", "action.result"], types

"""T12, T13: crashes, lost responses, duplicate delivery and concurrent claims. An ambiguous outcome is reconciled
and never sent again (INV-12, INV-13). The target is the real example ticket service."""
import asyncio
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import (
    FaultyAdapter,
    TicketAdapter,
    WorkerCrash,
    action_status,
    budget,
    count,
    executor,
    make_scenario,
    reservation,
    row,
)

from relayforge.application.dispatch import DispatchStatus

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


def crash_at(point: str):  # type: ignore[no-untyped-def]
    async def boundary(name: str) -> None:
        if name == point:
            raise WorkerCrash(point)

    return boundary


# ---------------------------------------------------------------- crash between intent and send
async def test_crash_after_intent_before_claim_resumes_with_one_send(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    with pytest.raises(WorkerCrash):
        await executor(db, adapter, boundary=crash_at("after_intent")).dispatch(sc.ref, sc.expected)
    assert action_status(admin, sc) == "INTENT_RECORDED" and adapter.sent == []
    report = await executor(db, adapter, worker="worker-2", verifier=adapter).dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.VERIFIED_SUCCESS
    assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1
    assert count(admin, "action_intents", sc) == 1  # the intent was not recorded twice


async def test_crash_after_claim_before_send_is_never_resent_and_reconciles_to_no_effect(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    with pytest.raises(WorkerCrash):
        await executor(db, adapter, timeout=0.3, margin=0.3, boundary=crash_at("after_claim")).dispatch(
            sc.ref, sc.expected)
    assert action_status(admin, sc) == "DISPATCHING" and adapter.sent == []
    ex2 = executor(db, adapter, worker="worker-2", verifier=adapter, reconciler=adapter)
    live = await ex2.dispatch(sc.ref, sc.expected)  # the claim has not expired: someone may still be sending
    assert live.status is DispatchStatus.IN_FLIGHT and adapter.sent == []
    await asyncio.sleep(0.8)
    expired = await ex2.dispatch(sc.ref, sc.expected)
    assert (expired.status, expired.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "CLAIM_WITHOUT_RECEIPT")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN" and adapter.sent == []  # recovery never sends
    assert reservation(admin, sc)[0] in ("HELD", "QUARANTINED")  # type: ignore[index]
    resolved = await ex2.reconcile(sc.ref)  # the lookup by idempotency key finds nothing: no effect
    assert resolved.status is DispatchStatus.VERIFIED_NO_EFFECT
    assert action_status(admin, sc) == "VERIFIED_NO_EFFECT" and reservation(admin, sc)[0] == "RELEASED"  # type: ignore[index]
    assert adapter.sent == [] and adapter.tickets_for(sc.args["reference"]) == []
    assert budget(admin, sc) == (0, 1)  # the unknown usage was charged at the reserved amount, never zero


# ---------------------------------------------------------------- crash after send, before the receipt
async def test_crash_after_send_before_receipt_reconciles_to_the_one_ticket(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    with pytest.raises(WorkerCrash):
        await executor(db, adapter, timeout=0.3, margin=0.3, boundary=crash_at("after_send")).dispatch(
            sc.ref, sc.expected)
    assert len(adapter.tickets_for(sc.args["reference"])) == 1  # the request did reach the target
    assert count(admin, "receipts", sc) == 0
    await asyncio.sleep(0.8)
    ex2 = executor(db, adapter, worker="worker-2", verifier=adapter, reconciler=adapter)
    report = await ex2.dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.NEEDS_RECONCILIATION and action_status(admin, sc) == "OUTCOME_UNKNOWN"
    assert adapter.sent == [sc.key]  # the recovery path did not send a second request
    resolved = await ex2.reconcile(sc.ref)
    assert resolved.status is DispatchStatus.VERIFIED_SUCCESS
    assert action_status(admin, sc) == "VERIFIED_SUCCESS" and reservation(admin, sc)[0] == "RELEASED"  # type: ignore[index]
    assert len(adapter.tickets_for(sc.args["reference"])) == 1 and adapter.sent == [sc.key]
    r = row(admin, "SELECT verification_state FROM receipts WHERE action_id = %s", sc.action)
    assert r is not None and r[0] == "VERIFIED_SUCCESS"
    assert row(admin, "SELECT resolution_basis FROM action_proposals WHERE id = %s", sc.action)[0] == "VERIFIED"  # type: ignore[index]


async def test_lost_response_is_needs_reconciliation_and_never_blindly_retried(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    faulty = FaultyAdapter(adapter, "after_send")
    ex = executor(db, faulty, verifier=adapter, reconciler=adapter)
    first = await ex.dispatch(sc.ref, sc.expected)
    assert (first.status, first.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "CONNECTIONRESETERROR")
    for _ in range(3):  # redelivery of the same activity, any number of times
        again = await ex.dispatch(sc.ref, sc.expected)
        assert again.status is DispatchStatus.NEEDS_RECONCILIATION
    assert faulty.calls == 1 and adapter.sent == [sc.key]  # one request ever left
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"
    assert (await ex.reconcile(sc.ref)).status is DispatchStatus.VERIFIED_SUCCESS
    assert len(adapter.tickets_for(sc.args["reference"])) == 1


async def test_adapter_timeout_is_unknown_not_failure(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    faulty = FaultyAdapter(adapter, "timeout")
    report = await executor(db, faulty, timeout=0.5).dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "ADAPTER_TIMEOUT")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"
    assert row(admin, "SELECT state FROM action_attempts WHERE action_id = %s", sc.action) == ("UNKNOWN",)
    assert row(admin, "SELECT unresolved_effect_count FROM runs WHERE id = %s", sc.run) == (1,)


async def test_without_a_trustworthy_lookup_the_unknown_stays_quarantined(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant, reconcile_support="NONE")
    ex = executor(db, FaultyAdapter(adapter, "after_send"), verifier=adapter, reconciler=adapter)
    assert (await ex.dispatch(sc.ref, sc.expected)).status is DispatchStatus.NEEDS_RECONCILIATION
    assert reservation(admin, sc)[0] == "QUARANTINED"  # type: ignore[index]
    again = await ex.reconcile(sc.ref)
    assert (again.status, again.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "NO_TRUSTWORTHY_LOOKUP")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"  # only an authorized, independent resolution may end it


async def test_a_second_action_on_a_quarantined_resource_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    first = make_scenario(admin, tenant, reconcile_support="NONE", resource_key=f"shared:{tenant.tenant}:q")
    await executor(db, FaultyAdapter(adapter, "after_send")).dispatch(first.ref, first.expected)
    second = make_scenario(admin, tenant, resource_key=f"shared:{tenant.tenant}:q")
    report = await executor(db, adapter).dispatch(second.ref, second.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.RESOURCE_CONFLICT, "RESOURCE_QUARANTINED")
    assert adapter.tickets_for(second.args["reference"]) == [] and count(admin, "action_attempts", second) == 0


# ---------------------------------------------------------------- duplicate delivery and concurrency
async def test_duplicate_delivery_while_the_first_is_sending_does_not_send_again(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold(name: str) -> None:
        if name == "before_send":
            entered.set()
            await release.wait()

    first = asyncio.create_task(executor(db, adapter, boundary=hold, verifier=adapter).dispatch(sc.ref, sc.expected))
    await entered.wait()
    dup = await executor(db, adapter, worker="worker-2", verifier=adapter).dispatch(sc.ref, sc.expected)
    assert (dup.status, dup.reason_code) == (DispatchStatus.IN_FLIGHT, "CLAIM_LIVE")
    release.set()
    assert (await first).status is DispatchStatus.VERIFIED_SUCCESS
    assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1


async def test_concurrent_claims_of_one_action_yield_exactly_one_claim_and_one_send(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    n = 6
    barrier = asyncio.Barrier(n)

    async def meet(name: str) -> None:
        if name == "after_policy":
            await barrier.wait()  # every worker evaluated policy, now all claim at once

    reports = await asyncio.gather(*[
        executor(db, adapter, worker=f"worker-{i}", boundary=meet, verifier=adapter).dispatch(sc.ref, sc.expected)
        for i in range(n)
    ])
    by_status = [r.status for r in reports]
    assert by_status.count(DispatchStatus.VERIFIED_SUCCESS) == 1, by_status
    assert all(s in (DispatchStatus.IN_FLIGHT, DispatchStatus.VERIFIED_SUCCESS, DispatchStatus.ALREADY_RESOLVED,
                     DispatchStatus.RETRY_LATER) for s in by_status), by_status
    assert adapter.sent == [sc.key] and len(adapter.tickets_for(sc.args["reference"])) == 1
    assert count(admin, "action_attempts", sc) == 1 and count(admin, "action_intents", sc) == 1
    assert row(admin, "SELECT generation FROM resource_reservations WHERE tenant_id = %s AND holder_action_id IS NULL "
               "AND resource_key = (SELECT resource_key FROM action_proposals WHERE id = %s)", tenant.tenant, sc.action) == (1,)


async def test_writes_to_one_resource_are_serialized_and_the_fencing_generation_rises(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    key = f"shared:{tenant.tenant}:serial"
    a = make_scenario(admin, tenant, resource_key=key)
    b = make_scenario(admin, tenant, resource_key=key)
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold(name: str) -> None:
        if name == "before_send":
            entered.set()
            await release.wait()

    first = asyncio.create_task(executor(db, adapter, boundary=hold, verifier=adapter).dispatch(a.ref, a.expected))
    await entered.wait()
    blocked = await executor(db, adapter, worker="worker-2", verifier=adapter).dispatch(b.ref, b.expected)
    assert (blocked.status, blocked.reason_code) == (DispatchStatus.RETRY_LATER, "RESOURCE_HELD")
    assert action_status(admin, b) == "INTENT_RECORDED" and count(admin, "action_attempts", b) == 0
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", b.approval) == ("APPROVED",)  # nothing consumed
    release.set()
    assert (await first).fencing_generation == 1
    later = await executor(db, adapter, worker="worker-2", verifier=adapter).dispatch(b.ref, b.expected)
    assert later.status is DispatchStatus.VERIFIED_SUCCESS and later.fencing_generation == 2
    assert len(adapter.sent) == 2 and a.key != b.key


async def test_superseded_claim_is_fenced_before_send(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)

    async def supersede(name: str) -> None:
        if name == "before_send":  # another claim took a higher generation (simulated by the row change it makes)
            admin.execute("UPDATE resource_reservations SET generation = generation + 1 WHERE tenant_id = %s "
                          "AND holder_action_id = %s", (tenant.tenant, sc.action))

    report = await executor(db, adapter, boundary=supersede).dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.ABORTED_PRE_SEND, "FENCED")
    assert adapter.sent == []

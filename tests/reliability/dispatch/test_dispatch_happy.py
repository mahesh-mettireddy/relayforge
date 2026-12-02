"""T12 basics: intent before send, claim, receipt, independent read-back, stable idempotency key."""
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import (
    FaultyAdapter,
    TicketAdapter,
    action_status,
    audit_types,
    budget,
    count,
    executor,
    make_scenario,
    reservation,
    row,
)

from relayforge.application.dispatch import DispatchStatus, derive_idempotency_key

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


async def test_happy_path_records_intent_claim_receipt_and_verifies_by_read_back(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant)
    adapter = TicketAdapter(tickets.base, tickets.read, tickets.write)
    seen: list[str] = []

    async def boundary(name: str) -> None:
        seen.append(name)
        if name == "before_send":  # DSP-02: the intent is durable before any network call
            r = row(admin, "SELECT idempotency_key, dispatch_state FROM action_intents WHERE action_id = %s", sc.action)
            assert r == (sc.key, "CLAIMED")
            assert adapter.tickets_for(sc.args["reference"]) == []

    report = await executor(db, adapter, boundary=boundary, verifier=adapter, reconciler=adapter).dispatch(
        sc.ref, sc.expected)
    assert report.status is DispatchStatus.VERIFIED_SUCCESS, report
    assert seen == ["after_intent", "after_policy", "after_claim", "before_send", "after_send"]
    assert adapter.sent == [sc.key] == [derive_idempotency_key(tenant.tenant, sc.action)]
    assert [t["reference"] for t in adapter.tickets_for(sc.args["reference"])] == [sc.args["reference"]]
    assert action_status(admin, sc) == "VERIFIED_SUCCESS"
    r = row(admin, "SELECT verification_state, external_reference FROM receipts WHERE action_id = %s", sc.action)
    assert r is not None and r[0] == "VERIFIED_SUCCESS" and r[1] == report.external_reference
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", sc.approval)[0] == "CONSUMED"  # type: ignore[index]
    assert reservation(admin, sc)[0] == "RELEASED"  # type: ignore[index]
    assert budget(admin, sc) == (0, 1)
    types = audit_types(admin, sc)
    assert types.index("action.intent") < types.index("action.claimed") < types.index("action.result")


async def test_fresh_dispatch_after_resolution_does_nothing(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant)
    adapter = TicketAdapter(tickets.base, tickets.read, tickets.write)
    ex = executor(db, adapter, verifier=adapter)
    assert (await ex.dispatch(sc.ref, sc.expected)).status is DispatchStatus.VERIFIED_SUCCESS
    again = await ex.dispatch(sc.ref, sc.expected)
    assert again.status is DispatchStatus.ALREADY_RESOLVED
    assert len(adapter.sent) == 1 and count(admin, "action_attempts", sc) == 1


async def test_definitive_failure_is_not_retried_and_releases_the_reservation(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant)
    adapter = TicketAdapter(tickets.base, tickets.read, "x" * 24)  # wrong write token: the target answers 401
    report = await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.DEFINITIVE_FAILURE
    assert action_status(admin, sc) == "FAILED"
    assert reservation(admin, sc)[0] == "RELEASED"  # type: ignore[index]


async def test_not_sent_returns_the_action_to_intent_recorded_for_a_later_attempt(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant)
    real = TicketAdapter(tickets.base, tickets.read, tickets.write)
    report = await executor(db, FaultyAdapter(real, "never_connect")).dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.NOT_SENT
    assert action_status(admin, sc) == "INTENT_RECORDED"
    assert reservation(admin, sc)[0] == "RELEASED"  # type: ignore[index]
    assert budget(admin, sc) == (0, 0)
    # a later attempt is a fresh claim of the same logical action with the same key (attempt_no 2)
    ok = await executor(db, real, verifier=real).dispatch(sc.ref, sc.expected)
    assert ok.status is DispatchStatus.VERIFIED_SUCCESS and ok.attempt_no == 2
    assert real.sent == [sc.key]

"""T09, T17, EVAL-25: the live activation is re-derived inside the DSP-03 claim transaction.

A revoked, STALE or expired activation refuses the claim and holds nothing. After a claim is recorded, a revocation
does not rewrite it: the claim keeps the activation epoch it was granted under and the pre-send check refuses the send.
"""
import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import (
    TicketAdapter,
    action_status,
    activate,
    allow,
    assert_nothing_held,
    audit_types,
    count,
    executor,
    make_scenario,
    row,
)
from evaldb import activation_stores, ctx_of

from relayforge.application.dispatch import ClaimStatus, DispatchStatus

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


def revoke(db: SimpleNamespace, sc) -> None:  # type: ignore[no-untyped-def]
    api, _ = activation_stores(db)
    revision = row(psycopg.connect(db.dsn["rf_admin"], autocommit=True),
                   "SELECT revision FROM activations WHERE id = %s", sc.t.activation)[0]  # type: ignore[index]
    api.revoke(ctx_of(sc.t, sc.t.checker), sc.t.activation, revision, "test revocation")


async def test_a_valid_activation_records_its_epoch_as_the_claim_epoch(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    epoch = row(admin, "SELECT (manifest->>'revocation_epoch')::int FROM activations WHERE id = %s", sc.t.activation)[0]  # type: ignore[index]
    ex = executor(db, adapter)
    await ex._store.record_intent(sc.ref)
    decision = await ex._store.claim(sc.ref, sc.expected, allow(), "w", 5.0)
    assert decision.status is ClaimStatus.CLAIMED
    assert decision.grant is not None and decision.grant.claim_epoch == epoch
    assert row(admin, "SELECT claim_epoch FROM action_intents WHERE action_id = %s", sc.action)[0] == epoch  # type: ignore[index]


async def test_revocation_before_the_claim_refuses_dispatch(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant, approval=False)  # a revocation also revokes the live approvals (STM-P-07)
    revoke(db, sc)
    report = await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.DENIED and report.reason_code == "ACTIVATION_NOT_EFFECTIVE"
    assert action_status(admin, sc) == "DENIED"
    assert_nothing_held(admin, sc, adapter)
    assert "action.denied" in audit_types(admin, sc)


async def test_a_stale_activation_refuses_the_claim_and_the_consumed_approval_is_rolled_back(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    """A material change that no sweep has processed yet: the stored status is still ACTIVE, the re-derived manifest
    differs. The claim must refuse it from the rows themselves (INV-15)."""
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE dependency_versions SET current_revision_no = 2 WHERE tenant_id = %s AND dep_type = 'PROMPT'",
                  (tenant.tenant,))
    assert row(admin, "SELECT status FROM activations WHERE id = %s", sc.t.activation)[0] == "ACTIVE"  # type: ignore[index]
    report = await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.DENIED and report.reason_code == "ACTIVATION_STALE"
    assert_nothing_held(admin, sc, adapter)


async def test_an_expired_activation_refuses_the_claim(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    activate(admin, tenant, expires=datetime.now(UTC) + timedelta(seconds=2))
    await asyncio.sleep(2.5)
    report = await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.DENIED and report.reason_code == "ACTIVATION_NOT_EFFECTIVE"
    assert_nothing_held(admin, sc, adapter)


async def test_revocation_after_the_claim_does_not_rewrite_it_and_the_send_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, adapter)
    await ex._store.record_intent(sc.ref)
    decision = await ex._store.claim(sc.ref, sc.expected, allow(), "w", 5.0)
    assert decision.status is ClaimStatus.CLAIMED and decision.grant is not None
    revoke(db, sc)
    assert action_status(admin, sc) == "DISPATCHING"  # the recorded claim stays
    assert count(admin, "action_attempts", sc) == 1
    check = await ex._store.presend_check(sc.ref, decision.grant, "w")
    assert not check.ok and check.reason_code == "ACTIVATION_NOT_EFFECTIVE"
    assert adapter.sent == []

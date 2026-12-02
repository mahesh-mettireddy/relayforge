"""Approval store on the production schema as the service roles (T09, T10, TASK-32).

Covers: approval bound to the exact action hash, separation of duties, concurrent decision with CAS, expiry,
stale dependency or resource, one-shot consumption and cross-tenant invisibility. Synthetic data only.
"""

import asyncio
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from dbseed import ins, u
from dbutil import q
from psycopg import errors
from psycopg.rows import dict_row

from relayforge.application.ports.types import ActionBinding, Decision
from relayforge.domain.approval import ApprovalStatus
from relayforge.domain.errors import (
    ApprovalExpired,
    ApprovalNotPending,
    ApprovalStale,
    NotFound,
    RevisionConflict,
    SelfApproval,
)
from relayforge.domain.hashing import (
    ActionHashDocument,
    BoundResource,
    DependencyEntry,
    action_hash,
    dependency_vector_hash,
)
from relayforge.domain.ids import ActionId, PrincipalId, RunId, TenantContext, TenantId
from relayforge.infrastructure.approvals import PgApprovalStore

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@asynccontextmanager
async def _conn(dsn: str):  # type: ignore[no-untyped-def]
    async with await psycopg.AsyncConnection.connect(dsn) as c:
        yield c


def _store(env, role: str, clock: Clock) -> PgApprovalStore:  # type: ignore[no-untyped-def]
    return PgApprovalStore(lambda: _conn(env.dsn[role]), clock)


def _ctx(tenant, principal=None) -> TenantContext:  # type: ignore[no-untyped-def]
    return TenantContext(TenantId(tenant.tenant), PrincipalId(principal) if principal else None, "req-test")


@dataclass
class Scenario:
    tenant: object
    action_id: uuid.UUID
    run_id: uuid.UUID
    action_hash: bytes
    binding: ActionBinding
    entries: tuple[DependencyEntry, ...]


def _document(tenant, argument: str) -> ActionHashDocument:  # type: ignore[no-untyped-def]
    return ActionHashDocument(
        tenant_id=tenant.tenant,
        run_id=tenant.run,
        capability_id=tenant.write_cap,
        capability_version=1,
        connector_revision_id=u(),
        connector_config_hash="cfg",
        adapter_fingerprint="fp",
        contract_revision_id=u(),
        mode="live",
        effect_class="WRITE",
        risk_class="HIGH",
        destination="ticket-service",
        resource_key=f"invoice:{tenant.tenant}",
        expected_resource_revision="1",
        bound_resources=[BoundResource(tenant.entity, 1)],
        arguments={"amount": argument},
    )


def _scenario(env, tenant, argument: str = "50000") -> Scenario:  # type: ignore[no-untyped-def]
    """A VALIDATED action with a real canonical hash, built from the seeded action of the tenant."""
    entries = (DependencyEntry("POLICY", str(tenant.policy), 1),)
    dep_hash = dependency_vector_hash(entries, 1)
    digest = action_hash(_document(tenant, argument))
    with psycopg.connect(env.dsn["rf_admin"], row_factory=dict_row) as c:
        row = c.execute(
            "SELECT * FROM action_proposals WHERE tenant_id = %s AND id = %s", (tenant.tenant, tenant.action)
        ).fetchone()
        assert row is not None
        action_id = u()
        row.update(
            id=action_id,
            proposal_id=u(),
            status="VALIDATED",
            canonical_hash=digest,
            dependency_vector_hash=dep_hash,
            idempotency_key=f"act-{action_id}",
            resource_key=f"invoice:{action_id}",
        )
        ins(c, "action_proposals", **row)
        c.commit()
    binding = ActionBinding(
        action_id=ActionId(action_id),
        run_id=RunId(tenant.run),
        action_hash=digest,
        dependency_vector_hash=dep_hash,
        bound_resources=[(tenant.entity, 1)],
        expires_at=NOW + timedelta(hours=1),
    )
    return Scenario(tenant, action_id, tenant.run, digest, binding, entries)


def _request(env, sc: Scenario, clock: Clock):  # type: ignore[no-untyped-def]
    store = _store(env, "rf_worker", clock)
    ctx = _ctx(sc.tenant)
    return asyncio.run(store.request(ctx, sc.binding, dependency_entries=sc.entries, revocation_epoch=1))


def _row(env, tenant, approval_id):  # type: ignore[no-untyped-def]
    return q(
        env.dsn["rf_admin"],
        "SELECT status, revision, reason_code FROM approvals WHERE tenant_id = %s AND id = %s",
        params=(tenant.tenant, approval_id),
    )[0]


def _count(env, table, tenant, where, params):  # type: ignore[no-untyped-def]
    return q(
        env.dsn["rf_admin"],
        f"SELECT count(*) FROM {table} WHERE tenant_id = %s AND {where}",  # noqa: S608
        params=(tenant.tenant, *params),
    )[0][0]


def _bump_entity(c, tenant) -> None:  # type: ignore[no-untyped-def]
    """Publish revision 2 of the bound entity, as a source change would."""
    with c.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "SELECT * FROM entity_revisions WHERE tenant_id = %s AND entity_id = %s AND revision_no = 1",
            (tenant.tenant, tenant.entity),
        ).fetchone()
    assert row is not None
    row.update(revision_no=2)
    ins(c, "entity_revisions", **row)
    c.execute("UPDATE entities SET current_revision_no = 2 WHERE tenant_id = %s AND id = %s",
              (tenant.tenant, tenant.entity))


def _decide(env, tenant, approval, hash_, *, approve=True, reviewer=None, reason=None, clock=None, rev=None):  # type: ignore[no-untyped-def]
    store = _store(env, "rf_api", clock or Clock())
    ctx = _ctx(tenant, reviewer or tenant.checker)
    return asyncio.run(
        store.decide(ctx, approval.approval_id, rev or approval.revision, Decision(approve, hash_, reason))
    )


def test_request_creates_pending_approval_bound_to_the_action_hash_and_maker(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    rec = _request(env, sc, Clock())
    assert rec.status is ApprovalStatus.PENDING and rec.revision == 1 and rec.action_hash == sc.action_hash
    stored = q(
        env.dsn["rf_admin"],
        "SELECT maker_principal_id, action_hash, bound_resources FROM approvals WHERE tenant_id = %s AND id = %s",
        params=(fresh.tenant, rec.approval_id),
    )[0]
    assert stored[0] == fresh.maker and bytes(stored[1]) == sc.action_hash
    assert stored[2] == [{"entity_id": str(fresh.entity), "revision_no": 1}]
    assert _count(env, "audit_events", fresh, "event_type = 'approval.requested' AND action_id = %s", (sc.action_id,)) == 1
    again = _request(env, sc, Clock())  # A2-09: re-entry creates no second row
    assert again.approval_id == rec.approval_id


def test_request_with_a_hash_that_is_not_the_stored_action_hash_is_refused(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    other = _scenario(env, fresh, argument="99999")
    forged = ActionBinding(sc.binding.action_id, sc.binding.run_id, other.action_hash,
                           sc.binding.dependency_vector_hash, sc.binding.bound_resources, sc.binding.expires_at)
    store = _store(env, "rf_worker", Clock())
    with pytest.raises(ApprovalStale):
        asyncio.run(store.request(_ctx(fresh), forged, dependency_entries=sc.entries))
    assert _count(env, "approvals", fresh, "action_id = %s", (sc.action_id,)) == 0


def test_approval_for_hash_a_never_authorizes_hash_b(env, fresh):  # type: ignore[no-untyped-def]
    a, b = _scenario(env, fresh, "50000"), _scenario(env, fresh, "50001")
    assert a.action_hash != b.action_hash
    clock = Clock()
    rec_a = _request(env, a, clock)
    with pytest.raises(ApprovalStale):  # reviewer presents hash B for approval A
        _decide(env, fresh, rec_a, b.action_hash, clock=clock)
    assert _row(env, fresh, rec_a.approval_id)[:2] == ("PENDING", 1)
    approved = _decide(env, fresh, rec_a, a.action_hash, clock=clock)
    assert approved.status is ApprovalStatus.APPROVED
    worker = _store(env, "rf_worker", clock)
    with pytest.raises(ApprovalStale):  # same action id, other hash
        asyncio.run(worker.consume(_ctx(fresh), rec_a.approval_id, ActionId(a.action_id), b.action_hash))
    with pytest.raises(ApprovalStale):  # other action with its own valid hash
        asyncio.run(worker.consume(_ctx(fresh), rec_a.approval_id, ActionId(b.action_id), b.action_hash))
    assert _row(env, fresh, rec_a.approval_id)[0] == "APPROVED"
    done = asyncio.run(worker.consume(_ctx(fresh), rec_a.approval_id, ActionId(a.action_id), a.action_hash))
    assert done.status is ApprovalStatus.CONSUMED
    assert _count(env, "approvals", fresh, "action_id = %s", (b.action_id,)) == 0  # B never had an approval


def test_maker_cannot_approve_or_reject_their_own_action_and_the_database_agrees(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    rec = _request(env, sc, Clock())
    with pytest.raises(SelfApproval):
        _decide(env, fresh, rec, sc.action_hash, reviewer=fresh.maker)
    with pytest.raises(SelfApproval):
        _decide(env, fresh, rec, sc.action_hash, approve=False, reviewer=fresh.maker, reason="no")
    assert _row(env, fresh, rec.approval_id)[:2] == ("PENDING", 1)
    with pytest.raises(errors.CheckViolation):  # backstop: the table refuses a maker APPROVE row
        with psycopg.connect(env.dsn["rf_api"]) as c, c.transaction():
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
            c.execute(
                "INSERT INTO approval_decisions (tenant_id, id, approval_id, decision, actor_kind, actor_principal_id, "
                "maker_principal_id, expected_approval_revision, bound_action_hash) "
                "VALUES (%s, %s, %s, 'APPROVE', 'HUMAN', %s, %s, 1, %s)",
                (fresh.tenant, u(), rec.approval_id, fresh.maker, fresh.maker, sc.action_hash),
            )
    assert _count(env, "approval_decisions", fresh, "approval_id = %s", (rec.approval_id,)) == 0


def test_decision_writes_decision_row_audit_event_and_outbox_signal(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    rec = _request(env, sc, Clock())
    with pytest.raises(ValueError):  # a reject needs a reason
        _decide(env, fresh, rec, sc.action_hash, approve=False)
    out = _decide(env, fresh, rec, sc.action_hash, approve=False, reason="amount too high")
    assert out.status is ApprovalStatus.REJECTED and out.revision == 2
    assert _count(env, "approval_decisions", fresh, "approval_id = %s AND decision = 'REJECT'", (rec.approval_id,)) == 1
    assert _count(env, "audit_events", fresh, "event_type = 'approval.rejected' AND action_id = %s", (sc.action_id,)) == 1
    assert _count(env, "outbox", fresh, "kind = 'SIGNAL_APPROVAL_DECISION' AND ref_id = %s", (rec.approval_id,)) == 1
    with pytest.raises(ApprovalNotPending):  # a decided approval can not be decided again
        _decide(env, fresh, out, sc.action_hash, rev=2)


def test_concurrent_double_approval_yields_exactly_one_decision(env, fresh):  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        second = u()
        ins(c, "principals", tenant_id=fresh.tenant, id=second, issuer="https://idp.test", subject=f"c2-{second}",
            kind="HUMAN", status="ACTIVE")
        c.commit()

    async def race(rec, sc):  # type: ignore[no-untyped-def]
        clock = Clock()
        calls = [
            _store(env, "rf_api", clock).decide(
                _ctx(fresh, who), rec.approval_id, rec.revision, Decision(True, sc.action_hash)
            )
            for who in (fresh.checker, second)
        ]
        return await asyncio.gather(*calls, return_exceptions=True)

    for _ in range(8):
        sc = _scenario(env, fresh)
        rec = _request(env, sc, Clock())
        results = asyncio.run(race(rec, sc))
        wins = [r for r in results if not isinstance(r, BaseException)]
        losses = [r for r in results if isinstance(r, BaseException)]
        assert len(wins) == 1 and len(losses) == 1, results
        assert isinstance(losses[0], RevisionConflict | ApprovalNotPending)
        assert _row(env, fresh, rec.approval_id)[:2] == ("APPROVED", 2)
        assert _count(env, "approval_decisions", fresh, "approval_id = %s", (rec.approval_id,)) == 1
        assert _count(env, "outbox", fresh, "ref_id = %s", (rec.approval_id,)) == 1


def test_stale_expected_revision_is_a_conflict_and_changes_nothing(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    rec = _request(env, sc, Clock())
    with pytest.raises(RevisionConflict):
        _decide(env, fresh, rec, sc.action_hash, rev=7)
    assert _row(env, fresh, rec.approval_id)[:2] == ("PENDING", 1)


def test_expired_approval_is_rejected_persisted_and_never_consumable(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    clock = Clock()
    rec = _request(env, sc, clock)
    clock.now = NOW + timedelta(hours=2)
    with pytest.raises(ApprovalExpired):
        _decide(env, fresh, rec, sc.action_hash, clock=clock)
    assert _row(env, fresh, rec.approval_id) == ("EXPIRED", 2, "APPROVAL_EXPIRED")
    assert _count(env, "approval_decisions", fresh, "approval_id = %s AND decision = 'EXPIRE'", (rec.approval_id,)) == 1
    assert _count(env, "audit_events", fresh, "event_type = 'approval.expired' AND action_id = %s", (sc.action_id,)) == 1
    assert _count(env, "approval_decisions", fresh, "approval_id = %s AND decision = 'APPROVE'", (rec.approval_id,)) == 0


def test_approved_approval_that_expires_before_dispatch_is_not_consumable(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    clock = Clock()
    rec = _request(env, sc, clock)
    approved = _decide(env, fresh, rec, sc.action_hash, clock=clock)
    clock.now = NOW + timedelta(hours=1, seconds=1)
    worker = _store(env, "rf_worker", clock)
    eff = asyncio.run(worker.effective_status(_ctx(fresh), approved.approval_id))  # stored APPROVED, effective EXPIRED
    assert _row(env, fresh, rec.approval_id)[0] == "APPROVED" and eff.status is ApprovalStatus.EXPIRED
    with pytest.raises(ApprovalExpired):
        asyncio.run(worker.consume(_ctx(fresh), rec.approval_id, ActionId(sc.action_id), sc.action_hash))
    assert _row(env, fresh, rec.approval_id)[0] == "EXPIRED"


def test_expire_before_the_deadline_is_refused_and_after_it_is_applied(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    clock = Clock()
    rec = _request(env, sc, clock)
    worker = _store(env, "rf_worker", clock)
    with pytest.raises(Exception, match="not yet expired"):
        asyncio.run(worker.expire(_ctx(fresh), rec.approval_id))
    clock.now = NOW + timedelta(hours=1)
    assert asyncio.run(worker.expire(_ctx(fresh), rec.approval_id)).status is ApprovalStatus.EXPIRED


@pytest.mark.parametrize("change", ["dependency_revision", "dependency_revoked", "resource_revision"])
def test_stale_dependency_or_resource_revokes_the_approval_and_blocks_use(env, fresh, change):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    clock = Clock()
    rec = _request(env, sc, clock)
    approved = _decide(env, fresh, rec, sc.action_hash, clock=clock)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        if change == "dependency_revision":
            c.execute("UPDATE dependency_versions SET current_revision_no = 2 WHERE tenant_id = %s AND dep_id = %s",
                      (fresh.tenant, fresh.policy))
        elif change == "dependency_revoked":
            c.execute("UPDATE dependency_versions SET state = 'REVOKED', revocation_epoch = 2 "
                      "WHERE tenant_id = %s AND dep_id = %s", (fresh.tenant, fresh.policy))
        else:
            _bump_entity(c, fresh)
        c.commit()
    worker = _store(env, "rf_worker", clock)
    eff = asyncio.run(worker.effective_status(_ctx(fresh), approved.approval_id))
    assert eff.status is ApprovalStatus.REVOKED and eff.dependency_vector_current is False
    with pytest.raises(ApprovalStale):
        asyncio.run(worker.consume(_ctx(fresh), rec.approval_id, ActionId(sc.action_id), sc.action_hash))
    assert _row(env, fresh, rec.approval_id)[0::2] == ("REVOKED", "DEPENDENCY_CHANGED")
    assert _count(env, "approval_decisions", fresh, "approval_id = %s AND decision = 'INVALIDATE'", (rec.approval_id,)) == 1


def test_pending_approval_cannot_be_decided_after_a_dependency_change(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    rec = _request(env, sc, Clock())
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("UPDATE dependency_versions SET current_revision_no = 2 WHERE tenant_id = %s AND dep_id = %s",
                  (fresh.tenant, fresh.policy))
        c.commit()
    with pytest.raises(ApprovalStale):
        _decide(env, fresh, rec, sc.action_hash)
    assert _row(env, fresh, rec.approval_id)[0] == "REVOKED"


def test_request_is_refused_when_the_vector_is_already_stale(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        _bump_entity(c, fresh)
        c.commit()
    with pytest.raises(ApprovalStale):
        _request(env, sc, Clock())


def test_consume_is_one_shot_per_action_and_retry_reuse_needs_the_same_binding(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    clock = Clock()
    rec = _request(env, sc, clock)
    _decide(env, fresh, rec, sc.action_hash, clock=clock)
    worker = _store(env, "rf_worker", clock)
    first = asyncio.run(worker.consume(_ctx(fresh), rec.approval_id, ActionId(sc.action_id), sc.action_hash))
    again = asyncio.run(worker.consume(_ctx(fresh), rec.approval_id, ActionId(sc.action_id), sc.action_hash))
    assert first.status is ApprovalStatus.CONSUMED and again.revision == first.revision  # STM-P-09, no new revision
    with pytest.raises(ApprovalNotPending):
        asyncio.run(worker.consume(_ctx(fresh), rec.approval_id, ActionId(u()), sc.action_hash))
    api_store = _store(env, "rf_api", clock)  # the API role holds no consume privilege
    sc2 = _scenario(env, fresh, "70000")
    rec2 = _request(env, sc2, clock)
    app2 = _decide(env, fresh, rec2, sc2.action_hash, clock=clock)
    with pytest.raises(errors.InsufficientPrivilege):
        asyncio.run(api_store.consume(_ctx(fresh), app2.approval_id, ActionId(sc2.action_id), sc2.action_hash))


def test_concurrent_consume_yields_exactly_one_transition(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    clock = Clock()
    rec = _request(env, sc, clock)
    _decide(env, fresh, rec, sc.action_hash, clock=clock)

    async def race():  # type: ignore[no-untyped-def]
        calls = [
            _store(env, "rf_worker", clock).consume(_ctx(fresh), rec.approval_id, ActionId(sc.action_id), sc.action_hash)
            for _ in range(2)
        ]
        return await asyncio.gather(*calls, return_exceptions=True)

    results = asyncio.run(race())
    errors_ = [r for r in results if isinstance(r, BaseException)]
    assert all(isinstance(e, RevisionConflict | ApprovalNotPending) for e in errors_) or not errors_
    assert _row(env, fresh, rec.approval_id)[:2] == ("CONSUMED", 3)  # one CAS won, the other was a no-op or conflict


def test_revoke_requires_reason_and_current_revision(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)
    clock = Clock()
    rec = _request(env, sc, clock)
    api = _store(env, "rf_api", clock)
    ctx = _ctx(fresh, fresh.checker)
    with pytest.raises(RevisionConflict):
        asyncio.run(api.revoke(ctx, rec.approval_id, 5, "wrong revision"))
    out = asyncio.run(api.revoke(ctx, rec.approval_id, 1, "requester withdrew"))
    assert out.status is ApprovalStatus.REVOKED
    assert _count(env, "audit_events", fresh, "event_type = 'approval.revoked' AND action_id = %s", (sc.action_id,)) == 1


def test_another_tenant_can_neither_see_nor_change_an_approval(env):  # type: ignore[no-untyped-def]
    sc = _scenario(env, env.A)
    clock = Clock()
    rec = _request(env, sc, clock)
    api_b, worker_b = _store(env, "rf_api", clock), _store(env, "rf_worker", clock)
    ctx_b = _ctx(env.B, env.B.checker)
    with pytest.raises(NotFound):
        asyncio.run(api_b.decide(ctx_b, rec.approval_id, 1, Decision(True, sc.action_hash)))
    with pytest.raises(NotFound):
        asyncio.run(api_b.revoke(ctx_b, rec.approval_id, 1, "x"))
    with pytest.raises(NotFound):
        asyncio.run(api_b.effective_status(ctx_b, rec.approval_id))
    with pytest.raises(NotFound):
        asyncio.run(worker_b.expire(ctx_b, rec.approval_id))
    with pytest.raises(NotFound):
        asyncio.run(worker_b.consume(ctx_b, rec.approval_id, ActionId(sc.action_id), sc.action_hash))
    with pytest.raises(NotFound):  # B can not request an approval for A's action either
        asyncio.run(worker_b.request(ctx_b, sc.binding, dependency_entries=sc.entries))
    assert _row(env, env.A, rec.approval_id)[:2] == ("PENDING", 1)
    assert _count(env, "approval_decisions", env.A, "approval_id = %s", (rec.approval_id,)) == 0


def test_store_refuses_autocommit_connections(env, fresh):  # type: ignore[no-untyped-def]
    sc = _scenario(env, fresh)

    @asynccontextmanager
    async def autocommit_conn():  # type: ignore[no-untyped-def]
        async with await psycopg.AsyncConnection.connect(env.dsn["rf_worker"], autocommit=True) as c:
            yield c

    store = PgApprovalStore(autocommit_conn, Clock())
    with pytest.raises(RuntimeError, match="autocommit"):
        asyncio.run(store.request(_ctx(fresh), sc.binding, dependency_entries=sc.entries))

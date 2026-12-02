"""Approval repository (PORT-08, STM-P-01..10, STM-G-05).

Every transition is decided by the pure domain machine (`relayforge.domain.approval`). This module only loads
the row, supplies the current dependency and resource state, and persists the result with a compare-and-set on
`approvals.revision` in one explicit tenant transaction (A2-33). Concurrent decisions on the same revision
yield exactly one winner. The loser gets RevisionConflict.

Which database role runs a call decides what is allowed (DATA-GRANT matrix): `request` and `consume` need
rf_worker, `decide`, `revoke` and `expire` also work as rf_api.

Dependency currency (STM-G-05). The approval stores the vector entries it was bound to. The vector is current
when every entry still matches `dependency_versions` (state CURRENT, same revision number) and every bound
resource still has the bound `entities.current_revision_no`. The revocation epoch of the recomputed vector is
the maximum epoch of the stored entries, or the stored epoch for an empty vector.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from relayforge.application.ports.types import ActionBinding, ApprovalRecord, Decision, EffectiveApproval
from relayforge.domain.approval import Approval, ApprovalStatus
from relayforge.domain.errors import (
    ApprovalExpired,
    ApprovalStale,
    DomainError,
    NotFound,
    RevisionConflict,
    StateConflict,
)
from relayforge.domain.hashing import DependencyEntry, dependency_vector_hash
from relayforge.domain.ids import ActionId, ApprovalId, PrincipalId, TenantContext, TenantId

ConnectionFactory = Callable[[], AbstractAsyncContextManager["AsyncConnection[Any]"]]
Clock = Callable[[], datetime]

# A SHA-256 digest of this value is not computable, so it never equals a stored dependency vector hash.
NO_CURRENT_VECTOR = bytes(32)

_LIVE = (ApprovalStatus.PENDING, ApprovalStatus.APPROVED)
_SELECT = (
    "SELECT id, tenant_id, action_id, run_id, maker_principal_id, action_hash, hash_version, "
    "dependency_vector, dependency_vector_hash, revocation_epoch, bound_resources, expires_at, status, "
    "revision, consumed_logical_action_id, reason_code FROM approvals WHERE tenant_id = %s "
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class _Row:
    approval: Approval
    run_id: UUID
    entries: tuple[DependencyEntry, ...]
    revocation_epoch: int
    resources: tuple[tuple[UUID, int], ...]


@dataclass(frozen=True)
class _Audit:
    event_type: str
    actor_principal_id: UUID | None
    reason_code: str | None


class PgApprovalStore:
    """Implements `relayforge.application.ports.core.ApprovalStore` on PostgreSQL."""

    def __init__(self, connect: ConnectionFactory, clock: Clock = _utcnow) -> None:
        self._connect = connect
        self._clock = clock

    @asynccontextmanager
    async def _tx(self, ctx: TenantContext) -> Any:
        async with self._connect() as conn:
            if conn.autocommit:
                raise RuntimeError("repositories must not run in autocommit mode")
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(ctx.tenant_id),))
                yield conn

    # ------------------------------------------------------------------ request (STM-P-01)

    async def request(
        self,
        ctx: TenantContext,
        action: ActionBinding,
        *,
        dependency_entries: Sequence[DependencyEntry] = (),
        revocation_epoch: int = 1,
    ) -> ApprovalRecord:
        """Create a PENDING approval bound to the stored action hash, dependency vector and resources.

        `dependency_entries` and `revocation_epoch` are the vector that `action.dependency_vector_hash` was
        computed from. A hash that does not match, or a vector that is no longer current, is refused.
        """
        now = self._clock()
        entries = tuple(dependency_entries)
        async with self._tx(ctx) as conn:
            cur = await conn.execute(
                "SELECT a.canonical_hash, a.hash_version, a.dependency_vector_hash, a.status, r.requested_by "
                "FROM action_proposals a JOIN runs r ON r.tenant_id = a.tenant_id AND r.id = a.run_id "
                "WHERE a.tenant_id = %s AND a.id = %s AND a.run_id = %s",
                (ctx.tenant_id, action.action_id, action.run_id),
            )
            found = await cur.fetchone()
            if found is None:
                raise NotFound("action not found")
            stored_hash, hash_version, stored_dep_hash, action_status, maker = found
            if bytes(stored_hash) != action.action_hash:
                raise ApprovalStale("binding hash differs from the stored action hash")
            if bytes(stored_dep_hash) != action.dependency_vector_hash:
                raise ApprovalStale("binding dependency vector hash differs from the stored action")
            if action_status not in ("VALIDATED", "AWAITING_APPROVAL"):
                raise StateConflict(f"action is {action_status}, approval needs VALIDATED (STM-P-01)")
            if dependency_vector_hash(entries, revocation_epoch) != action.dependency_vector_hash:
                raise ApprovalStale("dependency entries do not produce the bound vector hash")
            resources = tuple((UUID(str(rid)), int(rev)) for rid, rev in action.bound_resources)
            if not await self._vector_current(conn, ctx.tenant_id, entries, revocation_epoch, resources):
                raise ApprovalStale("dependency vector or bound resources are not current")

            live = await conn.execute(
                _SELECT
                + "AND action_id = %s AND status IN ('PENDING','APPROVED') ORDER BY created_at DESC LIMIT 1",
                (ctx.tenant_id, action.action_id),
            )
            existing = await live.fetchone()
            if existing is not None:  # A2-09: re-entry never creates a second approval row
                row = _to_row(existing)
                if row.approval.action_hash == action.action_hash:
                    return _record(row.approval)

            approval = Approval.request(
                ctx,
                ApprovalId(uuid4()),
                ActionId(action.action_id),
                PrincipalId(maker),
                action.action_hash,
                action.dependency_vector_hash,
                action.expires_at,
                now,
            )
            await conn.execute(
                "INSERT INTO approvals (tenant_id, id, action_id, run_id, status, action_hash, hash_version, "
                "bound_resources, dependency_vector, dependency_vector_hash, revocation_epoch, "
                "maker_principal_id, scope, expires_at) "
                "VALUES (%s, %s, %s, %s, 'PENDING', %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    ctx.tenant_id,
                    approval.id,
                    action.action_id,
                    action.run_id,
                    action.action_hash,
                    hash_version,
                    Jsonb(_resources_doc(resources)),
                    Jsonb(_entries_doc(entries)),
                    action.dependency_vector_hash,
                    revocation_epoch,
                    maker,
                    Jsonb({}),
                    action.expires_at,
                ),
            )
            await self._audit(conn, ctx, approval, action.run_id, _Audit("approval.requested", None, None))
            return _record(approval)

    # ------------------------------------------------------------------ decide (STM-P-02, STM-P-03)

    async def decide(
        self, ctx: TenantContext, approval_id: UUID, expected_revision: int, decision: Decision
    ) -> ApprovalRecord:
        if ctx.principal_id is None:
            raise ApprovalStale("a decision needs an authenticated reviewer")
        now = self._clock()
        late: DomainError | None = None
        record: ApprovalRecord | None = None
        async with self._tx(ctx) as conn:
            row = await self._load(conn, ctx, approval_id)
            current = await self._current_hash(conn, ctx.tenant_id, row)
            late = await self._persist_if_unusable(conn, ctx, row, now, current, expected_revision)
            if late is None:
                updated = row.approval.decide(
                    ctx,
                    reviewer=ctx.principal_id,
                    approve=decision.approve,
                    expected_revision=expected_revision,
                    action_hash=decision.action_hash,
                    now=now,
                    current_dependency_hash=current,
                    reason=decision.reason,
                )
                kind = "APPROVE" if decision.approve else "REJECT"
                await self._write(
                    conn, ctx, row, updated, kind, ctx.principal_id, decision.reason, signal=True
                )
                record = _record(updated)
        if late is not None:
            raise late
        if record is None:
            raise RuntimeError("approval decision produced no record")
        return record

    # ------------------------------------------------------------------ expire (STM-P-04, STM-P-10)

    async def expire(self, ctx: TenantContext, approval_id: UUID) -> ApprovalRecord:
        now = self._clock()
        async with self._tx(ctx) as conn:
            row = await self._load(conn, ctx, approval_id)
            updated = row.approval.expire(now)
            await self._write(conn, ctx, row, updated, "EXPIRE", None, "APPROVAL_EXPIRED")
            return _record(updated)

    # ------------------------------------------------------------------ revoke (STM-P-05, STM-P-08)

    async def revoke(
        self, ctx: TenantContext, approval_id: UUID, expected_revision: int, reason: str
    ) -> ApprovalRecord:
        async with self._tx(ctx) as conn:
            row = await self._load(conn, ctx, approval_id)
            updated = row.approval.revoke(ctx, expected_revision=expected_revision, reason=reason)
            await self._write(conn, ctx, row, updated, "REVOKE", ctx.principal_id, reason, signal=True)
            return _record(updated)

    # ------------------------------------------------------------------ consume (STM-P-06, STM-P-09)

    async def consume(
        self, ctx: TenantContext, approval_id: UUID, logical_action_id: ActionId, action_hash: bytes
    ) -> ApprovalRecord:
        now = self._clock()
        late: DomainError | None = None
        record: ApprovalRecord | None = None
        async with self._tx(ctx) as conn:
            row = await self._load(conn, ctx, approval_id)
            current = await self._current_hash(conn, ctx.tenant_id, row)
            appr = row.approval
            if appr.can_reuse_for_retry(
                logical_action_id=logical_action_id,
                action_hash=action_hash,
                now=now,
                current_dependency_hash=current,
            ):
                return _record(appr)  # STM-P-09, no state change
            late = await self._persist_if_unusable(conn, ctx, row, now, current, appr.revision)
            if late is None:
                updated = appr.consume(
                    ctx,
                    logical_action_id=logical_action_id,
                    action_hash=action_hash,
                    expected_revision=appr.revision,
                    now=now,
                    current_dependency_hash=current,
                )
                await self._write(conn, ctx, row, updated, None, None, None, consumed_at=now)
                record = _record(updated)
        if late is not None:
            raise late
        if record is None:
            raise RuntimeError("approval decision produced no record")
        return record

    # ------------------------------------------------------------------ effective status (STM-G-05)

    async def effective_status(self, ctx: TenantContext, approval_id: UUID) -> EffectiveApproval:
        now = self._clock()
        async with self._tx(ctx) as conn:
            row = await self._load(conn, ctx, approval_id)
            current = await self._current_hash(conn, ctx.tenant_id, row)
            return EffectiveApproval(
                approval_id=approval_id,
                status=row.approval.effective_status(now, current),
                expires_at=row.approval.expires_at,
                dependency_vector_current=current == row.approval.dependency_vector_hash,
            )

    # ------------------------------------------------------------------ internals

    async def _load(self, conn: AsyncConnection[Any], ctx: TenantContext, approval_id: UUID) -> _Row:
        cur = await conn.execute(_SELECT + "AND id = %s", (ctx.tenant_id, approval_id))
        found = await cur.fetchone()
        if found is None:  # RLS hides other tenants, the explicit predicate repeats it (INV-18)
            raise NotFound("approval not found")
        return _to_row(found)

    async def _current_hash(self, conn: AsyncConnection[Any], tenant_id: UUID, row: _Row) -> bytes:
        ok = await self._vector_current(conn, tenant_id, row.entries, row.revocation_epoch, row.resources)
        if not ok:
            return NO_CURRENT_VECTOR
        epochs = await self._epochs(conn, tenant_id, row.entries)
        epoch = max(epochs) if epochs else row.revocation_epoch
        return dependency_vector_hash(row.entries, epoch)

    async def _epochs(
        self, conn: AsyncConnection[Any], tenant_id: UUID, entries: Sequence[DependencyEntry]
    ) -> list[int]:
        out: list[int] = []
        for e in entries:
            cur = await conn.execute(
                "SELECT revocation_epoch FROM dependency_versions "
                "WHERE tenant_id = %s AND dep_type = %s AND dep_id = %s",
                (tenant_id, e.dep_type, e.dep_id),
            )
            found = await cur.fetchone()
            if found is not None:
                out.append(int(found[0]))
        return out

    async def _vector_current(
        self,
        conn: AsyncConnection[Any],
        tenant_id: UUID,
        entries: Sequence[DependencyEntry],
        revocation_epoch: int,
        resources: Sequence[tuple[UUID, int]],
    ) -> bool:
        for e in entries:
            cur = await conn.execute(
                "SELECT current_revision_no, state FROM dependency_versions "
                "WHERE tenant_id = %s AND dep_type = %s AND dep_id = %s",
                (tenant_id, e.dep_type, e.dep_id),
            )
            found = await cur.fetchone()
            if found is None or found[1] != "CURRENT" or int(found[0]) != e.revision_no:
                return False
        if entries and max(await self._epochs(conn, tenant_id, entries)) != revocation_epoch:
            return False
        for entity_id, revision_no in resources:
            cur = await conn.execute(
                "SELECT current_revision_no, tombstoned FROM entities WHERE tenant_id = %s AND id = %s",
                (tenant_id, entity_id),
            )
            found = await cur.fetchone()
            if found is None or found[1] or int(found[0]) != revision_no:
                return False
        return True

    async def _persist_if_unusable(
        self,
        conn: AsyncConnection[Any],
        ctx: TenantContext,
        row: _Row,
        now: datetime,
        current: bytes,
        expected_revision: int,
    ) -> DomainError | None:
        """Persist expiry (STM-P-04) or dependency invalidation (STM-P-07) found at the time of use.

        Returns the error the caller raises after the transaction commits, so the state change is kept.
        A caller holding a stale revision gets RevisionConflict and changes nothing.
        """
        appr = row.approval
        if appr.status not in (*_LIVE, ApprovalStatus.CONSUMED):
            return None
        if appr.revision != expected_revision:
            return None  # the domain method reports the conflict
        if now >= appr.expires_at:
            updated = appr.expire(now)
            await self._write(conn, ctx, row, updated, "EXPIRE", None, "APPROVAL_EXPIRED")
            return ApprovalExpired("approval expired")
        if appr.status in _LIVE and current != appr.dependency_vector_hash:
            updated = appr.invalidate()
            await self._write(conn, ctx, row, updated, "INVALIDATE", None, "DEPENDENCY_CHANGED")
            return ApprovalStale("dependency vector changed, approval revoked")
        return None

    async def _write(
        self,
        conn: AsyncConnection[Any],
        ctx: TenantContext,
        row: _Row,
        updated: Approval,
        decision_kind: str | None,
        actor: UUID | None,
        reason: str | None,
        *,
        signal: bool = False,
        consumed_at: datetime | None = None,
    ) -> None:
        """CAS update of the approval, then the decision row, audit event and outbox signal in the same Tx."""
        old = row.approval
        if consumed_at is not None:
            cur = await conn.execute(
                "UPDATE approvals SET status = %s, consumed_logical_action_id = %s, consumed_at = %s, "
                "revision = revision + 1, updated_at = now() "
                "WHERE tenant_id = %s AND id = %s AND revision = %s RETURNING revision",
                (
                    updated.status.value,
                    updated.consumed_logical_action_id,
                    consumed_at,
                    ctx.tenant_id,
                    old.id,
                    old.revision,
                ),
            )
        else:
            cur = await conn.execute(
                "UPDATE approvals SET status = %s, reason_code = %s, revision = revision + 1, "
                "updated_at = now() "
                "WHERE tenant_id = %s AND id = %s AND revision = %s RETURNING revision",
                (updated.status.value, updated.reason_code, ctx.tenant_id, old.id, old.revision),
            )
        if await cur.fetchone() is None:
            raise RevisionConflict(f"approval {old.id} is no longer at revision {old.revision}")
        if decision_kind is not None:
            human = actor is not None
            await conn.execute(
                "INSERT INTO approval_decisions (tenant_id, id, approval_id, decision, actor_kind, "
                "actor_principal_id, maker_principal_id, expected_approval_revision, bound_action_hash, "
                "reason, reason_code) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    ctx.tenant_id,
                    uuid4(),
                    old.id,
                    decision_kind,
                    "HUMAN" if human else "SYSTEM",
                    actor,
                    old.maker,
                    old.revision,
                    old.action_hash,
                    reason if human else None,
                    updated.reason_code if updated.status is not ApprovalStatus.APPROVED else None,
                ),
            )
        event = {
            "APPROVE": "approval.approved",
            "REJECT": "approval.rejected",
            "REVOKE": "approval.revoked",
            "EXPIRE": "approval.expired",
            "INVALIDATE": "approval.revoked",
            None: "approval.consumed",
        }[decision_kind]
        await self._audit(
            conn, ctx, updated, row.run_id, _Audit(event, actor, None if actor else updated.reason_code)
        )
        if signal:
            await conn.execute(
                "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, subject_type, subject_id, "
                "ref_id, payload, state) VALUES (%s, %s, %s, 'SIGNAL_APPROVAL_DECISION', %s, 'ACTION', %s, "
                "%s, %s, 'PENDING')",
                (
                    ctx.tenant_id,
                    uuid4(),
                    row.run_id,
                    f"rf-run-{ctx.tenant_id}-{row.run_id}",
                    old.action_id,
                    old.id,
                    Jsonb({"decision": decision_kind, "approval_revision": updated.revision}),
                ),
            )

    async def _audit(
        self, conn: AsyncConnection[Any], ctx: TenantContext, approval: Approval, run_id: UUID, a: _Audit
    ) -> None:
        data = json.dumps({"approval_id": str(approval.id), "approval_revision": approval.revision})
        await conn.execute(
            "INSERT INTO audit_events (tenant_id, id, run_id, action_id, event_type, actor_kind, "
            "actor_principal_id, decision, reason_code, request_id, data) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 'N_A', %s, %s, %s::jsonb)",
            (
                ctx.tenant_id,
                uuid4(),
                run_id,
                approval.action_id,
                a.event_type,
                "HUMAN" if a.actor_principal_id else "SYSTEM",
                a.actor_principal_id,
                a.reason_code,
                ctx.request_id,
                data,
            ),
        )


def _record(a: Approval) -> ApprovalRecord:
    return ApprovalRecord(approval_id=a.id, status=a.status, revision=a.revision, action_hash=a.action_hash)


def _resources_doc(resources: Sequence[tuple[UUID, int]]) -> list[dict[str, object]]:
    return [{"entity_id": str(i), "revision_no": r} for i, r in sorted(resources, key=lambda t: str(t[0]))]


def _entries_doc(entries: Sequence[DependencyEntry]) -> list[dict[str, object]]:
    return [
        {"dep_type": e.dep_type, "dep_id": e.dep_id, "revision_no": e.revision_no}
        for e in sorted(entries, key=lambda e: (e.dep_type, e.dep_id))
    ]


def _to_row(r: tuple[Any, ...]) -> _Row:
    (
        id_,
        tenant,
        action_id,
        run_id,
        maker,
        a_hash,
        _hv,
        vector,
        dep_hash,
        epoch,
        resources,
        expires,
        status,
        revision,
        consumed,
        reason,
    ) = r
    entries = tuple(DependencyEntry(v["dep_type"], v["dep_id"], int(v["revision_no"])) for v in vector)
    res = tuple((UUID(v["entity_id"]), int(v["revision_no"])) for v in resources)
    approval = Approval(
        id=ApprovalId(id_),
        tenant_id=TenantId(tenant),
        action_id=ActionId(action_id),
        maker=PrincipalId(maker),
        action_hash=bytes(a_hash),
        dependency_vector_hash=bytes(dep_hash),
        expires_at=expires,
        status=ApprovalStatus(status),
        revision=int(revision),
        consumed_logical_action_id=ActionId(consumed) if consumed else None,
        reason_code=reason,
    )
    return _Row(approval, run_id, entries, int(epoch), res)


__all__ = ["NO_CURRENT_VECTOR", "ConnectionFactory", "PgApprovalStore"]

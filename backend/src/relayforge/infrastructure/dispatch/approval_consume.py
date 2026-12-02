"""Approval consumption inside the DSP-03 claim transaction (STM-P-06, STM-P-09, DSP-11).

The domain machine decides (`relayforge.domain.approval`). This module loads the approval row with a row lock,
recomputes the dependency vector from the entries the approval was bound to, and persists the outcome with a
compare-and-set on `approvals.revision`, all on the caller's connection. It never opens its own transaction, so
consumption commits or rolls back together with the claim.

Same currency rules as `PgApprovalStore`: every entry still CURRENT at its bound revision, the maximum revocation
epoch of the entries equals the bound epoch, every bound resource still at its bound entity revision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from relayforge.domain.approval import Approval, ApprovalStatus
from relayforge.domain.errors import ApprovalExpired, ApprovalStale, DomainError, NotFound
from relayforge.domain.hashing import DependencyEntry, dependency_vector_hash
from relayforge.domain.ids import ActionId, ApprovalId, PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.approvals.repository import NO_CURRENT_VECTOR

Conn = Any
_LIVE = (ApprovalStatus.PENDING, ApprovalStatus.APPROVED)


@dataclass(frozen=True)
class ConsumeOutcome:
    """`error` is set when the approval cannot be used. The state change that explains it (EXPIRED, REVOKED) is
    already written on the connection, so the caller commits and reports DENIED."""

    error: DomainError | None
    reused: bool = False


@dataclass(frozen=True)
class _Loaded:
    approval: Approval
    run_id: UUID
    entries: tuple[DependencyEntry, ...]
    epoch: int
    resources: tuple[tuple[UUID, int], ...]


def _load(conn: Conn, tenant_id: UUID, approval_id: UUID, *, lock: bool) -> _Loaded:
    row = conn.execute(
        "SELECT id, tenant_id, action_id, run_id, maker_principal_id, action_hash, dependency_vector, "
        "dependency_vector_hash, revocation_epoch, bound_resources, expires_at, status, revision, "
        "consumed_logical_action_id, reason_code FROM approvals WHERE tenant_id = %s AND id = %s"
        + (" FOR UPDATE" if lock else ""),
        (tenant_id, approval_id),
    ).fetchone()
    if row is None:
        raise NotFound("approval not found")
    (id_, tenant, action_id, run_id, maker, a_hash, vector, dep_hash, epoch, resources, expires, status,
     revision, consumed, reason) = row  # fmt: skip
    approval = Approval(
        id=ApprovalId(id_), tenant_id=TenantId(tenant), action_id=ActionId(action_id), maker=PrincipalId(maker),
        action_hash=bytes(a_hash), dependency_vector_hash=bytes(dep_hash), expires_at=expires,
        status=ApprovalStatus(status), revision=int(revision),
        consumed_logical_action_id=ActionId(consumed) if consumed else None, reason_code=reason,
    )  # fmt: skip
    return _Loaded(
        approval,
        run_id,
        tuple(DependencyEntry(v["dep_type"], v["dep_id"], int(v["revision_no"])) for v in vector),
        int(epoch),
        tuple((UUID(v["entity_id"]), int(v["revision_no"])) for v in resources),
    )


def current_vector_hash(conn: Conn, tenant_id: UUID, loaded: _Loaded) -> bytes:
    """The dependency vector hash as of now, or a hash that matches nothing when any part is not current."""
    epochs: list[int] = []
    for e in loaded.entries:
        found = conn.execute(
            "SELECT current_revision_no, state, revocation_epoch FROM dependency_versions "
            "WHERE tenant_id = %s AND dep_type = %s AND dep_id = %s",
            (tenant_id, e.dep_type, e.dep_id),
        ).fetchone()
        if found is None or found[1] != "CURRENT" or int(found[0]) != e.revision_no:
            return NO_CURRENT_VECTOR
        epochs.append(int(found[2]))
    if epochs and max(epochs) != loaded.epoch:
        return NO_CURRENT_VECTOR
    for entity_id, revision_no in loaded.resources:
        found = conn.execute(
            "SELECT current_revision_no, tombstoned FROM entities WHERE tenant_id = %s AND id = %s",
            (tenant_id, entity_id),
        ).fetchone()
        if found is None or found[1] or int(found[0]) != revision_no:
            return NO_CURRENT_VECTOR
    return dependency_vector_hash(loaded.entries, max(epochs) if epochs else loaded.epoch)


def _audit(
    conn: Conn, tenant_id: UUID, run_id: UUID, a: Approval, event_type: str, reason: str | None
) -> None:
    conn.execute(
        "INSERT INTO audit_events (tenant_id, id, run_id, action_id, event_type, actor_kind, decision, "
        "reason_code, data) VALUES (%s, %s, %s, %s, %s, 'SYSTEM', 'N_A', %s, %s)",
        (tenant_id, uuid4(), run_id, a.action_id, event_type, reason,
         Jsonb({"approval_id": str(a.id), "approval_revision": a.revision})),
    )  # fmt: skip


def _write(
    conn: Conn, tenant_id: UUID, loaded: _Loaded, new: Approval, event_type: str, now: datetime
) -> None:
    old = loaded.approval
    cur = conn.execute(
        "UPDATE approvals SET status = %s, reason_code = %s, consumed_logical_action_id = %s, consumed_at = %s, "
        "revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s AND revision = %s",
        (new.status.value, new.reason_code, new.consumed_logical_action_id,
         now if new.status is ApprovalStatus.CONSUMED else None, tenant_id, old.id, old.revision),
    )  # fmt: skip
    if cur.rowcount != 1:
        raise ApprovalStale("approval changed concurrently")  # CAS lost, the caller reports DENIED
    if event_type != "approval.consumed":
        conn.execute(
            "INSERT INTO approval_decisions (tenant_id, id, approval_id, decision, actor_kind, "
            "maker_principal_id, expected_approval_revision, bound_action_hash, reason_code) "
            "VALUES (%s, %s, %s, %s, 'SYSTEM', %s, %s, %s, %s)",
            (tenant_id, uuid4(), old.id, "EXPIRE" if event_type == "approval.expired" else "INVALIDATE",
             old.maker, old.revision, old.action_hash, new.reason_code),
        )  # fmt: skip
    _audit(conn, tenant_id, loaded.run_id, new, event_type, new.reason_code)


def consume_approval(
    conn: Conn, tenant_id: UUID, approval_id: UUID, action_id: UUID, action_hash: bytes, now: datetime
) -> ConsumeOutcome:
    """Consume (first claim) or reuse (retry of the same logical action) the approval on `conn`.

    Checks the exact action hash, the dependency vector and the revocation epoch. Fails closed: any difference
    is an error outcome and nothing is consumed."""
    ctx = TenantContext(TenantId(tenant_id), None, f"consume:{action_id}")
    loaded = _load(conn, tenant_id, approval_id, lock=True)
    appr = loaded.approval
    if appr.action_id != action_id:
        return ConsumeOutcome(ApprovalStale("approval is bound to a different logical action"))  # DSP-11
    current = current_vector_hash(conn, tenant_id, loaded)
    if appr.can_reuse_for_retry(
        logical_action_id=ActionId(action_id),
        action_hash=action_hash,
        now=now,
        current_dependency_hash=current,
    ):
        return ConsumeOutcome(None, reused=True)
    try:
        if appr.status in (*_LIVE, ApprovalStatus.CONSUMED) and now >= appr.expires_at:
            _write(conn, tenant_id, loaded, appr.expire(now), "approval.expired", now)
            return ConsumeOutcome(ApprovalExpired("approval expired"))
        if appr.status in _LIVE and current != appr.dependency_vector_hash:
            _write(conn, tenant_id, loaded, appr.invalidate(), "approval.revoked", now)
            return ConsumeOutcome(ApprovalStale("dependency vector changed, approval revoked"))
        updated = appr.consume(
            ctx, logical_action_id=ActionId(action_id), action_hash=action_hash,
            expected_revision=appr.revision, now=now, current_dependency_hash=current,
        )  # fmt: skip
        _write(conn, tenant_id, loaded, updated, "approval.consumed", now)
    except DomainError as exc:
        return ConsumeOutcome(exc)
    return ConsumeOutcome(None)


__all__ = ["ConsumeOutcome", "consume_approval", "current_vector_hash"]

"""Activation store (TASK-37): publish, revoke, material-change invalidation, expiry sweep.

Roles (DATA grant matrix): `publish`, `revoke` and `record_dependency_change` run as rf_api (STM-V-01,
STM-V-03).
`sweep` runs as rf_worker (STM-V-02, STM-V-04). rf_worker cannot bump `activations.revision`, so a store built
with `bump_revision=False` changes the stored status with a compare-and-set on the previous status instead.

One invalidation (`_end`) does, in the caller's transaction:
  1. the activation moves to STALE, REVOKED or EXPIRED through the pure domain table (STM-V-02..04);
  2. the ACTIVATION dependency entry moves to a new revision and state REVOKED, so every vector that lists it
     is stale by the existing synchronous version check (approvals, context envelopes);
  3. the revocation epoch of the tenant increases, so a claim made earlier re-evaluates (DSP-05);
  4. live approvals of the contract revision are revoked with a SYSTEM `INVALIDATE` decision (STM-P-07);
  5. an `invalidation_log` row and a SIGNAL_INVALIDATION outbox row per live run tell in-flight runs to
     rebuild their context and plan (REC-08, STM-X, LLD 14.8);
  6. audit and tenant events record the change.
Expiry is not a revocation: it does not bump the epoch.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pgerr
from psycopg.types.json import Jsonb

from relayforge.application.activation import (
    ActivationDrift,
    ActivatorNotAuthorized,
    build_manifest,
    check_evidence,
)
from relayforge.application.evaluation.grading import grader_hash
from relayforge.domain.activation import ActivationEvent, ActivationStatus
from relayforge.domain.approval import Approval, ApprovalStatus
from relayforge.domain.errors import ActivationStale, NotFound, StateConflict
from relayforge.domain.hashing import HASH_VERSION
from relayforge.domain.ids import ActionId, ApprovalId, PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.activation.enforcement import (
    COLUMNS,
    NO_MANIFEST,
    StoredActivation,
    effective,
    to_stored,
)
from relayforge.infrastructure.activation.loader import load_inputs
from relayforge.infrastructure.db.tenant_context import tenant_transaction

Connect = Callable[[], AbstractContextManager["psycopg.Connection[Any]"]]
Clock = Callable[[], datetime]
PUBLISH_PERMISSION = "activation:publish"
REVOKE_PERMISSION = "activation:revoke"
_TERMINAL_RUNS = ("COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED")


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class PublishRequest:
    contract_revision_id: UUID
    eval_run_id: UUID
    expires_at: datetime


@dataclass(frozen=True)
class PublishedActivation:
    activation_id: UUID
    manifest_hash: bytes
    revision: int
    revocation_epoch: int


@dataclass(frozen=True)
class SweepResult:
    expired: int
    stale: int
    envelopes_invalidated: int


class PgActivationStore:
    def __init__(self, connect: Connect, clock: Clock = _utcnow, *, bump_revision: bool = True) -> None:
        self._connect = connect
        self._clock = clock
        self._bump = bump_revision

    # ------------------------------------------------------------------ publish (STM-V-01), rf_api

    def publish(self, ctx: TenantContext, req: PublishRequest) -> PublishedActivation:
        approver = ctx.principal_id
        now = self._clock()
        if approver is None:
            raise ActivatorNotAuthorized("an activation needs an authenticated activator")
        if req.expires_at <= now:
            raise StateConflict("the activation would already be expired")
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            inputs, evidence, current_dataset = load_inputs(
                conn,
                ctx.tenant_id,
                req.contract_revision_id,
                req.eval_run_id,
                approver,
                req.expires_at,
                lock=True,
            )
            self._authorize(conn, ctx.tenant_id, approver, PUBLISH_PERMISSION, inputs.contract.contract_id)
            check_evidence(
                evidence,
                contract_revision_id=req.contract_revision_id,
                approver=approver,
                current_dataset_hash=current_dataset,
                current_grader_hash=grader_hash(),
            )
            built = build_manifest(inputs)
            act_id = uuid4()
            try:
                with conn.transaction():  # a savepoint, so the unique violation leaves the transaction usable
                    conn.execute(
                        "INSERT INTO activations (tenant_id, id, contract_revision_id, scope, "
                        "scope_hash, manifest, "
                        "manifest_hash, hash_version, version_vector, version_vector_hash, "
                        "revocation_epoch, status, "
                        "eval_run_id, approver_principal_id, expires_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'ACTIVE', %s, %s, %s)",
                        (
                            ctx.tenant_id,
                            act_id,
                            req.contract_revision_id,
                            Jsonb(built.scope),
                            built.scope_hash,
                            Jsonb(built.manifest),
                            built.manifest_hash,
                            HASH_VERSION,
                            Jsonb(json.loads(json.dumps(built.version_vector(), default=str))),
                            built.vector_hash,
                            built.revocation_epoch,
                            req.eval_run_id,
                            approver,
                            req.expires_at,
                        ),
                    )
            except pgerr.UniqueViolation as exc:
                raise StateConflict("an identical activation is already ACTIVE") from exc
            for cap in built.capability_ids:
                conn.execute(
                    "INSERT INTO activation_capabilities (tenant_id, activation_id, capability_id) "
                    "VALUES (%s, %s, %s)",
                    (ctx.tenant_id, act_id, cap),
                )
            conn.execute(
                "INSERT INTO dependency_versions (tenant_id, dep_type, dep_id, current_revision_id, "
                "current_revision_no, revocation_epoch, state) VALUES (%s, 'ACTIVATION', %s, %s, 1, %s, "
                "'CURRENT')",
                (ctx.tenant_id, act_id, act_id, built.revocation_epoch),
            )
            self._audit(conn, ctx, "activation.published", approver, None, {"activation_id": str(act_id)})
            self._tenant_event(conn, ctx, act_id, {"status": "ACTIVE"})
            return PublishedActivation(act_id, built.manifest_hash, 1, built.revocation_epoch)

    # ------------------------------------------------------------------ revoke (STM-V-03), rf_api

    def revoke(
        self, ctx: TenantContext, activation_id: UUID, expected_revision: int, reason: str
    ) -> StoredActivation:
        if ctx.principal_id is None or not reason.strip():
            raise ActivatorNotAuthorized("revocation needs an authenticated principal and a reason")
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            act = self._load(conn, ctx, activation_id)
            self._authorize(conn, ctx.tenant_id, ctx.principal_id, REVOKE_PERMISSION, None)
            return self._end(
                conn,
                ctx,
                act,
                ActivationEvent.REVOKED,
                expected_revision,
                reason[:500],
                actor=ctx.principal_id,
                bump_epoch=True,
            )

    # ------------------------------------------------------------------ material change (STM-V-02), publisher

    def record_dependency_change(
        self,
        ctx: TenantContext,
        dep_type: str,
        dep_id: UUID,
        *,
        new_revision_no: int,
        new_revision_id: UUID | None = None,
        revoked: bool = False,
        cause: str = "DEPENDENCY_CHANGED",
    ) -> list[UUID]:
        """A bound object changed (new connector revision, policy, privacy, model, prompt, contract,
        capability).

        In one transaction: the dependency revision advances (and the epoch, when `revoked`), every
        approval that
        lists the dependency is revoked, and every ACTIVE activation whose vector lists it becomes STALE with
        the changed fields as the reason. Returns the stale activation ids."""
        stale: list[UUID] = []
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            row = conn.execute(
                "UPDATE dependency_versions SET current_revision_no = %s, current_revision_id = %s, "
                "revocation_epoch = revocation_epoch + %s, state = %s, updated_at = now() "
                "WHERE tenant_id = %s AND dep_type = %s AND dep_id = %s RETURNING revocation_epoch",
                (
                    new_revision_no,
                    new_revision_id,
                    1 if revoked else 0,
                    "REVOKED" if revoked else "CURRENT",
                    ctx.tenant_id,
                    dep_type,
                    dep_id,
                ),
            ).fetchone()
            if row is None:
                raise NotFound("dependency not found")
            if revoked:
                conn.execute(
                    "UPDATE tenants SET revocation_epoch = revocation_epoch + 1 WHERE id = %s",
                    (ctx.tenant_id,),
                )
            conn.execute(
                "INSERT INTO invalidation_log (tenant_id, id, dep_type, dep_id, new_revision_no, cause_type) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (ctx.tenant_id, uuid4(), dep_type, dep_id, new_revision_no, cause),
            )
            self._revoke_approvals(
                conn,
                ctx,
                "a.dependency_vector @> %s::jsonb",
                (json.dumps([{"dep_type": dep_type, "dep_id": str(dep_id)}]),),
            )
            rows = conn.execute(
                f"SELECT {COLUMNS} FROM activations WHERE tenant_id = %s AND status = 'ACTIVE' "  # noqa: S608
                "AND version_vector -> 'entries' @> %s::jsonb FOR UPDATE",
                (ctx.tenant_id, json.dumps([{"dep_type": dep_type, "dep_id": str(dep_id)}])),
            ).fetchall()
            for raw in rows:
                act = to_stored(raw)
                _, changed = effective(conn, act, self._clock())
                reason = ",".join(changed) or f"{dep_type}:{dep_id}"
                self._end(
                    conn,
                    ctx,
                    act,
                    ActivationEvent.DEPENDENCY_CHANGED,
                    act.revision,
                    reason[:500],
                    actor=None,
                    bump_epoch=False,
                )
                stale.append(act.id)
        return stale

    # ------------------------------------------------------------------ sweep (STM-V-02, STM-V-04), rf_worker

    def sweep(self, ctx: TenantContext) -> SweepResult:
        now = self._clock()
        expired = stale = envelopes = 0
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            rows = conn.execute(
                f"SELECT {COLUMNS} FROM activations WHERE tenant_id = %s AND status IN ('ACTIVE','STALE') "  # noqa: S608
                "ORDER BY created_at FOR UPDATE",
                (ctx.tenant_id,),
            ).fetchall()
            for raw in rows:
                act = to_stored(raw)
                if now >= act.expires_at:
                    self._end(
                        conn,
                        ctx,
                        act,
                        ActivationEvent.EXPIRED,
                        act.revision,
                        "EXPIRED",
                        actor=None,
                        bump_epoch=False,
                    )
                    expired += 1
                elif act.status == "ACTIVE":
                    status, changed = effective(conn, act, now)
                    if status is ActivationStatus.STALE:
                        self._end(
                            conn,
                            ctx,
                            act,
                            ActivationEvent.DEPENDENCY_CHANGED,
                            act.revision,
                            (",".join(changed) or "manifest")[:500],
                            actor=None,
                            bump_epoch=False,
                        )
                        stale += 1
            envelopes = self._invalidate_envelopes(conn, ctx)
        return SweepResult(expired, stale, envelopes)

    # ------------------------------------------------------------------ reads

    def effective_status(self, ctx: TenantContext, activation_id: UUID) -> tuple[ActivationStatus, list[str]]:
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            return effective(conn, self._load(conn, ctx, activation_id), self._clock())

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _load(conn: psycopg.Connection[Any], ctx: TenantContext, activation_id: UUID) -> StoredActivation:
        row = conn.execute(
            f"SELECT {COLUMNS} FROM activations WHERE tenant_id = %s AND id = %s FOR UPDATE",  # noqa: S608
            (ctx.tenant_id, activation_id),
        ).fetchone()
        if row is None:
            raise NotFound("activation not found")
        return to_stored(row)

    @staticmethod
    def _authorize(
        conn: psycopg.Connection[Any],
        tenant_id: UUID,
        principal: UUID,
        permission: str,
        contract_id: UUID | None,
    ) -> None:
        row = conn.execute(
            "SELECT 1 FROM principals p JOIN grants g ON g.tenant_id = p.tenant_id AND g.principal_id = p.id "
            "WHERE p.tenant_id = %s AND p.id = %s AND p.status = 'ACTIVE' AND p.kind = 'HUMAN' "
            "AND g.permission = %s AND g.status = 'ACTIVE' AND (g.expires_at IS NULL OR g.expires_at > "
            "now()) "
            "AND (g.resource_id IS NULL OR g.resource_id = %s) LIMIT 1",
            (tenant_id, principal, permission, contract_id),
        ).fetchone()
        if row is None:
            raise ActivatorNotAuthorized(f"the principal does not hold {permission}")

    def _end(
        self,
        conn: psycopg.Connection[Any],
        ctx: TenantContext,
        act: StoredActivation,
        event: ActivationEvent,
        expected_revision: int,
        reason: str,
        *,
        actor: UUID | None,
        bump_epoch: bool,
    ) -> StoredActivation:
        new = act.domain().apply(ctx, event, expected_revision=expected_revision)  # raises on an illegal move
        status = new.status.value
        sets = ["status = %s", "stale_reason = %s"]
        params: list[Any] = [status, reason]
        if new.status is ActivationStatus.REVOKED:
            sets += ["revoked_by = %s", "revoked_at = now()", "revoke_reason = %s"]
            params += [actor, reason]
        if self._bump:
            sets += ["revision = revision + 1", "updated_at = now()"]
        cur = conn.execute(
            f"UPDATE activations SET {', '.join(sets)} WHERE tenant_id = %s AND id = %s AND revision = %s",  # noqa: S608
            (*params, ctx.tenant_id, act.id, act.revision),
        )
        if cur.rowcount != 1:
            raise ActivationStale("activation changed concurrently")
        dep = conn.execute(
            "UPDATE dependency_versions SET current_revision_no = current_revision_no + 1, state = "
            "'REVOKED', "
            "revocation_epoch = revocation_epoch + %s, updated_at = now() "
            "WHERE tenant_id = %s AND dep_type = 'ACTIVATION' AND dep_id = %s "
            "RETURNING current_revision_no",
            (1 if bump_epoch else 0, ctx.tenant_id, act.id),
        ).fetchone()
        if bump_epoch:
            conn.execute(
                "UPDATE tenants SET revocation_epoch = revocation_epoch + 1 WHERE id = %s", (ctx.tenant_id,)
            )
        conn.execute(
            "INSERT INTO invalidation_log (tenant_id, id, dep_type, dep_id, old_revision_no, "
            "new_revision_no, "
            "cause_type, cause_ref) VALUES (%s, %s, 'ACTIVATION', %s, %s, %s, %s, %s)",
            (
                ctx.tenant_id,
                uuid4(),
                act.id,
                None if dep is None else int(dep[0]) - 1,
                1 if dep is None else int(dep[0]),
                f"ACTIVATION_{status}",
                act.id,
            ),
        )
        self._revoke_approvals(conn, ctx, "r.contract_revision_id = %s", (act.contract_revision_id,))
        self._signal_runs(conn, ctx, act.contract_revision_id)
        self._audit(
            conn,
            ctx,
            f"activation.{status.lower()}",
            actor,
            reason[:64] if event is not ActivationEvent.REVOKED else "REVOKED",
            {"activation_id": str(act.id), "changed": reason[:300]},
        )
        self._tenant_event(conn, ctx, act.id, {"status": status})
        return StoredActivation(
            act.id,
            act.tenant_id,
            act.contract_revision_id,
            status,
            new.revision,
            act.expires_at,
            act.manifest,
            act.manifest_hash,
            act.version_vector,
            act.eval_run_id,
            act.approver_principal_id,
            reason,
        )

    def _revoke_approvals(
        self, conn: psycopg.Connection[Any], ctx: TenantContext, where: str, params: tuple[Any, ...]
    ) -> int:
        """STM-P-07: live approvals bound to the changed dependency are revoked by the system. The domain
        machine decides the move. The decision row and audit event are the ones `PgApprovalStore` writes.
        `where` is a fixed fragment from this module, never caller input."""
        rows = conn.execute(
            "SELECT a.id, a.action_id, a.run_id, a.maker_principal_id, a.action_hash, "  # noqa: S608
            "a.dependency_vector_hash, "
            "a.expires_at, a.status, a.revision FROM approvals a "
            "JOIN runs r ON r.tenant_id = a.tenant_id AND r.id = a.run_id "
            f"WHERE a.tenant_id = %s AND a.status IN ('PENDING','APPROVED') AND {where} FOR UPDATE OF a",  # noqa: S608
            (ctx.tenant_id, *params),
        ).fetchall()
        for r in rows:
            appr = Approval(
                ApprovalId(r[0]),
                TenantId(ctx.tenant_id),
                ActionId(r[1]),
                PrincipalId(r[3]),
                bytes(r[4]),
                bytes(r[5]),
                r[6],
                ApprovalStatus(r[7]),
                int(r[8]),
            )
            new = appr.invalidate()
            conn.execute(
                "UPDATE approvals SET status = %s, reason_code = %s, revision = revision + 1, updated_at "
                "= now() "
                "WHERE tenant_id = %s AND id = %s AND revision = %s",
                (new.status.value, new.reason_code, ctx.tenant_id, r[0], r[8]),
            )
            conn.execute(
                "INSERT INTO approval_decisions (tenant_id, id, approval_id, decision, actor_kind, "
                "maker_principal_id, "
                "expected_approval_revision, bound_action_hash, reason_code) "
                "VALUES (%s, %s, %s, 'INVALIDATE', 'SYSTEM', %s, %s, %s, 'DEPENDENCY_CHANGED')",
                (ctx.tenant_id, uuid4(), r[0], r[3], r[8], bytes(r[4])),
            )
            conn.execute(
                "INSERT INTO audit_events (tenant_id, id, run_id, action_id, event_type, actor_kind, "
                "decision, "
                "reason_code, request_id, data) VALUES (%s, %s, %s, %s, 'approval.revoked', 'SYSTEM', 'N_A', "
                "'DEPENDENCY_CHANGED', %s, %s)",
                (ctx.tenant_id, uuid4(), r[2], r[1], ctx.request_id, Jsonb({"approval_id": str(r[0])})),
            )
        return len(rows)

    @staticmethod
    def _signal_runs(conn: psycopg.Connection[Any], ctx: TenantContext, contract_revision_id: UUID) -> None:
        """Stale execution plans: every live run of the contract revision gets an invalidation signal, so the
        run workflow rebuilds its context, re-checks the plan and stops writes (REC-08, LLD 14.8)."""
        runs = conn.execute(
            "SELECT id FROM runs WHERE tenant_id = %s AND contract_revision_id = %s AND mode = 'live' "
            "AND status <> ALL(%s)",
            (ctx.tenant_id, contract_revision_id, list(_TERMINAL_RUNS)),
        ).fetchall()
        for (run_id,) in runs:
            conn.execute(
                "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, state, payload) "
                "VALUES (%s, %s, %s, 'SIGNAL_INVALIDATION', %s, 'PENDING', %s)",
                (
                    ctx.tenant_id,
                    uuid4(),
                    run_id,
                    f"rf-run-{ctx.tenant_id}-{run_id}",
                    Jsonb({"decision": "INVALIDATE"}),
                ),
            )

    @staticmethod
    def _invalidate_envelopes(conn: psycopg.Connection[Any], ctx: TenantContext) -> int:
        """rf_worker: mark context envelopes stale for every pending invalidation (the same marker
        `check_stale`
        writes), then mark the log rows processed."""
        pending = conn.execute(
            "SELECT id, dep_type, dep_id FROM invalidation_log WHERE tenant_id = %s AND processed_at IS NULL "
            "ORDER BY created_at FOR UPDATE",
            (ctx.tenant_id,),
        ).fetchall()
        total = 0
        for log_id, dep_type, dep_id in pending:
            cur = conn.execute(
                "UPDATE context_envelopes SET invalidated_at = now(), invalidation_reason = %s "
                "WHERE tenant_id = %s AND invalidated_at IS NULL AND dependency_vector -> 'entries' @> "
                "%s::jsonb",
                (
                    f"changed: {dep_type}:{dep_id}",
                    ctx.tenant_id,
                    json.dumps([{"dep_type": dep_type, "dep_id": str(dep_id)}]),
                ),
            )
            total += cur.rowcount
            if dep_type == "ACTIVATION":  # envelopes of the runs the activation covered
                cur = conn.execute(
                    "UPDATE context_envelopes e SET invalidated_at = now(), invalidation_reason = %s "
                    "FROM runs r, activations a WHERE e.tenant_id = %s AND e.invalidated_at IS NULL "
                    "AND r.tenant_id = e.tenant_id AND r.id = e.run_id AND r.mode = 'live' "
                    "AND r.status <> ALL(%s) AND a.tenant_id = e.tenant_id AND a.id = %s "
                    "AND r.contract_revision_id = a.contract_revision_id",
                    (f"changed: ACTIVATION:{dep_id}", ctx.tenant_id, list(_TERMINAL_RUNS), dep_id),
                )
                total += cur.rowcount
            conn.execute(
                "UPDATE invalidation_log SET processed_at = now() WHERE tenant_id = %s AND id = %s",
                (ctx.tenant_id, log_id),
            )
        return total

    @staticmethod
    def _audit(
        conn: psycopg.Connection[Any],
        ctx: TenantContext,
        event: str,
        actor: UUID | None,
        reason: str | None,
        data: dict[str, Any],
    ) -> None:
        conn.execute(
            "INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, actor_principal_id, decision, "
            "reason_code, request_id, data) VALUES (%s, %s, %s, %s, %s, 'N_A', %s, %s, %s)",
            (
                ctx.tenant_id,
                uuid4(),
                event,
                "HUMAN" if actor else "SYSTEM",
                actor,
                reason,
                ctx.request_id,
                Jsonb(data),
            ),
        )

    @staticmethod
    def _tenant_event(
        conn: psycopg.Connection[Any], ctx: TenantContext, activation_id: UUID, data: dict[str, Any]
    ) -> None:
        seq = conn.execute(
            "UPDATE tenants SET last_event_sequence = last_event_sequence + 1 WHERE id = %s RETURNING "
            "last_event_sequence",
            (ctx.tenant_id,),
        ).fetchone()
        if seq is None:
            raise NotFound("tenant not found")
        conn.execute(
            "INSERT INTO tenant_events (tenant_id, sequence, event_id, type, subject_type, subject_id, data) "
            "VALUES (%s, %s, %s, 'activation.changed', 'ACTIVATION', %s, %s)",
            (ctx.tenant_id, seq[0], uuid4(), activation_id, Jsonb(data)),
        )


__all__ = [
    "NO_MANIFEST",
    "ActivationDrift",
    "PgActivationStore",
    "PublishRequest",
    "PublishedActivation",
    "SweepResult",
]

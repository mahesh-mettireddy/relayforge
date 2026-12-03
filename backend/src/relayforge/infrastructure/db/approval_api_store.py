"""Approvals for the API: list, review, decide and revoke (API-050..053, STM-P-02, STM-P-03, STM-P-05).

The transition itself is `PgApprovalStore` (the pure domain machine plus a compare-and-set on the approval
revision, one decision row, one audit event and the run signal in one transaction). This module adds what the
route needs around it: the default-deny permission check, the idempotency key, the review view and the mapping
of domain errors to the contract's error codes. A maker can never decide their own approval: the domain
refuses
it, and the database refuses an APPROVE row whose actor is the maker (DATA-T33).

No row lock is taken here. The store commits on its own connection, so a lock held by this transaction would
wait for the store, which waits for the lock.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow

from relayforge.application.ports.types import Decision
from relayforge.domain.approval import ApprovalStatus
from relayforge.domain.errors import (
    ApprovalExpired,
    ApprovalNotPending,
    ApprovalStale,
    DomainError,
    NotFound,
    PolicyDenied,
    RevisionConflict,
    SelfApproval,
    StateConflict,
)
from relayforge.domain.hashing import DependencyEntry, dependency_vector_hash
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.approvals import PgApprovalStore
from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
    write_audit,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

NO_CURRENT_VECTOR = bytes(32)
LIVE = ("PENDING", "APPROVED")
COLUMNS = (
    "a.id, a.action_id, a.run_id, a.status, a.action_hash, a.hash_version, a.bound_resources,"
    " a.dependency_vector, a.dependency_vector_hash, a.revocation_epoch, a.maker_principal_id, a.expires_at,"
    " a.revision, a.created_at, a.reason_code"
)
Clock = Callable[[], datetime]


def _iso(value: datetime) -> str:
    return value.isoformat()


def _refusal(exc: Exception) -> StoreError:
    """The contract's code for each way a decision or a revocation can be refused (API-052, API-053)."""
    if isinstance(exc, SelfApproval):
        return StoreError("SELF_APPROVAL_FORBIDDEN", "The maker of an action cannot decide its approval.")
    if isinstance(exc, ApprovalNotPending):
        return StoreError("APPROVAL_NOT_PENDING", "The approval is not pending.")
    if isinstance(exc, ApprovalExpired):
        return StoreError("APPROVAL_EXPIRED", "The approval expired.")
    if isinstance(exc, ApprovalStale):
        return StoreError("APPROVAL_STALE", "A bound dependency changed. The approval is no longer valid.")
    if isinstance(exc, RevisionConflict):
        return StoreError("PRECONDITION_FAILED", "The approval changed. Read it again.")
    if isinstance(exc, NotFound):
        return StoreError("NOT_FOUND", "The approval was not found.")
    if isinstance(exc, PolicyDenied):
        return StoreError("FORBIDDEN", "The caller may not decide this approval.")
    if isinstance(exc, StateConflict):
        return StoreError("APPROVAL_NOT_PENDING", "The approval is not pending.")
    raise exc


class ApprovalApiStore:
    def __init__(
        self, connect: ConnectionProvider, approvals: PgApprovalStore, clock: Clock | None = None
    ) -> None:
        self._connect = connect
        self._approvals = approvals
        self._clock = clock or (lambda: datetime.now(UTC))
        self._mutations = Mutator(connect)

    # ------------------------------------------------------------------ reads

    def list_approvals(
        self,
        caller: Caller,
        limit: int,
        after: tuple[datetime, UUID] | None,
        status: str | None,
        run_id: UUID | None,
        since: datetime | None,
        until: datetime | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ["a.tenant_id = %s"]
        params: list[Any] = [caller.tenant_id]
        for clause, value in (
            ("a.status = %s", status),
            ("a.run_id = %s", run_id),
            ("a.created_at >= %s", since),
            ("a.created_at <= %s", until),
        ):
            if value is not None:
                where.append(clause)
                params.append(value)
        if after is not None:
            where.append("(a.created_at, a.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "approval:read")
            rows = conn.execute(
                f"SELECT {COLUMNS} FROM approvals a WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY a.created_at DESC, a.id DESC LIMIT %s",
                params,
            ).fetchall()
            page = rows[:limit]
            items = [self._view(conn, caller.tenant_id, r) for r in page]
        return items, ((page[-1][13], page[-1][0]) if len(rows) > limit else None)

    def get_approval(self, caller: Caller, approval_id: UUID) -> dict[str, Any]:
        """The review screen's read. It is itself audited (`approval.review_viewed`)."""
        with self._connect() as conn:
            with tenant_transaction(conn, caller.tenant_id):
                allowed = has_permission(conn, caller.tenant_id, caller.principal_id, "approval:read")
                if not allowed:
                    write_audit(
                        conn,
                        caller,
                        "approval.review_viewed.denied",
                        decision="DENY",
                        rule_ids=["permission:approval:read"],
                        reason_code="FORBIDDEN",
                        data={"operation": "GET /v1/approvals/{id}"},
                    )
                else:
                    row = self._load(conn, caller.tenant_id, approval_id)
                    view = self._view(conn, caller.tenant_id, row)
                    write_audit(
                        conn,
                        caller,
                        "approval.review_viewed",
                        decision="ALLOW",
                        rule_ids=["permission:approval:read"],
                        run_id=row[2],
                        data={"approval_id": str(approval_id), "approval_revision": int(row[12])},
                    )
                    return view
            raise StoreError("FORBIDDEN", "The caller lacks the required permission.")

    # ------------------------------------------------------------------ decide and revoke

    def decide(
        self, caller: Caller, approval_id: UUID, key: str, if_match: int, body: dict[str, Any]
    ) -> Outcome:
        approve = body["decision"] == "APPROVE"
        action_hash = bytes.fromhex(body["action_hash"])

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            row = self._load(conn, caller.tenant_id, approval_id)
            if bytes(row[4]) != action_hash:
                raise StoreError("APPROVAL_HASH_MISMATCH", "The hash differs from the bound action hash.")
            self._check_revision(row, if_match)
            if row[3] != "PENDING":
                raise StoreError("APPROVAL_NOT_PENDING", "The approval is not pending.")
            try:
                asyncio.run(
                    self._approvals.decide(
                        self._ctx(caller),
                        approval_id,
                        if_match,
                        Decision(approve, action_hash, body["reason"]),
                    )
                )
            except DomainError as exc:
                raise _refusal(exc) from exc
            view = self._view(conn, caller.tenant_id, self._load(conn, caller.tenant_id, approval_id))
            return Done(
                200,
                view,
                "approval",
                approval_id,
                {"decision": body["decision"], "approval_revision": view["revision"], "run_id": str(row[2])},
            )

        return self._run(
            caller,
            "approval:decide",
            "approval.decision_accepted",
            f"POST /v1/approvals/{approval_id}/decision",
            key,
            body,
            work,
            approval_id,
        )

    def revoke(self, caller: Caller, approval_id: UUID, key: str, if_match: int, reason: str) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            row = self._load(conn, caller.tenant_id, approval_id)
            self._check_revision(row, if_match)
            if row[3] not in (*LIVE, "CONSUMED"):
                raise StoreError("APPROVAL_NOT_PENDING", "The approval is not pending.")
            try:
                asyncio.run(self._approvals.revoke(self._ctx(caller), approval_id, if_match, reason))
            except DomainError as exc:
                raise _refusal(exc) from exc
            view = self._view(conn, caller.tenant_id, self._load(conn, caller.tenant_id, approval_id))
            return Done(
                200,
                view,
                "approval",
                approval_id,
                {"approval_revision": view["revision"], "run_id": str(row[2])},
            )

        return self._run(
            caller,
            "approval:revoke",
            "approval.revoke_accepted",
            f"POST /v1/approvals/{approval_id}/revoke",
            key,
            {"reason": reason},
            work,
            approval_id,
        )

    # ------------------------------------------------------------------ helpers

    def _run(
        self,
        caller: Caller,
        permission: str,
        event: str,
        operation: str,
        key: str,
        request: Any,
        work: Callable[["psycopg.Connection[TupleRow]"], Done],
        approval_id: UUID,
    ) -> Outcome:
        try:
            return self._mutations.run(
                caller,
                permission=permission,
                event=event,
                operation=operation,
                key=key,
                request=request,
                work=work,
            )
        except StoreError as exc:
            if exc.code not in (
                "FORBIDDEN",
                "NOT_FOUND",
                "IDEMPOTENCY_KEY_REUSED",
                "IDEMPOTENCY_IN_PROGRESS",
            ):
                self._audit_refusal(
                    caller, event, exc.code, approval_id
                )  # a refused decision is evidence too
            raise

    def _audit_refusal(self, caller: Caller, event: str, code: str, approval_id: UUID) -> None:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            write_audit(
                conn,
                caller,
                event.replace("accepted", "refused"),
                decision="DENY",
                rule_ids=[f"approval:{code}"],
                reason_code=code,
                data={"approval_id": str(approval_id)},
            )

    @staticmethod
    def _ctx(caller: Caller) -> TenantContext:
        return TenantContext(TenantId(caller.tenant_id), PrincipalId(caller.principal_id), caller.request_id)

    @staticmethod
    def _require(conn: "psycopg.Connection[TupleRow]", caller: Caller, permission: str) -> None:
        if not has_permission(conn, caller.tenant_id, caller.principal_id, permission):
            raise StoreError("FORBIDDEN", "The caller lacks the required permission.")

    @staticmethod
    def _check_revision(row: tuple[Any, ...], if_match: int) -> None:
        if int(row[12]) != if_match:
            raise StoreError(
                "PRECONDITION_FAILED",
                "The approval changed. Read it again.",
                details={"current_revision": int(row[12])},
            )

    @staticmethod
    def _load(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, approval_id: UUID) -> tuple[Any, ...]:
        row = conn.execute(
            f"SELECT {COLUMNS} FROM approvals a WHERE a.tenant_id = %s AND a.id = %s",  # noqa: S608
            (tenant_id, approval_id),
        ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The approval was not found.")
        return row

    # ------------------------------------------------------------------ the review view

    def _effective(self, conn: Any, tenant: UUID, row: tuple[Any, ...]) -> tuple[str, str | None]:
        """STM-G-05: the stored status with expiry and dependency currency applied now, and why it differs."""
        status = row[3]
        if status not in (*LIVE, "CONSUMED"):
            return status, row[14] if status == "REVOKED" else None
        if self._clock() >= row[11]:
            return ApprovalStatus.EXPIRED.value, "APPROVAL_EXPIRED"
        if self._current_hash(conn, tenant, row) != bytes(row[8]):
            return ApprovalStatus.REVOKED.value, "DEPENDENCY_CHANGED"
        return status, None

    @staticmethod
    def _current_hash(conn: Any, tenant: UUID, row: tuple[Any, ...]) -> bytes:
        entries = [DependencyEntry(v["dep_type"], v["dep_id"], int(v["revision_no"])) for v in row[7]]
        epochs: list[int] = []
        for e in entries:
            found = conn.execute(
                "SELECT current_revision_no, state, revocation_epoch FROM dependency_versions"
                " WHERE tenant_id = %s AND dep_type = %s AND dep_id = %s",
                (tenant, e.dep_type, e.dep_id),
            ).fetchone()
            if found is None or found[1] != "CURRENT" or int(found[0]) != e.revision_no:
                return NO_CURRENT_VECTOR
            epochs.append(int(found[2]))
        if epochs and max(epochs) != int(row[9]):
            return NO_CURRENT_VECTOR
        for res in row[6]:
            ent = conn.execute(
                "SELECT current_revision_no, tombstoned FROM entities WHERE tenant_id = %s AND id = %s",
                (tenant, UUID(res["entity_id"])),
            ).fetchone()
            if ent is None or ent[1] or int(ent[0]) != int(res["revision_no"]):
                return NO_CURRENT_VECTOR
        return dependency_vector_hash(entries, max(epochs) if epochs else int(row[9]))

    def _view(self, conn: Any, tenant: UUID, row: tuple[Any, ...]) -> dict[str, Any]:
        effective, stale = self._effective(conn, tenant, row)
        action = conn.execute(
            "SELECT c.capability_key, COALESCE(c.descriptor ->> 'destination', c.capability_key), p.risk_class,"
            " p.arguments, p.desired_outcome, p.justification, p.evidence_refs FROM action_proposals p"
            " JOIN capabilities c ON c.tenant_id = p.tenant_id AND c.id = p.capability_id"
            " WHERE p.tenant_id = %s AND p.id = %s",
            (tenant, row[1]),
        ).fetchone()
        if action is None:
            raise StoreError("NOT_FOUND", "The approval was not found.")
        principals = {
            r[0]: {"id": str(r[0]), "display_name": r[1], "kind": r[2]}
            for r in conn.execute(
                "SELECT id, display_name, kind FROM principals WHERE tenant_id = %s AND id IN"
                " (SELECT %s UNION SELECT actor_principal_id FROM approval_decisions"
                "  WHERE tenant_id = %s AND approval_id = %s AND actor_principal_id IS NOT NULL)",
                (tenant, row[10], tenant, row[0]),
            ).fetchall()
        }
        decisions = [
            {
                "decision": d[0],
                "actor": principals[d[1]] if d[1] is not None else "system",
                "reason": d[2],
                "at": _iso(d[3]),
            }
            for d in conn.execute(
                "SELECT decision, actor_principal_id, reason, created_at FROM approval_decisions"
                " WHERE tenant_id = %s AND approval_id = %s ORDER BY created_at, id",
                (tenant, row[0]),
            ).fetchall()
        ]
        evidence = [
            {"artifact_id": str(e["artifact_id"]), "locator": e.get("locator"), "revision": e.get("revision")}
            for e in (action[6] or [])
            if isinstance(e, dict) and e.get("artifact_id")
        ]
        return {
            "id": str(row[0]),
            "action_id": str(row[1]),
            "run_id": str(row[2]),
            "status": row[3],
            "effective_status": effective,
            "stale_reason": stale,
            "action_hash": bytes(row[4]).hex(),
            "hash_version": int(row[5]),
            "review": {
                "operation": action[0],
                "destination": action[1],
                "risk_class": action[2],
                "material_arguments": action[3],
                "desired_outcome": action[4],
                "justification": action[5],
                "evidence": evidence,
            },
            "bound_resources": [
                {"entity_id": r["entity_id"], "revision_no": int(r["revision_no"])} for r in row[6]
            ],
            "dependency_vector_hash": bytes(row[8]).hex(),
            "maker": principals[row[10]],
            "expires_at": _iso(row[11]),
            "revision": int(row[12]),
            "created_at": _iso(row[13]),
            "decisions": decisions,
        }

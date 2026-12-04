"""Activations for the API: list, publish and revoke (API-070..072, TASK-37, EVAL-22..25).

Publishing and revoking are `PgActivationStore` calls run on the transaction that holds the idempotency key
row, so the key and the activation commit together. The store decides everything that matters: the human
activator holding `activation:publish`, the passing HOLDOUT evidence of an author other than the
activator, the
complete current dependency vector, the manifest hash and its own audit rows (`activation.published`,
`activation.revoked`). This module checks that the request names what the store will bind. An activation
covers every capability of the contract revision and the live mode only (shadow and dry-run need none), so a
request that names fewer, more or other capabilities, or another mode, is refused instead of silently widened
or narrowed.

`effective_status` is recomputed from the authoritative rows on every read, never read from a projection.
"""

from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow

from relayforge.application.release_profile import ReleaseProfile
from relayforge.domain.errors import DomainError
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.activation import PgActivationStore, PublishRequest
from relayforge.infrastructure.activation.enforcement import COLUMNS, effective, to_stored
from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

_EXTRA = "revoked_by, revoked_at, revoke_reason, created_at, updated_at, hash_version, scope"
_CODES = {
    "EVIDENCE_INCOMPLETE",
    "ACTIVATION_STALE",
    "ACTIVATION_REQUIRED",
    "STATE_CONFLICT",
    "NOT_FOUND",
    "FORBIDDEN",
    "REVISION_CONFLICT",
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _modes(scope: Any) -> list[str]:
    """`{"mode": "live"}` is what publication stores. A row written another way names `modes`."""
    doc = scope if isinstance(scope, dict) else {}
    modes = doc.get("modes") or ([doc["mode"]] if doc.get("mode") else ["live"])
    return [str(m) for m in modes]


def _refusal(exc: DomainError) -> StoreError:
    """A domain error under its contract code. A stale If-Match is a 412, not a 409 (API-C-09)."""
    code = {"REVISION_CONFLICT": "PRECONDITION_FAILED"}.get(exc.err_code, exc.err_code)
    if exc.err_code not in _CODES:
        raise exc
    return StoreError(code, str(exc)[:300] or "The request was refused.")


class ActivationApiStore:
    def __init__(
        self, connect: ConnectionProvider, *, release_profile: ReleaseProfile = ReleaseProfile.STANDARD
    ) -> None:
        self._connect = connect
        self._release_profile = release_profile
        self._mutations = Mutator(connect)

    # ------------------------------------------------------------------ reads

    def list_activations(
        self,
        caller: Caller,
        limit: int,
        after: tuple[datetime, UUID] | None,
        status: str | None,
        contract_id: UUID | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ""
        params: list[Any] = [caller.tenant_id]
        if status is not None:
            where += " AND a.status = %s"
            params.append(status)
        if contract_id is not None:
            where += (
                " AND a.contract_revision_id IN (SELECT id FROM contract_revisions"
                " WHERE tenant_id = a.tenant_id AND contract_id = %s)"
            )
            params.append(contract_id)
        if after is not None:
            where += " AND (a.created_at, a.id) < (%s, %s)"
            params.extend(after)
        params.append(limit + 1)
        cols = ", ".join(f"a.{c.strip()}" for c in f"{COLUMNS}, {_EXTRA}".split(","))
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            if not has_permission(conn, caller.tenant_id, caller.principal_id, "activation:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            rows = conn.execute(
                f"SELECT {cols} FROM activations a WHERE a.tenant_id = %s{where}"  # noqa: S608
                " ORDER BY a.created_at DESC, a.id DESC LIMIT %s",
                params,
            ).fetchall()
            page = rows[:limit]
            items = [self._view(conn, r) for r in page]
        return items, ((page[-1][15], page[-1][0]) if len(rows) > limit else None)

    def _view(self, conn: Any, r: tuple[Any, ...]) -> dict[str, Any]:
        act = to_stored(r[:12])
        status, _ = effective(conn, act, datetime.now(UTC))
        caps = conn.execute(
            "SELECT capability_id FROM activation_capabilities WHERE tenant_id = %s AND activation_id = %s"
            " ORDER BY capability_id",
            (act.tenant_id, act.id),
        ).fetchall()
        return {
            "id": str(act.id),
            "contract_revision_id": str(act.contract_revision_id),
            "scope": {"modes": _modes(r[18])},
            "capability_ids": [str(c[0]) for c in caps],
            "manifest_hash": act.manifest_hash.hex(),
            "hash_version": int(r[17]),
            "status": act.status,
            "effective_status": status.value,
            "stale_reason": (act.stale_reason or None) and act.stale_reason[:100],
            "eval_run_id": str(act.eval_run_id),
            "approver_principal_id": str(act.approver_principal_id),
            "expires_at": _iso(act.expires_at),
            "revoked_by": str(r[12]) if r[12] else None,
            "revoked_at": _iso(r[13]),
            "revoke_reason": r[14],
            "created_at": _iso(r[15]),
            "updated_at": _iso(r[16]),
            "revision": act.revision,
        }

    def _load_view(self, conn: Any, tenant: UUID, activation_id: UUID) -> dict[str, Any]:
        cols = ", ".join(f"a.{c.strip()}" for c in f"{COLUMNS}, {_EXTRA}".split(","))
        row = conn.execute(
            f"SELECT {cols} FROM activations a WHERE a.tenant_id = %s AND a.id = %s",  # noqa: S608
            (tenant, activation_id),
        ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The activation was not found.")
        return self._view(conn, row)

    # ------------------------------------------------------------------ publish and revoke

    def publish(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        if self._release_profile is ReleaseProfile.L1_SHADOW:
            raise StoreError("MODE_FORBIDS_WRITE", "Activation publication is unavailable in the L1 Shadow release.")
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            revision_id, run_id = UUID(str(body["contract_revision_id"])), UUID(str(body["eval_run_id"]))
            if body["scope"]["modes"] != ["live"]:
                raise StoreError(
                    "VALIDATION_FAILED",
                    "The request is not valid.",
                    field_errors=[
                        {
                            "field": "scope.modes",
                            "code": "LIVE_ONLY",
                            "message": "An activation covers live mode only. Shadow and dry-run need none.",
                        }
                    ],
                )
            bound = {
                r[0]
                for r in conn.execute(
                    "SELECT capability_id FROM contract_revision_capabilities WHERE tenant_id = %s"
                    " AND contract_revision_id = %s",
                    (tenant, revision_id),
                ).fetchall()
            }
            if not conn.execute(
                "SELECT 1 FROM contract_revisions WHERE tenant_id = %s AND id = %s", (tenant, revision_id)
            ).fetchone():
                raise StoreError("NOT_FOUND", "The contract revision was not found.")
            if {UUID(str(c)) for c in body["capability_ids"]} != bound:
                raise StoreError(
                    "VALIDATION_FAILED",
                    "The request is not valid.",
                    field_errors=[
                        {
                            "field": "capability_ids",
                            "code": "MUST_MATCH_CONTRACT_REVISION",
                            "message": "An activation covers exactly the capabilities of the contract revision.",
                        }
                    ],
                )
            store = PgActivationStore(lambda: nullcontext(conn))  # the key row's transaction
            try:
                with conn.transaction():
                    published = store.publish(
                        self._ctx(caller),
                        PublishRequest(revision_id, run_id, datetime.fromisoformat(body["expires_at"])),
                    )
            except DomainError as exc:
                raise _refusal(exc) from exc
            view = self._load_view(conn, tenant, published.activation_id)
            return Done(
                201,
                view,
                "activation",
                published.activation_id,
                {
                    "contract_revision_id": str(revision_id),
                    "eval_run_id": str(run_id),
                    "manifest_hash": published.manifest_hash.hex(),
                },
            )

        return self._mutations.run(
            caller,
            permission="activation:publish",
            event="activation.publish_accepted",
            operation="POST /v1/activations",
            key=key,
            request=body,
            work=work,
            # A scoped activator holds activation:publish for one named contract. A tenant-wide grant matches.
            resource_id=self._contract_of(caller, UUID(str(body["contract_revision_id"]))),
        )

    def _contract_of(self, caller: Caller, revision_id: UUID) -> UUID | None:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            row = conn.execute(
                "SELECT contract_id FROM contract_revisions WHERE tenant_id = %s AND id = %s",
                (caller.tenant_id, revision_id),
            ).fetchone()
        return UUID(str(row[0])) if row is not None else None

    def revoke(self, caller: Caller, activation_id: UUID, key: str, if_match: int, reason: str) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            store = PgActivationStore(lambda: nullcontext(conn))
            try:
                with conn.transaction():
                    store.revoke(self._ctx(caller), activation_id, if_match, reason)
            except DomainError as exc:
                raise _refusal(exc) from exc
            return Done(
                200,
                self._load_view(conn, caller.tenant_id, activation_id),
                "activation",
                activation_id,
                {"reason": reason[:200]},
            )

        return self._mutations.run(
            caller,
            permission="activation:revoke",
            event="activation.revoke_accepted",
            operation=f"POST /v1/activations/{activation_id}/revoke",
            key=key,
            request={"reason": reason},
            work=work,
            resource_id=None,
        )

    @staticmethod
    def _ctx(caller: Caller) -> TenantContext:
        return TenantContext(TenantId(caller.tenant_id), PrincipalId(caller.principal_id), caller.request_id)

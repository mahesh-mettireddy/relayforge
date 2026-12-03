"""Enforcement of the activation at admission and at claim time (EVAL-24, EVAL-25, INV-15, DSP-03).

    require_active_activation(uow, tenant_id, contract_revision_id, mode, *, now=None) -> ActiveActivation

`uow` is an open psycopg connection inside the caller's transaction with `app.tenant_id` set to `tenant_id`,
the same convention as `infrastructure.dispatch`. The function opens no transaction and writes nothing, so the
executor can call it inside the DSP-03 claim transaction and let a refusal roll the claim back. It takes a
`FOR SHARE` lock on the activation row it relies on: a concurrent revoke (an UPDATE) waits until the claim
commits, so a revoke before the claim blocks the claim and a revoke after it does not touch the claimed action
(EVAL-25).

Modes other than `live` need no activation and return None. A `live` call raises:
  * ActivationRequired when the contract revision has no activation at all,
  * ActivationStale when it has activations and none is effective (revoked, expired, STALE, or a bound
  revision,
    fingerprint, evidence or the revocation epoch changed). The error names the reason,
and never returns an activation whose effective status is not ACTIVE.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from relayforge.application.activation import (
    ActivationInputs,
    IncompleteDependencyVector,
    build_manifest,
    diff_manifest,
)
from relayforge.domain.activation import Activation, ActivationStatus
from relayforge.domain.errors import ActivationRequired, ActivationStale, DomainError
from relayforge.domain.ids import ActivationId, TenantId
from relayforge.infrastructure.activation.loader import load_inputs

Conn = Any
NO_MANIFEST = bytes(32)  # a SHA-256 digest cannot equal this, so an unbuildable manifest never matches
LIVE = "live"


@dataclass(frozen=True)
class ActiveActivation:
    activation_id: UUID
    manifest_hash: bytes
    revocation_epoch: int
    expires_at: datetime


@dataclass(frozen=True)
class StoredActivation:
    id: UUID
    tenant_id: UUID
    contract_revision_id: UUID
    status: str
    revision: int
    expires_at: datetime
    manifest: dict[str, Any]
    manifest_hash: bytes
    version_vector: dict[str, Any]
    eval_run_id: UUID
    approver_principal_id: UUID
    stale_reason: str | None

    def domain(self) -> Activation:
        return Activation(
            ActivationId(self.id),
            TenantId(self.tenant_id),
            self.manifest_hash,
            self.expires_at,
            ActivationStatus(self.status),
            self.revision,
        )


COLUMNS = (
    "id, tenant_id, contract_revision_id, status, revision, expires_at, manifest, manifest_hash, "
    "version_vector, "
    "eval_run_id, approver_principal_id, stale_reason"
)


def to_stored(row: tuple[Any, ...]) -> StoredActivation:
    return StoredActivation(
        row[0],
        row[1],
        row[2],
        row[3],
        int(row[4]),
        row[5],
        row[6],
        bytes(row[7]),
        row[8],
        row[9],
        row[10],
        row[11],
    )


def recompute(conn: Conn, act: StoredActivation) -> tuple[bytes, list[str]]:
    """Rebuild the manifest from current state. Returns (hash, changed fields or problems)."""
    try:
        inputs: ActivationInputs
        inputs, _, _ = load_inputs(
            conn,
            act.tenant_id,
            act.contract_revision_id,
            act.eval_run_id,
            act.approver_principal_id,
            act.expires_at,
        )
        built = build_manifest(inputs)
    except IncompleteDependencyVector as exc:
        return NO_MANIFEST, list(exc.problems)
    except DomainError as exc:  # a bound row disappeared or changed shape
        return NO_MANIFEST, [exc.err_code]
    except (KeyError, TypeError, ValueError):  # stored evidence or run declaration is malformed: fail closed
        return NO_MANIFEST, ["MALFORMED_EVIDENCE"]
    if built.manifest_hash == act.manifest_hash:
        return built.manifest_hash, []
    return built.manifest_hash, diff_manifest(act.manifest, built.manifest) or ["manifest"]


def effective(conn: Conn, act: StoredActivation, now: datetime) -> tuple[ActivationStatus, list[str]]:
    """Stored status, expiry and the manifest comparison (INV-15). Never reads a projection."""
    if act.status != ActivationStatus.ACTIVE.value or now >= act.expires_at:
        return act.domain().effective_status(now, NO_MANIFEST), [act.stale_reason] if act.stale_reason else []
    digest, changed = recompute(conn, act)
    return act.domain().effective_status(now, digest), changed


def require_active_activation(
    uow: Conn, tenant_id: UUID, contract_revision_id: UUID, mode: str, *, now: datetime | None = None
) -> ActiveActivation | None:
    if mode != LIVE:
        return None
    current = uow.execute("SELECT current_setting('app.tenant_id', true)").fetchone()
    if current is None or current[0] != str(tenant_id):
        raise ActivationStale("the transaction is not scoped to the tenant")  # fail closed
    when = now or datetime.now(UTC)
    rows = uow.execute(
        f"SELECT {COLUMNS} FROM activations WHERE tenant_id = %s AND contract_revision_id = %s "  # noqa: S608
        "ORDER BY created_at DESC FOR SHARE",
        (tenant_id, contract_revision_id),
    ).fetchall()
    if not rows:
        raise ActivationRequired("live mode needs a current activation")
    reasons: list[str] = []
    for raw in rows:
        act = to_stored(raw)
        status, changed = effective(uow, act, when)
        if status is ActivationStatus.ACTIVE:
            epoch = int(act.manifest["revocation_epoch"])
            return ActiveActivation(act.id, act.manifest_hash, epoch, act.expires_at)
        reasons.append(f"{act.id}:{status.value}" + (f":{','.join(changed)}" if changed else ""))
    raise ActivationStale("no effective activation: " + "; ".join(reasons))

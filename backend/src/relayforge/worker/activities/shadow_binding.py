"""Load the stored, current and authorized binding of one deterministic run (ADR-29).

Everything a step may use is read here, in one tenant transaction, from stored state: the published contract
revision (spec), the approved current policy version, the principal's grants minus the run's capability
revocations, the latest validated connector revisions of the contract's READ capabilities, and the run's
inputs. Each step loads it again, so a revocation, a policy change, a newer connector revision or a
paused-and-cancelled run takes effect at the next step boundary. Any gap refuses with a typed code. Nothing
defaults.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.secrets import SecretResolver
from relayforge.application.shadow.model import ShadowSpec
from relayforge.application.shadow.plan import (
    MIXED_MODE,
    DeterministicPlan,
    PlanInvalid,
    build_spec,
    mixed_mode_reason,
    parse_plan,
)
from relayforge.domain.ids import CapabilityId, TenantContext, TenantId
from relayforge.domain.policy import PolicySet
from relayforge.forge.registry import ForgeRegistry
from relayforge.infrastructure.db.mutations import has_permission
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.shadow.policy import PinnedPolicy, policy_from_rules
from relayforge.worker.activities.shadow_adapters import (
    BindingUnsupported,
    BoundCapability,
    FileRoots,
    build_adapter,
    build_descriptor,
)
from relayforge.worker.activities.shadow_privacy import StructuredFieldFilter

USABLE = ("VALIDATED", "SHADOW_READY")


class BindingRefused(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Binding:
    tenant_id: UUID
    run_id: UUID
    principal_id: UUID
    contract_revision_id: UUID
    plan: DeterministicPlan
    spec: ShadowSpec
    policy: PolicySet
    grants: frozenset[CapabilityId]
    capabilities: tuple[BoundCapability, ...]  # the three bound roles only


_RUN = (
    "SELECT r.requested_by, r.input_refs, r.status, r.mode, r.contract_revision_id, t.status, rev.state,"
    " rev.step_graph, rev.policy_version_id, p.status, rev.approval_policy"
    " FROM runs r JOIN tenants t ON t.id = r.tenant_id"
    " JOIN contract_revisions rev ON rev.tenant_id = r.tenant_id AND rev.id = r.contract_revision_id"
    " LEFT JOIN principals p ON p.tenant_id = r.tenant_id AND p.id = r.requested_by"
    " WHERE r.tenant_id = %s AND r.id = %s"
)
_CAPS = (
    "SELECT cap.id, cap.capability_key, cap.capability_version, cap.effect_class, cap.credential_class,"
    " c.id, c.protocol, cr.id, cr.lifecycle_state, cr.manifest, cr.read_secret_ref,"
    " EXISTS (SELECT 1 FROM connector_revisions n WHERE n.tenant_id = cr.tenant_id"
    "         AND n.connector_id = c.id AND n.revision_no > cr.revision_no)"
    " FROM contract_revision_capabilities k"
    " JOIN capabilities cap ON cap.tenant_id = k.tenant_id AND cap.id = k.capability_id"
    " JOIN connector_revisions cr ON cr.tenant_id = cap.tenant_id AND cr.id = cap.connector_revision_id"
    " JOIN connector_instances c ON c.tenant_id = cr.tenant_id AND c.id = cr.connector_id"
    " WHERE k.tenant_id = %s AND k.contract_revision_id = %s ORDER BY cap.capability_key, cap.id"
)


def _bound(rows: list[tuple[Any, ...]], plan: DeterministicPlan) -> dict[str, BoundCapability]:
    by_key: dict[str, list[BoundCapability]] = {}
    for (cid, key, version, effect, credential, connector, protocol, revision, state, manifest, ref,
         newer) in rows:  # fmt: skip
        if effect != "READ" or credential != "READ":  # every capability of the contract, bound or not
            raise BindingRefused("CAPABILITY_NOT_READ", "a contract capability is not a READ capability")
        if key not in plan.capability_keys.values():
            continue
        if newer:
            raise BindingRefused("CONNECTOR_REVISION_STALE", "a newer connector revision exists")
        if state not in USABLE:
            raise BindingRefused("CONNECTOR_NOT_VALIDATED", "the connector revision is not validated")
        by_key.setdefault(key, []).append(
            BoundCapability(cid, key, int(version), protocol, manifest, ref, connector, revision)
        )
    out: dict[str, BoundCapability] = {}
    for role, key in plan.capability_keys.items():
        found = by_key.get(key, [])
        if len(found) != 1:
            raise BindingRefused(
                "CAPABILITY_NOT_BOUND", f"the contract binds {len(found)} capabilities for {role}"
            )
        out[role] = found[0]
    return out


def load_binding(conn: Any, tenant_id: UUID, run_id: UUID) -> Binding:
    """Raises BindingRefused. `conn` is a psycopg connection inside `tenant_transaction`."""
    row = conn.execute(_RUN, (tenant_id, run_id)).fetchone()
    if row is None:
        raise BindingRefused("RUN_NOT_FOUND")
    (principal, refs, status, mode, revision_id, tenant_status, rev_state, graph, policy_id,
     principal_status, approval_policy) = row  # fmt: skip
    if tenant_status != "ACTIVE":
        raise BindingRefused("TENANT_NOT_ACTIVE")
    if mode != "shadow":
        raise BindingRefused("MODE_NOT_SHADOW", "the deterministic path runs shadow runs only")
    if status != "PLANNING":
        raise BindingRefused("RUN_NOT_PLANNING")
    if rev_state != "PUBLISHED":
        raise BindingRefused("CONTRACT_NOT_PUBLISHED")
    if (
        principal_status != "ACTIVE"
        or not conn.execute(
            "SELECT 1 FROM memberships WHERE tenant_id = %s AND principal_id = %s"
            " AND status = 'ACTIVE' LIMIT 1",
            (tenant_id, principal),
        ).fetchone()
    ):
        raise BindingRefused("REQUESTER_NOT_ACTIVE")
    if not has_permission(conn, tenant_id, principal, "run:create"):
        raise BindingRefused("REQUESTER_NOT_PERMITTED")
    try:
        plan = parse_plan(graph)
    except PlanInvalid as exc:
        raise BindingRefused(exc.code, str(exc)) from exc
    mixed = mixed_mode_reason(graph, approval_policy)
    if mixed:
        raise BindingRefused("DETERMINISTIC_PLAN_INVALID", f"{MIXED_MODE}: {mixed}")
    caps = _bound(conn.execute(_CAPS, (tenant_id, revision_id)).fetchall(), plan)

    policy_row = conn.execute(
        "SELECT pv.version_no, pv.rules, pv.lifecycle, d.state, d.current_revision_no"
        " FROM policy_versions pv LEFT JOIN dependency_versions d ON d.tenant_id = pv.tenant_id"
        " AND d.dep_id = pv.id AND d.dep_type = 'POLICY' WHERE pv.tenant_id = %s AND pv.id = %s",
        (tenant_id, policy_id),
    ).fetchone()
    if (
        policy_row is None
        or policy_row[2] != "APPROVED"
        or policy_row[3] != "CURRENT"
        or (policy_row[4] != policy_row[0])
    ):
        raise BindingRefused("POLICY_NOT_CURRENT", "the policy version is not the approved current version")
    if not isinstance(policy_row[1], list):
        raise BindingRefused("POLICY_INVALID")
    try:
        policy = policy_from_rules(TenantId(tenant_id), int(policy_row[0]), policy_row[1])
    except (ValueError, KeyError, TypeError) as exc:
        raise BindingRefused("POLICY_INVALID") from exc

    contract_id = conn.execute(
        "SELECT contract_id FROM contract_revisions WHERE tenant_id = %s AND id = %s",
        (tenant_id, revision_id),
    ).fetchone()[0]
    watched = [
        contract_id, principal, *(c.capability_id for c in caps.values()),
        *(c.connector_id for c in caps.values()), *(c.connector_revision_id for c in caps.values()),
    ]  # fmt: skip
    if conn.execute(
        "SELECT 1 FROM dependency_versions WHERE tenant_id = %s AND dep_id = ANY(%s::uuid[])"
        " AND state = 'REVOKED' LIMIT 1",
        (tenant_id, watched),
    ).fetchone():
        raise BindingRefused("DEPENDENCY_REVOKED")

    revoked = {
        r[0]
        for r in conn.execute(
            "SELECT capability_id FROM run_capability_revocations WHERE tenant_id = %s AND run_id = %s",
            (tenant_id, run_id),
        ).fetchall()
    }
    granted = frozenset(
        CapabilityId(c.capability_id)
        for c in caps.values()
        if c.capability_id not in revoked
        and has_permission(conn, tenant_id, principal, "capability:read", c.capability_id)
        and has_permission(conn, tenant_id, principal, "connector:read", c.connector_id)
    )
    if len(granted) != len({c.capability_id for c in caps.values()}):
        raise BindingRefused("CAPABILITY_NOT_AUTHORIZED", "a capability is revoked or not granted")
    try:
        spec = build_spec(
            plan, {role: (CapabilityId(c.capability_id), c.version) for role, c in caps.items()}, refs
        )
    except PlanInvalid as exc:
        raise BindingRefused(exc.code, str(exc)) from exc
    unique = tuple({c.capability_id: c for c in caps.values()}.values())
    return Binding(tenant_id, run_id, principal, revision_id, plan, spec, policy, granted, unique)


def build_forge(
    binding: Binding, secrets: SecretResolver, privacy: PrivacyFilter, roots: FileRoots
) -> ForgeRegistry:
    """A registry of exactly the bound capabilities. Descriptors and adapters come from stored state."""
    registry = ForgeRegistry(
        PinnedPolicy(binding.policy), StructuredFieldFilter(privacy, frozenset(binding.plan.exact_fields))
    )
    tenant = TenantId(binding.tenant_id)
    try:
        for cap in binding.capabilities:
            registry.register(
                tenant, build_descriptor(cap), build_adapter(cap, secrets, roots), cap.destination
            )
    except BindingUnsupported as exc:
        raise BindingRefused(exc.code, str(exc)) from exc
    return registry


class PersistedShadowState:
    """The providers of `ShadowActivities`, backed by stored state. `spec_ref` is the id of a run in PLANNING.

    One call loads the binding once, so the registry, the spec and the grants of an activity come from the
    same transaction. Every refusal is a typed `BindingRefused`: nothing defaults."""

    def __init__(self, dsn: str, secrets: SecretResolver, privacy: PrivacyFilter, roots: FileRoots) -> None:
        self._dsn, self._secrets, self._privacy, self._roots = dsn, secrets, privacy, roots

    async def load(
        self, ctx: TenantContext, spec_ref: str
    ) -> tuple[ForgeRegistry, ShadowSpec, frozenset[CapabilityId]]:
        try:
            run_id = UUID(spec_ref)
        except ValueError as exc:
            raise BindingRefused("SPEC_REF_INVALID", "spec_ref is a run id") from exc
        tenant = UUID(str(ctx.tenant_id))

        def work() -> Binding:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, tenant):
                return load_binding(conn, tenant, run_id)

        binding = await asyncio.to_thread(work)
        forge = build_forge(binding, self._secrets, self._privacy, self._roots)
        return forge, binding.spec, binding.grants

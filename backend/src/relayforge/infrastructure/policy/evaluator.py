"""PORT-06 on PostgreSQL: the stored, configurable policy version decides a dispatch (SEC-19..23, INV-04).

The policy of a run is the version its contract revision pins (`contract_revisions.policy_version_id`), the
same dependency the claim re-checks (`POLICY_CHANGED`). Its `rules` are the rows API-070 stores. The decision
comes from `domain.policy.evaluate`, so the order never changes: a structural or HARD_DENY rule wins over
APPROVAL, APPROVAL wins over ALLOW, and no matching rule is a default deny. Every input is read from stored
server state. Nothing from a proposal or a model reaches the evaluator.

A run, version or capability that can not be loaded is a default deny, never an allow.
"""

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from relayforge.application.ports.types import PolicyDecision, PolicyOutcome, PolicyRequest
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext, TenantId
from relayforge.domain.policy import (
    PolicyEffect,
    PolicyInput,
    PolicyRule,
    PolicySet,
    RuleId,
    Verdict,
    evaluate,
)
from relayforge.domain.values import EffectClass, RunMode
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction


def _selector(rule: Mapping[str, Any], key: str, convert: Any) -> frozenset[Any] | None:
    value = rule.get(key)
    return None if value is None else frozenset(convert(v) for v in value)


def policy_set_from_rows(tenant_id: UUID, version_no: int, rules: Sequence[Mapping[str, Any]]) -> PolicySet:
    """The stored rule documents of one policy version as an immutable PolicySet."""
    return PolicySet(
        TenantId(tenant_id),
        version_no,
        tuple(
            PolicyRule(
                rule_id=str(r["rule_id"]),
                effect=PolicyEffect(r["effect"]),
                capabilities=_selector(r, "capabilities", lambda v: CapabilityId(UUID(str(v)))),
                destinations=_selector(r, "destinations", str),
                data_classes=_selector(r, "data_classes", str),
                modes=_selector(r, "modes", RunMode),
                effects=_selector(r, "effects", EffectClass),
            )
            for r in rules
        ),
    )


class PgPolicyEvaluator:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    async def evaluate(self, ctx: TenantContext, request: PolicyRequest) -> PolicyDecision:
        return await asyncio.to_thread(self._evaluate, ctx, request)

    def _evaluate(self, ctx: TenantContext, request: PolicyRequest) -> PolicyDecision:
        tenant = UUID(str(ctx.tenant_id))
        with self._connect() as conn, tenant_transaction(conn, tenant):
            row = conn.execute(
                "SELECT r.requested_by, r.contract_revision_id, pv.version_no, pv.rules, c.effect_class,"
                " c.tenant_id FROM runs r JOIN contract_revisions cr ON cr.tenant_id = r.tenant_id"
                " AND cr.id = r.contract_revision_id JOIN policy_versions pv ON pv.tenant_id = cr.tenant_id"
                " AND pv.id = cr.policy_version_id JOIN capabilities c ON c.tenant_id = r.tenant_id"
                " AND c.id = %s"
                " WHERE r.tenant_id = %s AND r.id = %s",
                (UUID(str(request.capability_id)), tenant, UUID(str(request.run_id))),
            ).fetchone()
            if row is None:
                return PolicyDecision(PolicyOutcome.DENY, (RuleId.DEFAULT_DENY.value,), 0)
            principal, revision_id, version_no, rules, effect_class, resource_tenant = row
            granted = frozenset(
                CapabilityId(g[0])
                for g in conn.execute(
                    "SELECT x.capability_id FROM contract_revision_capabilities x WHERE x.tenant_id = %s"
                    " AND x.contract_revision_id = %s AND NOT EXISTS ("
                    " SELECT 1 FROM run_capability_revocations v WHERE v.tenant_id = x.tenant_id"
                    " AND v.run_id = %s AND v.capability_id = x.capability_id)",
                    (tenant, revision_id, UUID(str(request.run_id))),
                ).fetchall()
            )
        try:
            policy = policy_set_from_rows(tenant, int(version_no), rules if isinstance(rules, list) else [])
        except (KeyError, TypeError, ValueError):  # a stored rule that cannot be read decides nothing
            return PolicyDecision(PolicyOutcome.DENY, (RuleId.DEFAULT_DENY.value,), int(version_no))
        result = evaluate(
            policy,
            PolicyInput(
                tenant_id=TenantId(tenant),
                principal_id=PrincipalId(principal) if principal is not None else None,
                resource_tenant_id=TenantId(resource_tenant),
                granted_capabilities=granted,
                capability_id=request.capability_id,
                effect_class=EffectClass(effect_class),
                mode=request.mode,
                destination=request.destination,
                data_class=request.data_class,
            ),
        )
        return PolicyDecision(PolicyOutcome(result.verdict.value), result.rule_ids, result.policy_version)


assert {v.value for v in Verdict} == {o.value for o in PolicyOutcome}  # noqa: S101  the mapping above is by name

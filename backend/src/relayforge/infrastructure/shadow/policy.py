"""The stored policy version as a `PolicySet`. Unknown fields or malformed selectors fail closed.

The API stores data classes in the vocabulary of its schema (`INTERNAL`). The evaluator compares the lower
case value of `DataClass` (`internal`), so the classes are lower-cased here. Without it an API-created rule
never matches and every read is denied."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from relayforge.domain.ids import CapabilityId, TenantContext, TenantId
from relayforge.domain.policy import PolicyEffect, PolicyRule, PolicySet
from relayforge.domain.values import EffectClass, RunMode

_FIELDS = {"rule_id", "effect", "capabilities", "destinations", "data_classes", "modes", "effects"}


def _selector(rule: Mapping[str, Any], key: str) -> list[str] | None:
    values = rule.get(key)
    if values is None:
        return None
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise ValueError("invalid policy selector")
    return values


def policy_from_rules(tenant: TenantId, version: int, rules: list[Mapping[str, Any]]) -> PolicySet:
    parsed = []
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) - _FIELDS:
            raise ValueError("invalid policy rule")
        capabilities = _selector(rule, "capabilities")
        destinations = _selector(rule, "destinations")
        classes = _selector(rule, "data_classes")
        modes = _selector(rule, "modes")
        effects = _selector(rule, "effects")
        parsed.append(
            PolicyRule(
                rule_id=rule["rule_id"],
                effect=PolicyEffect(rule["effect"]),
                capabilities=None
                if capabilities is None
                else frozenset(CapabilityId(UUID(x)) for x in capabilities),
                destinations=None if destinations is None else frozenset(destinations),
                data_classes=None if classes is None else frozenset(c.lower() for c in classes),
                modes=None if modes is None else frozenset(RunMode(x) for x in modes),
                effects=None if effects is None else frozenset(EffectClass(x) for x in effects),
            )
        )
    return PolicySet(tenant, version, tuple(parsed))


class PinnedPolicy:
    """The policy provider of one loaded binding. Another tenant gets the empty policy (default deny)."""

    def __init__(self, policy: PolicySet) -> None:
        self._policy = policy

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        if self._policy.tenant_id != ctx.tenant_id:
            return PolicySet(ctx.tenant_id, 0)
        return self._policy

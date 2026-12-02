"""Policy evaluation. Order of precedence: hard deny, approval required, allow, default deny (INV-04)."""

from __future__ import annotations

from relayforge.domain.policy.model import (
    DataClass,
    PolicyEffect,
    PolicyInput,
    PolicyResult,
    PolicySet,
    Verdict,
)
from relayforge.domain.policy.rule_ids import RuleId
from relayforge.domain.values import EffectClass, RunMode

_KNOWN_DATA_CLASSES = frozenset(c.value for c in DataClass)


def _structural_denies(policy: PolicySet, inp: PolicyInput) -> list[str]:
    out: list[str] = []
    if inp.principal_id is None:
        out.append(RuleId.NO_IDENTITY)
    if not (inp.tenant_id == policy.tenant_id == inp.resource_tenant_id):
        out.append(RuleId.TENANT_MISMATCH)
    if inp.data_class not in _KNOWN_DATA_CLASSES:
        out.append(RuleId.UNKNOWN_DATA_CLASS)
    if inp.capability_id not in inp.granted_capabilities:
        out.append(RuleId.NO_GRANT)
    if inp.effect_class is EffectClass.WRITE and inp.mode in (RunMode.SHADOW, RunMode.DRY_RUN):
        out.append(RuleId.MODE_FORBIDS_WRITE)
    return out


def evaluate(policy: PolicySet, inp: PolicyInput) -> PolicyResult:
    """Pure and total: the same inputs always give the same result, independent of rule order."""
    version = policy.version
    denies = _structural_denies(policy, inp)
    matched: dict[PolicyEffect, set[str]] = {e: set() for e in PolicyEffect}
    # Rules of another tenant's policy never apply (cross-tenant is denied above).
    for rule in policy.rules:
        if rule.matches(inp):
            matched[rule.effect].add(rule.rule_id)
    denies.extend(matched[PolicyEffect.HARD_DENY])
    if denies:
        return PolicyResult(Verdict.DENY, tuple(sorted(set(denies))), version)
    if matched[PolicyEffect.APPROVAL]:
        return PolicyResult(Verdict.APPROVAL_REQUIRED, tuple(sorted(matched[PolicyEffect.APPROVAL])), version)
    if matched[PolicyEffect.ALLOW]:
        return PolicyResult(Verdict.ALLOW, tuple(sorted(matched[PolicyEffect.ALLOW])), version)
    return PolicyResult(Verdict.DENY, (RuleId.DEFAULT_DENY.value,), version)

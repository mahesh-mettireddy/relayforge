"""Policy value types. Every decision input is a typed server-side field. Model output is never an input."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeVar

from relayforge.domain.ids import CapabilityId, PrincipalId, TenantId
from relayforge.domain.values import EffectClass, RunMode

T = TypeVar("T")


class DataClass(StrEnum):
    """Known data classifications. Any other value is denied (SECURITY section 7)."""

    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    PII = "pii"
    RESTRICTED = "restricted"


class PolicyEffect(StrEnum):
    ALLOW = "ALLOW"
    APPROVAL = "APPROVAL"
    HARD_DENY = "HARD_DENY"


class Verdict(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"


@dataclass(frozen=True)
class PolicyRule:
    """One rule. A `None` selector matches anything and is allowed only on HARD_DENY rules.

    ALLOW and APPROVAL rules must name capabilities, destinations and data classes explicitly, so a
    permissive rule can never be written by accident (default deny, SEC-19).
    """

    rule_id: str
    effect: PolicyEffect
    capabilities: frozenset[CapabilityId] | None = None
    destinations: frozenset[str] | None = None
    data_classes: frozenset[str] | None = None
    modes: frozenset[RunMode] | None = None
    effects: frozenset[EffectClass] | None = None

    def __post_init__(self) -> None:
        if not self.rule_id:
            raise ValueError("rule_id required")
        if self.effect is not PolicyEffect.HARD_DENY and (
            not self.capabilities or not self.destinations or not self.data_classes
        ):
            raise ValueError("ALLOW and APPROVAL rules need explicit selectors")
        for sel in (self.capabilities, self.destinations, self.data_classes, self.modes, self.effects):
            if sel is not None and len(sel) == 0:
                raise ValueError("empty selector matches nothing, use None for any")

    def matches(self, inp: PolicyInput) -> bool:
        return (
            _in(self.capabilities, inp.capability_id)
            and _in(self.destinations, inp.destination)
            and _in(self.data_classes, inp.data_class)
            and _in(self.modes, inp.mode)
            and _in(self.effects, inp.effect_class)
        )


def _in(selector: frozenset[T] | None, value: T) -> bool:
    return selector is None or value in selector


@dataclass(frozen=True)
class PolicySet:
    """An immutable policy revision for one tenant (SEC-22)."""

    tenant_id: TenantId
    version: int
    rules: Sequence[PolicyRule] = ()

    def __post_init__(self) -> None:
        if self.version < 0:
            raise ValueError("version must be non-negative")
        ids = [r.rule_id for r in self.rules]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate rule_id")


@dataclass(frozen=True)
class PolicyInput:
    """Everything the evaluator looks at. Built by the server from verified identity and stored state.

    `tenant_id` comes from the verified TenantContext, `resource_tenant_id` from the stored resource.
    `granted_capabilities` is the principal's membership grant set. There is deliberately no free-form
    field, so proposal text or any model output cannot reach a decision (SEC-23, THR-35).
    """

    tenant_id: TenantId
    principal_id: PrincipalId | None
    resource_tenant_id: TenantId
    granted_capabilities: frozenset[CapabilityId]
    capability_id: CapabilityId
    effect_class: EffectClass
    mode: RunMode
    destination: str
    data_class: str


@dataclass(frozen=True)
class PolicyResult:
    verdict: Verdict
    rule_ids: tuple[str, ...]
    policy_version: int

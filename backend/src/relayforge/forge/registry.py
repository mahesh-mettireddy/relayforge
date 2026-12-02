"""Forge registry: the only way a read adapter is invoked.

Every call passes, in order: registration lookup (per tenant), the default-deny policy decision, input
validation, the adapter, and the output privacy filter. Adapter output never reaches model context unfiltered
(INV-05). Only READ capabilities register; a WRITE descriptor is refused (ADR-22).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from relayforge.application.ports.adapters import ReadAdapter
from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.types import FilterRequest, ReadCall, ReadResult
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId, TenantContext, TenantId
from relayforge.domain.policy import PolicyInput, PolicySet, Verdict, evaluate
from relayforge.domain.values import CredentialClass, EffectClass, RunMode
from relayforge.forge.errors import PolicyDenied, PrivacyBlocked, Rejected


class PolicyProvider(Protocol):
    async def policy_for(self, ctx: TenantContext) -> PolicySet: ...


@dataclass(frozen=True)
class ReadAuthorization:
    """Server-side facts for the policy decision. Built from stored state, never from a proposal."""

    mode: RunMode
    granted_capabilities: frozenset[CapabilityId]


@dataclass(frozen=True)
class Registration:
    tenant_id: TenantId
    descriptor: AdapterDescriptor
    adapter: ReadAdapter
    destination: str  # policy destination, for example "sql:example-ledger"


class ForgeRegistry:
    def __init__(self, policies: PolicyProvider, privacy: PrivacyFilter) -> None:
        self._policies = policies
        self._privacy = privacy
        self._items: dict[tuple[TenantId, CapabilityId], Registration] = {}

    def register(
        self, tenant_id: TenantId, descriptor: AdapterDescriptor, adapter: ReadAdapter, destination: str
    ) -> None:
        d = descriptor
        if d.effect_class is not EffectClass.READ or d.credential_class is not CredentialClass.READ:
            raise Rejected("only READ capabilities are registered")
        if not destination:
            raise Rejected("a destination is required")
        key = (tenant_id, descriptor.capability_id)
        if key in self._items:
            raise Rejected("capability already registered")
        self._items[key] = Registration(tenant_id, descriptor, adapter, destination)

    def descriptors(self, ctx: TenantContext) -> Sequence[AdapterDescriptor]:
        return [r.descriptor for (t, _), r in self._items.items() if t == ctx.tenant_id]

    async def read(self, ctx: TenantContext, call: ReadCall, auth: ReadAuthorization) -> ReadResult:
        reg = self._items.get((ctx.tenant_id, call.capability_id))
        if reg is None or reg.descriptor.capability_version != call.capability_version:
            raise Rejected("capability is not registered")  # also the answer for another tenant's capability
        policy = await self._policies.policy_for(ctx)
        result = evaluate(
            policy,
            PolicyInput(
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                resource_tenant_id=reg.tenant_id,
                granted_capabilities=auth.granted_capabilities,
                capability_id=call.capability_id,
                effect_class=reg.descriptor.effect_class,
                mode=auth.mode,
                destination=reg.destination,
                data_class=reg.descriptor.data_classification.value.lower(),
            ),
        )
        if result.verdict is not Verdict.ALLOW:  # APPROVAL_REQUIRED never authorizes a read here
            raise PolicyDenied(result.rule_ids)
        outcome = await reg.adapter.validate_input(call)
        if not outcome.ok:
            raise Rejected("invalid input: " + "; ".join(outcome.errors))
        raw = await reg.adapter.read(ctx, call)
        filtered = await self._privacy.filter(ctx, FilterRequest(payload=dict(raw.data), direction="OUTPUT"))
        if not filtered.allowed or filtered.sanitized is None:
            raise PrivacyBlocked("output blocked by the privacy filter")
        return ReadResult(
            data=filtered.sanitized,
            resource_version=raw.resource_version,
            truncated=raw.truncated,
            provenance=raw.provenance,
        )

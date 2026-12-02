"""Forge registry ordering: lookup, policy, validation, adapter, privacy filter. Fakes only for the ports."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

import pytest

from relayforge.application.ports.types import (
    FilterRequest,
    FilterResult,
    ReadCall,
    ReadResult,
    ValidationOutcome,
)
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext, TenantId
from relayforge.domain.policy import PolicyEffect, PolicyRule, PolicySet
from relayforge.domain.values import CredentialClass, DataClassification, EffectClass, RunMode
from relayforge.forge.descriptors import read_descriptor
from relayforge.forge.errors import PolicyDenied, PrivacyBlocked, Rejected
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization

T = TenantId(uuid.uuid4())
CAP = CapabilityId(uuid.uuid4())
CTX = TenantContext(T, PrincipalId(uuid.uuid4()), "unit")
DEST = "sql:example"
ALLOW = PolicyRule("allow", PolicyEffect.ALLOW, frozenset({CAP}), frozenset({DEST}), frozenset({"internal"}))
AUTH = ReadAuthorization(RunMode.SHADOW, frozenset({CAP}))
CALL = ReadCall(CAP, 1, {"q": 1}, 10)


class Policies:
    def __init__(self, *rules: PolicyRule) -> None:
        self.rules = rules

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        return PolicySet(ctx.tenant_id, 3, self.rules)


class Privacy:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.seen: list[FilterRequest] = []

    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        self.seen.append(request)
        if not self.allowed:
            return FilterResult(False, None, {"blocked.x": 1})
        return FilterResult(True, {k: f"<{v}>" for k, v in request.payload.items()}, {})


class Adapter:
    def __init__(self, ok: bool = True) -> None:
        self.ok, self.reads = ok, 0

    async def validate_input(self, call: ReadCall) -> ValidationOutcome:
        return ValidationOutcome(self.ok, () if self.ok else ("bad",))

    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult:
        self.reads += 1
        return ReadResult({"name": "raw"}, "v1", False, ("sql:q",))


def desc(**kw: Any) -> AdapterDescriptor:
    base: Mapping[str, Any] = dict(adapter_id="a", capability_id=CAP, capability_key="k",
                                   data_classification=DataClassification.INTERNAL, input_schema={}, output_schema={},
                                   egress_requirements={}, resource_resolver="none")
    return read_descriptor(**{**base, **kw})


def build(policies: Policies, privacy: Privacy, adapter: Adapter) -> ForgeRegistry:
    reg = ForgeRegistry(policies, privacy)
    reg.register(T, desc(), adapter, DEST)
    return reg


async def test_allowed_read_returns_only_filtered_output() -> None:
    p, a = Privacy(), Adapter()
    res = await build(Policies(ALLOW), p, a).read(CTX, CALL, AUTH)
    assert res.data == {"name": "<raw>"} and p.seen[0].direction == "OUTPUT"
    assert res.resource_version == "v1" and res.provenance == ("sql:q",)


async def test_policy_is_checked_before_the_adapter_runs() -> None:
    a = Adapter()
    with pytest.raises(PolicyDenied):
        await build(Policies(), Privacy(), a).read(CTX, CALL, AUTH)
    approval = PolicyRule("ap", PolicyEffect.APPROVAL, frozenset({CAP}), frozenset({DEST}), frozenset({"internal"}))
    with pytest.raises(PolicyDenied):  # APPROVAL_REQUIRED is not an authorization to read here
        await build(Policies(ALLOW, approval), Privacy(), a).read(CTX, CALL, AUTH)
    assert a.reads == 0


async def test_invalid_input_never_reaches_the_adapter() -> None:
    a = Adapter(ok=False)
    with pytest.raises(Rejected, match="bad"):
        await build(Policies(ALLOW), Privacy(), a).read(CTX, CALL, AUTH)
    assert a.reads == 0


async def test_privacy_block_drops_the_output() -> None:
    with pytest.raises(PrivacyBlocked):
        await build(Policies(ALLOW), Privacy(allowed=False), Adapter()).read(CTX, CALL, AUTH)


async def test_unknown_capability_version_or_tenant() -> None:
    reg = build(Policies(ALLOW), Privacy(), Adapter())
    with pytest.raises(Rejected):
        await reg.read(CTX, ReadCall(CAP, 2, {}, 1), AUTH)
    with pytest.raises(Rejected):
        await reg.read(TenantContext(TenantId(uuid.uuid4()), CTX.principal_id, "x"), CALL, AUTH)
    assert reg.descriptors(CTX)[0].capability_id == CAP
    assert reg.descriptors(TenantContext(TenantId(uuid.uuid4()), None, "x")) == []


def test_write_capabilities_are_never_registered() -> None:
    reg = ForgeRegistry(Policies(), Privacy())
    write = AdapterDescriptor(**{**desc().__dict__, "effect_class": EffectClass.WRITE,
                                 "credential_class": CredentialClass.WRITE,
                                 "verification_capability_id": CapabilityId(uuid.uuid4())})
    with pytest.raises(Rejected, match="READ"):
        reg.register(T, write, Adapter(), DEST)
    reg.register(T, desc(), Adapter(), DEST)
    with pytest.raises(Rejected, match="already"):
        reg.register(T, desc(), Adapter(), DEST)
    with pytest.raises(Rejected):
        reg.register(TenantId(uuid.uuid4()), desc(), Adapter(), "")

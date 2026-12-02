"""TASK-44: the MCP read-only capability of the demo profile, registered from its declarative definition.

The definition under examples/ is loaded with the normal parser and registered through ForgeRegistry, so the
READ-only rule, the default-deny policy decision, the tool allowlist with its pinned descriptor hash and the
Presidio output filter all apply. Only the URL and the network are pointed at the local test server.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Mapping
from typing import Any

import pytest
from conftest import DEFINITION, TOKEN_REF, Server

from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.types import FilterRequest, FilterResult, ReadCall
from relayforge.domain.ids import PrincipalId, TenantContext
from relayforge.domain.policy import PolicySet, RuleId
from relayforge.domain.values import EffectClass, RunMode
from relayforge.forge.errors import PolicyDenied, Rejected
from relayforge.forge.mcp import (
    McpCapabilityDefinition,
    list_descriptor_hashes,
    load_definition,
    parse_definition,
    register_definition,
)
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization
from relayforge.infrastructure.credentials import FileSecretResolver

LOOPBACK = "127.0.0.0/8"
ARGS = {"base": "EUR", "quote": "USD", "rate_date": "2026-11-30"}


class Policies:
    def __init__(self, definition: McpCapabilityDefinition, *, allow: bool = True) -> None:
        self.rules = (definition.allow_rule("demo-allow-reference-rates"),) if allow else ()

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        return PolicySet(ctx.tenant_id, 1, self.rules)


class RecordingPrivacy:
    """Wraps the real Presidio filter and records what the registry sent through it."""

    def __init__(self, inner: PrivacyFilter) -> None:
        self.inner = inner
        self.requests: list[FilterRequest] = []

    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        self.requests.append(request)
        return await self.inner.filter(ctx, request)


def demo_definition(server: Server) -> McpCapabilityDefinition:
    """The shipped demo definition, retargeted from the compose service name to the local test server."""
    shipped = load_definition(DEFINITION)
    return dataclasses.replace(shipped, url=server.url, egress_networks=(LOOPBACK,))


def ctx_of(definition: McpCapabilityDefinition) -> TenantContext:
    return TenantContext(tenant_id=definition.tenant_id, principal_id=PrincipalId(uuid.uuid4()), request_id="t44")


def auth_of(definition: McpCapabilityDefinition, *, granted: bool = True) -> ReadAuthorization:
    return ReadAuthorization(RunMode.LIVE, frozenset({definition.capability_id}) if granted else frozenset())


def call_of(definition: McpCapabilityDefinition, tool: str = "get_reference_rate", arguments: object = ARGS) -> ReadCall:
    return ReadCall(definition.capability_id, 1, {"tool": tool, "arguments": arguments}, 1)  # type: ignore[arg-type]


def make_registry(
    definition: McpCapabilityDefinition, secrets: FileSecretResolver, privacy: RecordingPrivacy, *, allow: bool = True
) -> ForgeRegistry:
    registry = ForgeRegistry(Policies(definition, allow=allow), privacy)
    register_definition(registry, definition, secrets)
    return registry


# --- the shipped definition ---------------------------------------------------------------------------------


def test_shipped_definition_is_valid_read_only_and_holds_no_secret_value() -> None:
    shipped = load_definition(DEFINITION)
    assert shipped.build_descriptor().effect_class is EffectClass.READ
    assert set(shipped.tools) == {"get_reference_rate"}
    assert shipped.url == "http://example-mcp:8000/mcp" and shipped.token_secret_ref == TOKEN_REF
    assert "Bearer" not in DEFINITION.read_text()


async def test_pinned_hash_matches_the_real_server_listing(mcp_server: Server, secrets_resolver: FileSecretResolver) -> None:
    listed = await list_descriptor_hashes(mcp_server.url, TOKEN_REF, secrets_resolver, egress=EgressPolicy.of(LOOPBACK, allow_plain_http=True))
    assert listed.keys() == {"get_reference_rate"}
    assert load_definition(DEFINITION).tools == listed


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: {**d, "extra": 1},
        lambda d: {**d, "tools": {}},
        lambda d: {**d, "tools": {"get_reference_rate": "abc"}},
        lambda d: {**d, "egress_networks": ["not-a-network"]},
        lambda d: {**d, "data_classification": "SECRETISH"},
        lambda d: {k: v for k, v in d.items() if k != "token_secret_ref"},
    ],
)
def test_malformed_definitions_are_refused(mutate: Any) -> None:
    with pytest.raises(ValueError):
        parse_definition(mutate(json.loads(DEFINITION.read_text())))


# --- invocation through the registry ------------------------------------------------------------------------


async def test_read_through_registry_applies_policy_and_privacy(
    mcp_server: Server, secrets_resolver: FileSecretResolver, privacy: Any
) -> None:
    d = demo_definition(mcp_server)
    recorder = RecordingPrivacy(privacy)
    res = await make_registry(d, secrets_resolver, recorder).read(ctx_of(d), call_of(d), auth_of(d))
    assert res.data["rate"] == "1.0842" and res.data["synthetic"] == "true"
    assert res.provenance == ("mcp:get_reference_rate",)
    assert [r.direction for r in recorder.requests] == ["OUTPUT"]  # the adapter output went through the filter
    assert recorder.requests[0].payload["rate"] == "1.0842"


async def test_default_deny_and_missing_grant_never_reach_the_server(
    mcp_server: Server, secrets_resolver: FileSecretResolver, privacy: Any
) -> None:
    d = demo_definition(mcp_server)
    recorder = RecordingPrivacy(privacy)
    with pytest.raises(PolicyDenied) as exc:
        await make_registry(d, secrets_resolver, recorder, allow=False).read(ctx_of(d), call_of(d), auth_of(d))
    assert exc.value.rule_ids == (RuleId.DEFAULT_DENY.value,)
    with pytest.raises(PolicyDenied):
        await make_registry(d, secrets_resolver, recorder).read(ctx_of(d), call_of(d), auth_of(d, granted=False))
    assert recorder.requests == []


async def test_other_tenant_cannot_use_the_capability(
    mcp_server: Server, secrets_resolver: FileSecretResolver, privacy: Any
) -> None:
    d = demo_definition(mcp_server)
    other = TenantContext(tenant_id=uuid.uuid4(), principal_id=PrincipalId(uuid.uuid4()), request_id="t44")  # type: ignore[arg-type]
    with pytest.raises(Rejected, match="not registered"):
        await make_registry(d, secrets_resolver, RecordingPrivacy(privacy)).read(other, call_of(d), auth_of(d))


async def test_allowlist_blocks_a_tool_that_is_not_allowlisted(
    mcp_server: Server, secrets_resolver: FileSecretResolver, privacy: Any
) -> None:
    d = demo_definition(mcp_server)
    registry = make_registry(d, secrets_resolver, RecordingPrivacy(privacy))
    for tool in ("delete_everything", "list_tools", "get_reference_rate ", "GET_REFERENCE_RATE", ""):
        with pytest.raises(Rejected, match="allowlisted"):
            await registry.read(ctx_of(d), call_of(d, tool, {}), auth_of(d))
    # A tool the server really exposes is blocked too when the definition does not allow it.
    narrowed = dataclasses.replace(d, tools={"some_other_tool": "0" * 64})
    with pytest.raises(Rejected, match="allowlisted"):
        await make_registry(narrowed, secrets_resolver, RecordingPrivacy(privacy)).read(
            ctx_of(narrowed), call_of(narrowed), auth_of(narrowed)
        )


async def test_arguments_outside_the_pinned_schema_are_rejected(
    mcp_server: Server, secrets_resolver: FileSecretResolver, privacy: Any
) -> None:
    d = demo_definition(mcp_server)
    registry = make_registry(d, secrets_resolver, RecordingPrivacy(privacy))
    bad: list[Mapping[str, object]] = [{"base": "EUR"}, {**ARGS, "extra": "x"}, {**ARGS, "base": 5}]
    for arguments in bad:
        with pytest.raises(Rejected):
            await registry.read(ctx_of(d), call_of(d, arguments=arguments), auth_of(d))


async def test_pinned_hash_detects_a_changed_descriptor(
    changed_mcp_server: Server, secrets_resolver: FileSecretResolver, privacy: Any
) -> None:
    d = demo_definition(changed_mcp_server)  # the shipped hash is that of the unchanged server
    with pytest.raises(Rejected, match="descriptor drift"):
        await make_registry(d, secrets_resolver, RecordingPrivacy(privacy)).read(ctx_of(d), call_of(d), auth_of(d))
    listed = await list_descriptor_hashes(
        changed_mcp_server.url, TOKEN_REF, secrets_resolver, egress=EgressPolicy.of(LOOPBACK, allow_plain_http=True)
    )
    assert listed["get_reference_rate"] != d.tools["get_reference_rate"]
    # Re-pinning the reviewed new descriptor makes the same call succeed: the hash, not the server, is the authority.
    repinned = dataclasses.replace(d, tools={"get_reference_rate": listed["get_reference_rate"]})
    res = await make_registry(repinned, secrets_resolver, RecordingPrivacy(privacy)).read(
        ctx_of(repinned), call_of(repinned), auth_of(repinned)
    )
    assert res.data["rate"] == "1.0842"


async def test_registering_twice_is_refused(mcp_server: Server, secrets_resolver: FileSecretResolver, privacy: Any) -> None:
    d = demo_definition(mcp_server)
    registry = make_registry(d, secrets_resolver, RecordingPrivacy(privacy))
    with pytest.raises(Rejected, match="already registered"):
        register_definition(registry, d, secrets_resolver)

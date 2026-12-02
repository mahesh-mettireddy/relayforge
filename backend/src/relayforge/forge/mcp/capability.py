"""Declarative MCP read capability: parse a definition file and register it through the Forge registry.

A definition is data (JSON), not code. It names the tenant, the capability, the server URL, the secret
reference of the bearer token, the egress networks and, for every allowed tool, the pinned descriptor hash.
Registration goes through `ForgeRegistry.register`, so the READ-only rule, the default-deny policy decision
and the output privacy filter apply exactly as for any other capability. The file holds no secret value.
Unknown keys are refused so a typo cannot silently widen the allowlist.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from relayforge.application.ports.secrets import SecretResolver
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId, TenantId
from relayforge.domain.policy import PolicyEffect, PolicyRule
from relayforge.domain.values import DataClassification
from relayforge.forge.descriptors import read_descriptor
from relayforge.forge.errors import Rejected
from relayforge.forge.mcp.adapter import McpReadAdapter
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.forge.registry import ForgeRegistry

_KEYS = frozenset({
    "tenant_id", "capability_id", "capability_key", "adapter_id", "url", "token_secret_ref", "tools",
    "destination", "data_classification", "egress_networks", "allow_plain_http", "timeout_ms",
})
_HASH = re.compile(r"[0-9a-f]{64}")
_TOOL = re.compile(r"[A-Za-z0-9_.-]{1,64}")


@dataclass(frozen=True)
class McpCapabilityDefinition:
    tenant_id: TenantId
    capability_id: CapabilityId
    capability_key: str
    adapter_id: str
    url: str
    token_secret_ref: str
    tools: Mapping[str, str]  # allowlisted tool name -> pinned descriptor hash
    destination: str
    data_classification: DataClassification
    egress_networks: tuple[str, ...]
    allow_plain_http: bool
    timeout_ms: int

    def egress_policy(self) -> EgressPolicy:
        return EgressPolicy.of(*self.egress_networks, allow_plain_http=self.allow_plain_http)

    def build_adapter(self, secrets: SecretResolver) -> McpReadAdapter:
        return McpReadAdapter(
            self.url, self.token_secret_ref, secrets, self.tools,
            egress=self.egress_policy(), timeout_s=self.timeout_ms / 1000,
        )

    def build_descriptor(self) -> AdapterDescriptor:
        return read_descriptor(
            adapter_id=self.adapter_id,
            capability_id=self.capability_id,
            capability_key=self.capability_key,
            data_classification=self.data_classification,
            input_schema={
                "type": "object",
                "required": ["tool", "arguments"],
                "additionalProperties": False,
                "properties": {
                    "tool": {"type": "string", "enum": sorted(self.tools)},
                    "arguments": {"type": "object"},
                },
            },
            output_schema={"type": "object"},
            egress_requirements={"url": self.url, "networks": list(self.egress_networks)},
            resource_resolver="mcp-tool",
            timeout_ms=self.timeout_ms,
        )

    def allow_rule(self, rule_id: str) -> PolicyRule:
        """The explicit ALLOW rule a tenant policy needs for it. Nothing is allowed by default."""
        return PolicyRule(
            rule_id, PolicyEffect.ALLOW, frozenset({self.capability_id}), frozenset({self.destination}),
            frozenset({self.data_classification.value.lower()}),
        )


def _req(data: Mapping[str, Any], key: str, kind: type) -> Any:
    value = data.get(key)
    if not isinstance(value, kind) or isinstance(value, bool) != (kind is bool):
        raise ValueError(f"{key} is missing or has the wrong type")
    return value


def parse_definition(data: object) -> McpCapabilityDefinition:
    if not isinstance(data, dict):
        raise ValueError("an MCP capability definition is a JSON object")
    unknown = set(data) - _KEYS
    if unknown:
        raise ValueError("unknown keys: " + ",".join(sorted(unknown)))
    tools = _req(data, "tools", dict)
    if not tools:
        raise ValueError("tools must name at least one allowed tool")
    for name, digest in tools.items():
        if not _TOOL.fullmatch(name) or not isinstance(digest, str) or not _HASH.fullmatch(digest):
            raise ValueError("tools maps a tool name to a 64 character lowercase sha256 hex descriptor hash")
    networks = _req(data, "egress_networks", list)
    if not all(isinstance(n, str) for n in networks):
        raise ValueError("egress_networks are CIDR strings")
    try:
        classification = DataClassification[_req(data, "data_classification", str).upper()]
        tenant = TenantId(uuid.UUID(_req(data, "tenant_id", str)))
        capability = CapabilityId(uuid.UUID(_req(data, "capability_id", str)))
        EgressPolicy.of(*networks)  # validates the CIDRs
    except (KeyError, ValueError) as exc:
        raise ValueError(f"invalid definition: {exc}") from exc
    timeout_ms = _req(data, "timeout_ms", int)
    if timeout_ms < 1:
        raise ValueError("timeout_ms is positive")
    return McpCapabilityDefinition(
        tenant_id=tenant,
        capability_id=capability,
        capability_key=_req(data, "capability_key", str),
        adapter_id=_req(data, "adapter_id", str),
        url=_req(data, "url", str),
        token_secret_ref=_req(data, "token_secret_ref", str),
        tools=dict(tools),
        destination=_req(data, "destination", str),
        data_classification=classification,
        egress_networks=tuple(networks),
        allow_plain_http=_req(data, "allow_plain_http", bool),
        timeout_ms=timeout_ms,
    )


def load_definition(path: Path) -> McpCapabilityDefinition:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read the capability definition {path.name}") from exc
    return parse_definition(raw)


def register_definition(
    registry: ForgeRegistry, definition: McpCapabilityDefinition, secrets: SecretResolver
) -> None:
    """Registers through the normal registry path. A duplicate or a non-READ capability is refused there."""
    try:
        adapter = definition.build_adapter(secrets)
    except ValueError as exc:
        raise Rejected(f"capability definition refused: {exc}") from exc
    registry.register(definition.tenant_id, definition.build_descriptor(), adapter, definition.destination)

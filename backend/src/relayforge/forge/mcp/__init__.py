"""MCP read adapter (SEC-82)."""

from relayforge.forge.mcp.adapter import McpReadAdapter, descriptor_hash
from relayforge.forge.mcp.capability import (
    McpCapabilityDefinition,
    load_definition,
    parse_definition,
    register_definition,
)
from relayforge.forge.mcp.pin import list_descriptor_hashes

__all__ = [
    "McpCapabilityDefinition",
    "McpReadAdapter",
    "descriptor_hash",
    "list_descriptor_hashes",
    "load_definition",
    "parse_definition",
    "register_definition",
]

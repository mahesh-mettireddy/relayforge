"""Egress address policy shared by the REST and MCP adapters (SEC-81, SEC-86).

The host name is resolved on every connection, every resolved address is checked, and the connection goes to
the address that was checked. A DNS answer that changes between check and connect therefore cannot redirect
the call (DNS rebinding). Private, loopback and reserved ranges are denied unless the connector explicitly
allows the network. Link-local addresses (cloud metadata, 169.254.0.0/16, fe80::/10) are never allowed.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass

from relayforge.forge.errors import Rejected

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class EgressPolicy:
    """`allowed_networks` are the private networks this connector may reach (for example a subnet)."""

    allowed_networks: tuple[IpNetwork, ...] = ()
    allow_plain_http: bool = False

    @staticmethod
    def of(*cidrs: str, allow_plain_http: bool = False) -> EgressPolicy:
        return EgressPolicy(tuple(ipaddress.ip_network(c) for c in cidrs), allow_plain_http)

    def check_address(self, addr: IpAddress) -> None:
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
            raise Rejected("destination address is not allowed")
        if addr.is_global:
            return
        if not any(addr in net for net in self.allowed_networks if net.version == addr.version):
            raise Rejected("destination address is private and not allowed for this connector")


async def resolve_checked(policy: EgressPolicy, host: str, port: int) -> list[IpAddress]:
    """Resolve `host` now and return its addresses, all of which passed the policy."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise Rejected("destination does not resolve") from exc
    addrs: list[IpAddress] = []
    for info in infos:
        addr = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        if addr not in addrs:
            addrs.append(addr)
    if not addrs:
        raise Rejected("destination does not resolve")
    for addr in addrs:  # every answer must pass: a mixed answer is refused, not filtered
        policy.check_address(addr)
    return addrs


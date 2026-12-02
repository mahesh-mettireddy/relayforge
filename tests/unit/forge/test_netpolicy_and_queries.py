"""Pure checks of the egress policy, named SQL queries and REST request templates (no network)."""

from __future__ import annotations

import ipaddress

import pytest

from relayforge.forge.errors import Rejected
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.forge.rest import RestRequest
from relayforge.forge.sql import NamedQuery


@pytest.mark.parametrize("addr", ["169.254.169.254", "fe80::1", "::ffff:169.254.169.254", "0.0.0.0", "ff02::1"])  # noqa: S104
def test_never_allowed(addr: str) -> None:
    with pytest.raises(Rejected):
        EgressPolicy.of("0.0.0.0/0", "::/0").check_address(ipaddress.ip_address(addr))  # noqa: S104


@pytest.mark.parametrize("addr", ["10.0.0.1", "127.0.0.1", "::1", "192.168.0.1", "::ffff:10.0.0.1", "fc00::1"])
def test_private_denied_by_default(addr: str) -> None:
    with pytest.raises(Rejected):
        EgressPolicy().check_address(ipaddress.ip_address(addr))


def test_allowlisted_private_network_and_public() -> None:
    EgressPolicy.of("10.0.0.0/8").check_address(ipaddress.ip_address("10.2.3.4"))
    EgressPolicy().check_address(ipaddress.ip_address("8.8.8.8"))
    with pytest.raises(Rejected):
        EgressPolicy.of("10.0.0.0/8").check_address(ipaddress.ip_address("192.168.1.1"))


@pytest.mark.parametrize(("sql", "params", "tenant"), [
    ("SELECT 1; SELECT 2", {}, None),
    ("UPDATE t SET a = 1", {}, None),
    ("SELECT a FROM t WHERE a = %(a)s", {}, None),
    ("SELECT a FROM t", {"a": int}, None),
    ("SELECT a FROM t WHERE x = %(t)s", {"t": str}, "t"),
    ("SELECT a FROM t WHERE x = %(a)s", {"a": float}, None),
])
def test_named_query_declaration_is_strict(sql: str, params: dict[str, type], tenant: str | None) -> None:
    with pytest.raises(ValueError):
        NamedQuery("q", sql, params, tenant_param=tenant)


@pytest.mark.parametrize(("path", "params", "fields"), [
    ("tickets/{id}", {"id": int}, {"id": int}),
    ("/tickets/{id}?x=1", {"id": int}, {"id": int}),
    ("/tickets/{id}", {}, {"id": int}),
    ("/tickets/{id}", {"id": float}, {"id": int}),
    ("/tickets/{id}", {"id": int}, {}),
])
def test_rest_request_declaration_is_strict(path: str, params: dict[str, type], fields: dict[str, type]) -> None:
    with pytest.raises(ValueError):
        RestRequest("r", path, params, fields)

"""SEC-81: REST read adapter against the real example ticket service and small hostile local servers."""

from __future__ import annotations

import ipaddress
import json
import socket
import threading
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from forgeutil import TENANT_A, Tickets, ctx_for, write_secret

from relayforge.application.ports.types import ReadCall
from relayforge.forge.errors import Rejected, UpstreamError
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.forge.rest import RestReadAdapter, RestRequest
from relayforge.infrastructure.credentials import FileSecretResolver

LOOPBACK = EgressPolicy.of("127.0.0.0/8", allow_plain_http=True)
REQS = [
    RestRequest("ticket_by_id", "/tickets/{ticket_id}", {"ticket_id": int},
                {"id": int, "reference": str, "title": str, "status": str}),
]


def call(ticket_id: object) -> ReadCall:
    return ReadCall(uuid.uuid4(), 1, {"request": "ticket_by_id", "params": {"ticket_id": ticket_id}}, 10)  # type: ignore[arg-type]


def adapter(base: str, ref: str, secrets: FileSecretResolver, egress: EgressPolicy = LOOPBACK, **kw: object) -> RestReadAdapter:
    return RestReadAdapter(base, ref, secrets, REQS, egress=egress, **kw)  # type: ignore[arg-type]


async def test_reads_a_ticket_with_the_scoped_token(tickets: Tickets, secrets_resolver: FileSecretResolver) -> None:
    res = await adapter(tickets.base, tickets.read_ref, secrets_resolver).read(ctx_for(TENANT_A), call(tickets.ticket_id))
    assert res.data["id"] == tickets.ticket_id and res.data["reference"] == "SYN-T-000001"
    assert set(res.data) == {"id", "reference", "title", "status"}  # undeclared fields (body) are dropped


async def test_private_destinations_are_denied_by_default(tickets: Tickets, secrets_resolver: FileSecretResolver) -> None:
    a = adapter(tickets.base, tickets.read_ref, secrets_resolver, egress=EgressPolicy(allow_plain_http=True))
    with pytest.raises(Rejected, match="private"):
        await a.read(ctx_for(TENANT_A), call(tickets.ticket_id))


async def test_plain_http_needs_an_explicit_decision(tickets: Tickets, secrets_resolver: FileSecretResolver) -> None:
    with pytest.raises(ValueError):
        adapter(tickets.base, tickets.read_ref, secrets_resolver, egress=EgressPolicy.of("127.0.0.0/8"))


@pytest.mark.parametrize("addr", ["169.254.169.254", "fe80::1", "0.0.0.0", "224.0.0.1", "::ffff:169.254.169.254"])  # noqa: S104
def test_link_local_and_special_addresses_are_never_allowed(addr: str) -> None:
    everything = EgressPolicy.of("0.0.0.0/0", "::/0")  # noqa: S104 (the policy under test)
    with pytest.raises(Rejected):
        everything.check_address(ipaddress.ip_address(addr))


@pytest.mark.parametrize("addr", ["10.0.0.5", "172.16.1.1", "192.168.1.1", "127.0.0.1", "::1", "fd00::1", "100.64.0.1"])
def test_private_ranges_need_an_allowlisted_network(addr: str) -> None:
    with pytest.raises(Rejected):
        EgressPolicy().check_address(ipaddress.ip_address(addr))
    EgressPolicy.of(f"{addr}/32" if ":" not in addr else f"{addr}/128").check_address(ipaddress.ip_address(addr))


def test_public_addresses_pass() -> None:
    EgressPolicy().check_address(ipaddress.ip_address("93.184.216.34"))


async def test_dns_is_resolved_on_every_call_and_every_answer_is_checked(
    tickets: Tickets, secrets_resolver: FileSecretResolver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DNS rebinding: the first answer is allowed, the second points at the metadata address."""
    real = socket.getaddrinfo
    answers = iter(["127.0.0.1", "169.254.169.254"])
    port = int(tickets.base.rsplit(":", 1)[1])

    def fake(host: object, p: object, *a: object, **k: object) -> list[tuple[object, ...]]:
        if host == "rebind.test":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(answers), port))]
        return real(host, p, *a, **k)  # type: ignore[arg-type,return-value]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    a = adapter(f"http://rebind.test:{port}", tickets.read_ref, secrets_resolver, egress=EgressPolicy.of("0.0.0.0/0", allow_plain_http=True))  # noqa: S104
    assert (await a.read(ctx_for(TENANT_A), call(tickets.ticket_id))).data["id"] == tickets.ticket_id
    with pytest.raises(Rejected):
        await a.read(ctx_for(TENANT_A), call(tickets.ticket_id))


async def test_a_mixed_dns_answer_is_refused(secrets_resolver: FileSecretResolver, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(host: object, p: object, *a: object, **k: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 80))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    a = adapter("http://mixed.test", "tickets-read-token", secrets_resolver, egress=EgressPolicy(allow_plain_http=True))
    with pytest.raises(Rejected, match="private"):
        await a.read(ctx_for(TENANT_A), call(1))


async def test_wrong_token_fails_and_is_never_echoed(tickets: Tickets, secret_dir: Path, secrets_resolver: FileSecretResolver) -> None:
    wrong = write_secret(secret_dir, "wrong-token", "wrong-" + uuid.uuid4().hex)
    with pytest.raises(UpstreamError) as exc:
        await adapter(tickets.base, "wrong-token", secrets_resolver).read(ctx_for(TENANT_A), call(tickets.ticket_id))
    assert exc.value.code == "HTTP_401" and wrong not in str(exc.value)


async def test_the_write_scope_is_not_used_by_a_read_adapter(tickets: Tickets, secret_dir: Path, secrets_resolver: FileSecretResolver) -> None:
    write_secret(secret_dir, "tickets-write-token", tickets.write_token)
    with pytest.raises(UpstreamError) as exc:  # the service itself refuses the write credential on reads
        await adapter(tickets.base, "tickets-write-token", secrets_resolver).read(ctx_for(TENANT_A), call(tickets.ticket_id))
    assert exc.value.code == "HTTP_403"


async def test_unknown_ticket_and_bad_parameters(tickets: Tickets, secrets_resolver: FileSecretResolver) -> None:
    a = adapter(tickets.base, tickets.read_ref, secrets_resolver)
    with pytest.raises(UpstreamError) as exc:
        await a.read(ctx_for(TENANT_A), call(999999))
    assert exc.value.code == "HTTP_404"
    for bad in ("1", -1, 1.5, True, None, "../admin"):
        assert not (await a.validate_input(call(bad))).ok
    assert not (await a.validate_input(ReadCall(uuid.uuid4(), 1, {"request": "other", "params": {}}, 1))).ok  # type: ignore[arg-type]


class _Hostile(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        mode = self.server.mode  # type: ignore[attr-defined]
        if mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
            return
        if mode == "big":
            body = json.dumps({"id": 1, "reference": "x" * 200_000, "title": "t", "status": "s"}).encode()
        elif mode == "schema":
            body = json.dumps({"id": "1", "reference": "r", "title": "t", "status": "s"}).encode()
        elif mode == "notjson":
            body = b"<html>"
        else:
            body = json.dumps({"id": 1, "reference": "r", "title": "t", "status": "s"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html" if mode == "notjson" else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


@pytest.fixture()
def hostile() -> Iterator[ThreadingHTTPServer]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Hostile)
    server.mode = "ok"  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(("mode", "needle"), [("redirect", "redirect"), ("big", "too large"), ("schema", "schema"), ("notjson", "content type")])
async def test_hostile_responses_are_refused(
    hostile: ThreadingHTTPServer, tickets: Tickets, secrets_resolver: FileSecretResolver, mode: str, needle: str
) -> None:
    hostile.mode = mode  # type: ignore[attr-defined]
    a = adapter(f"http://127.0.0.1:{hostile.server_address[1]}", tickets.read_ref, secrets_resolver)
    with pytest.raises((Rejected, UpstreamError), match=needle):
        await a.read(ctx_for(TENANT_A), call(1))


def test_https_verifies_certificate_and_hostname() -> None:
    import ssl

    from relayforge.forge.rest.adapter import _PinnedHTTPS

    conn = _PinnedHTTPS("example.test", 443, "93.184.216.34", 1.0)
    ctx = conn._context  # type: ignore[attr-defined]  # noqa: SLF001
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_base_url_must_be_a_clean_origin(secrets_resolver: FileSecretResolver) -> None:
    for bad in ("ftp://x", "https://user:pw@x", "https://x/path", "https://x/?q=1", "x.test"):
        with pytest.raises(ValueError):
            adapter(bad, "tickets-read-token", secrets_resolver)

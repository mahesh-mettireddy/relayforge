"""TASK-36: the write adapter against the real example ticket service and against scripted misbehaving servers.
Oracles: DSP-07 (classification), DSP-06 (credentials, egress), D-A21 (separate read and write credentials)."""
import socket
import threading
import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import pytest

from relayforge.application.ports.secrets import Secret, SecretError
from relayforge.application.ports.types import (
    DispatchOutcome,
    ReconcileLookup,
    ReconcileOutcome,
    VerificationOutcome,
    VerifyRequest,
    WriteCall,
)
from relayforge.domain.ids import ActionId, CapabilityId, TenantContext, TenantId
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.forge.write.ticket import TicketServiceAdapter

pytestmark = pytest.mark.asyncio


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


LOOPBACK = EgressPolicy.of("127.0.0.0/8", allow_plain_http=True)
CTX = TenantContext(TenantId(uuid.uuid4()), None, "req")


class Secrets:
    def __init__(self, values: dict[str, str]) -> None:
        self.values = values
        self.resolved: list[str] = []

    def resolve(self, ref: str) -> Secret:
        self.resolved.append(ref)
        if ref not in self.values:
            raise SecretError("unavailable")
        return Secret(self.values[ref])


def make(service: SimpleNamespace, **kw: object) -> tuple[TicketServiceAdapter, Secrets]:
    secrets = Secrets({"w": service.write, "r": service.read})
    base = kw.pop("base", service.base)
    adapter = TicketServiceAdapter(str(base), "w", "r", secrets, egress=kw.pop("egress", LOOPBACK),  # type: ignore[arg-type]
                                   **kw)  # type: ignore[arg-type]
    return adapter, secrets


def call(key: str | None = None, **args: str) -> WriteCall:
    ref = f"INV-{uuid.uuid4().hex[:10]}"
    arguments = {"reference": ref, "title": "Reconcile invoice", "body": "amount mismatch", "priority": "high", **args}
    return WriteCall(CapabilityId(uuid.uuid4()), 1, arguments, key or f"rf1-{uuid.uuid4().hex}")


class Scripted:
    """A one-port raw TCP server. `script` gets the connection and the bytes of the request head."""

    def __init__(self, script: Callable[[socket.socket, bytes], None]) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.requests: list[bytes] = []
        self._script = script
        self._t = threading.Thread(target=self._serve, daemon=True)
        self._t.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            conn.settimeout(3)
            try:
                head = b""
                while b"\r\n\r\n" not in head:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    head += chunk
                self.requests.append(head)
                self._script(conn, head)
            except OSError:
                pass
            finally:
                conn.close()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.sock.close()


@pytest.fixture()
def scripted() -> Iterator[Callable[[Callable[[socket.socket, bytes], None]], Scripted]]:
    made: list[Scripted] = []

    def build(script: Callable[[socket.socket, bytes], None]) -> Scripted:
        s = Scripted(script)
        made.append(s)
        return s

    yield build
    for s in made:
        s.close()


def reply(status: str, body: bytes = b"{}", ctype: str = "application/json") -> Callable[[socket.socket, bytes], None]:
    def script(conn: socket.socket, head: bytes) -> None:
        conn.sendall(f"HTTP/1.1 {status}\r\nContent-Type: {ctype}\r\nContent-Length: {len(body)}\r\n"
                     f"Connection: close\r\n\r\n".encode() + body)

    return script


# ---------------------------------------------------------------- against the real service
async def test_create_is_reported_and_read_back_independently(service: SimpleNamespace) -> None:
    adapter, _ = make(service)
    c = call()
    result = await adapter.dispatch(CTX, c)
    assert result.outcome is DispatchOutcome.SUCCESS_REPORTED and result.receipt
    ref = result.receipt["external_reference"]
    assert (await adapter.lookup(CTX, ReconcileLookup(ActionId(uuid.uuid4()), c.idempotency_key))).outcome is (
        ReconcileOutcome.FOUND)
    verified = await adapter.verify(CTX, VerifyRequest(ActionId(uuid.uuid4()), CapabilityId(uuid.uuid4()), {
        "idempotency_key": c.idempotency_key, "arguments": dict(c.arguments)}))
    assert verified.outcome is VerificationOutcome.VERIFIED_SUCCESS and verified.observed == {"ticket_id": int(ref)}


async def test_replay_with_the_same_key_is_one_ticket(service: SimpleNamespace) -> None:
    adapter, _ = make(service)
    c = call()
    first, second = await adapter.dispatch(CTX, c), await adapter.dispatch(CTX, c)
    assert first.receipt and second.receipt
    assert first.receipt["external_reference"] == second.receipt["external_reference"]
    assert second.receipt["replayed"] is True


async def test_same_key_with_another_payload_is_a_definitive_refusal(service: SimpleNamespace) -> None:
    adapter, _ = make(service)
    c = call()
    await adapter.dispatch(CTX, c)
    other = WriteCall(c.capability_id, 1, {**c.arguments, "title": "Different"}, c.idempotency_key)
    result = await adapter.dispatch(CTX, other)
    assert result.outcome is DispatchOutcome.DEFINITIVE_FAILURE and result.receipt == {
        "error_code": "HTTP_409", "retryable": False}


async def test_wrong_write_credential_is_a_definitive_refusal(service: SimpleNamespace) -> None:
    adapter = TicketServiceAdapter(service.base, "w", "r", Secrets({"w": "x" * 24, "r": service.read}), egress=LOOPBACK)
    result = await adapter.dispatch(CTX, call())
    assert result.outcome is DispatchOutcome.DEFINITIVE_FAILURE and result.receipt
    assert result.receipt["error_code"] == "HTTP_401"


async def test_the_read_credential_cannot_write_and_the_write_credential_cannot_read(service: SimpleNamespace) -> None:
    swapped = TicketServiceAdapter(service.base, "w", "r", Secrets({"w": service.read, "r": service.write}),
                                   egress=LOOPBACK)
    result = await swapped.dispatch(CTX, call())
    assert result.outcome is DispatchOutcome.DEFINITIVE_FAILURE and result.receipt
    assert result.receipt["error_code"] == "HTTP_403"
    assert (await swapped.lookup(CTX, ReconcileLookup(ActionId(uuid.uuid4()), "rf1-" + "a" * 20))).outcome is (
        ReconcileOutcome.INCONCLUSIVE)


async def test_absent_key_is_absent_and_a_missing_ticket_is_a_discrepancy_after_a_reported_success(
    service: SimpleNamespace,
) -> None:
    adapter, _ = make(service)
    key = "rf1-" + uuid.uuid4().hex
    assert (await adapter.lookup(CTX, ReconcileLookup(ActionId(uuid.uuid4()), key))).outcome is ReconcileOutcome.ABSENT
    seen = await adapter.verify(CTX, VerifyRequest(ActionId(uuid.uuid4()), CapabilityId(uuid.uuid4()), {
        "idempotency_key": key, "arguments": {"reference": "X", "title": "T"}}))
    assert seen.outcome is VerificationOutcome.DISCREPANCY


async def test_read_back_that_differs_from_the_approved_arguments_is_a_discrepancy(service: SimpleNamespace) -> None:
    adapter, _ = make(service)
    c = call()
    await adapter.dispatch(CTX, c)
    out = await adapter.verify(CTX, VerifyRequest(ActionId(uuid.uuid4()), CapabilityId(uuid.uuid4()), {
        "idempotency_key": c.idempotency_key, "arguments": {**c.arguments, "title": "Something else"}}))
    assert out.outcome is VerificationOutcome.DISCREPANCY and out.observed and out.observed["differs"] == ["title"]


async def test_connection_refused_is_not_sent_and_retryable(service: SimpleNamespace) -> None:
    adapter, _ = make(service, base=f"http://127.0.0.1:{free_port()}")
    result = await adapter.dispatch(CTX, call())
    assert result.outcome is DispatchOutcome.NOT_SENT and result.receipt == {
        "error_code": "CONNECT_FAILED", "retryable": True}


async def test_unavailable_credential_sends_nothing(service: SimpleNamespace) -> None:
    adapter = TicketServiceAdapter(service.base, "w", "r", Secrets({}), egress=LOOPBACK)
    result = await adapter.dispatch(CTX, call())
    assert result.outcome is DispatchOutcome.NOT_SENT and result.receipt
    assert result.receipt["error_code"] == "CREDENTIAL_UNAVAILABLE"


async def test_private_destination_is_refused_without_an_explicit_egress_allowance(service: SimpleNamespace) -> None:
    adapter, secrets = make(service, egress=EgressPolicy(allow_plain_http=True))
    result = await adapter.dispatch(CTX, call())
    assert result.outcome is DispatchOutcome.NOT_SENT and result.receipt
    assert result.receipt["error_code"] == "EGRESS_REFUSED"


async def test_invalid_arguments_are_rejected_before_any_connection(service: SimpleNamespace) -> None:
    adapter, secrets = make(service)
    bad = WriteCall(CapabilityId(uuid.uuid4()), 1, {"reference": "R", "title": "T", "assignee": "x"}, "rf1-" + "b" * 20)
    verdict = await adapter.validate(bad)
    assert not verdict.ok and "unknown field assignee" in verdict.errors
    result = await adapter.dispatch(CTX, bad)
    assert result.outcome is DispatchOutcome.NOT_SENT and result.receipt
    assert result.receipt == {"error_code": "INVALID_ARGUMENTS", "retryable": False}


async def test_constructor_refuses_unsafe_configuration(service: SimpleNamespace) -> None:
    with pytest.raises(ValueError, match="different"):
        TicketServiceAdapter(service.base, "same", "same", Secrets({}), egress=LOOPBACK)
    with pytest.raises(ValueError, match="plain http"):
        TicketServiceAdapter(service.base, "w", "r", Secrets({}))
    with pytest.raises(ValueError, match="credentials"):
        TicketServiceAdapter("http://u:p@127.0.0.1:1", "w", "r", Secrets({}), egress=LOOPBACK)
    with pytest.raises(ValueError, match="origin only"):
        TicketServiceAdapter(service.base + "/tickets", "w", "r", Secrets({}), egress=LOOPBACK)


# ---------------------------------------------------------------- misbehaving targets: everything after the send is unknown
async def test_no_answer_is_unknown_not_failure(scripted: Callable[..., Scripted], service: SimpleNamespace) -> None:
    import time

    srv = scripted(lambda conn, head: time.sleep(2))
    adapter, _ = make(service, base=srv.base, timeout_s=0.5)
    assert (await adapter.dispatch(CTX, call())).outcome is DispatchOutcome.UNKNOWN
    assert len(srv.requests) == 1  # the request did arrive: the effect may exist


async def test_reset_after_the_request_is_unknown(scripted: Callable[..., Scripted], service: SimpleNamespace) -> None:
    srv = scripted(lambda conn, head: None)  # reads the request, closes without answering
    adapter, _ = make(service, base=srv.base)
    assert (await adapter.dispatch(CTX, call())).outcome is DispatchOutcome.UNKNOWN


@pytest.mark.parametrize("status", ["500 Internal Server Error", "503 Service Unavailable", "429 Too Many Requests",
                                    "302 Found", "202 Accepted", "404 Not Found"])
async def test_statuses_that_do_not_prove_a_refusal_are_unknown(
    scripted: Callable[..., Scripted], service: SimpleNamespace, status: str
) -> None:
    srv = scripted(reply(status, b'{"error": {"code": "X"}}'))
    adapter, _ = make(service, base=srv.base)
    assert (await adapter.dispatch(CTX, call())).outcome is DispatchOutcome.UNKNOWN


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"id": "7"}', b"{}"])
async def test_a_success_status_with_an_unusable_body_is_unknown(
    scripted: Callable[..., Scripted], service: SimpleNamespace, body: bytes
) -> None:
    srv = scripted(reply("201 Created", body))
    adapter, _ = make(service, base=srv.base)
    assert (await adapter.dispatch(CTX, call())).outcome is DispatchOutcome.UNKNOWN


async def test_oversized_answer_is_unknown(scripted: Callable[..., Scripted], service: SimpleNamespace) -> None:
    srv = scripted(reply("201 Created", b'{"id": 1, "pad": "' + b"x" * 5000 + b'"}'))
    adapter, _ = make(service, base=srv.base, max_response_bytes=1024)
    assert (await adapter.dispatch(CTX, call())).outcome is DispatchOutcome.UNKNOWN


async def test_redirects_are_not_followed_and_credentials_do_not_travel(
    scripted: Callable[..., Scripted], service: SimpleNamespace
) -> None:
    target = scripted(reply("200 OK"))
    redirecting = scripted(lambda conn, head: conn.sendall(
        f"HTTP/1.1 307 Temporary Redirect\r\nLocation: {target.base}/tickets\r\nContent-Length: 0\r\n"
        f"Connection: close\r\n\r\n".encode()))
    adapter, _ = make(service, base=redirecting.base)
    assert (await adapter.dispatch(CTX, call())).outcome is DispatchOutcome.UNKNOWN
    assert target.requests == []


async def test_each_request_carries_only_its_own_credential_and_the_idempotency_key(
    scripted: Callable[..., Scripted], service: SimpleNamespace
) -> None:
    srv = scripted(reply("200 OK", b'{"items": []}'))
    adapter, secrets = make(service, base=srv.base)
    c = call()
    await adapter.dispatch(CTX, c)  # answered with a list: unusable as a ticket, unknown
    await adapter.lookup(CTX, ReconcileLookup(ActionId(uuid.uuid4()), c.idempotency_key))
    write_req, read_req = (r.decode().lower() for r in srv.requests)
    assert write_req.startswith("post /tickets ") and f"authorization: bearer {service.write}".lower() in write_req
    assert f"idempotency-key: {c.idempotency_key}".lower() in write_req and service.read.lower() not in write_req
    assert read_req.startswith("get /tickets?idempotency_key=") and service.write.lower() not in read_req
    assert secrets.resolved == ["w", "r"]

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from ticket_service.server import make_server
from ticket_service.store import TicketStore

READ = "test-read-token-0123456789"
WRITE = "test-write-token-0123456789"
PAYLOAD = {"reference": "SYN-T-000001", "title": "Amount mismatch SYN-T-000001", "body": "settlement 10.01 ledger 10.00"}


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def call(self, method: str, path: str, body: object = None, token: str | None = None,
             headers: dict[str, str] | None = None, raw: bytes | None = None) -> tuple[int, dict, dict[str, str]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if token:
            h["Authorization"] = f"Bearer {token}"
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=data, headers=h)
        resp = conn.getresponse()
        text = resp.read()
        out = (resp.status, json.loads(text) if text else {}, {k.lower(): v for k, v in resp.getheaders()})
        conn.close()
        return out

    def create(self, key: str, body: object = PAYLOAD, token: str = WRITE) -> tuple[int, dict, dict[str, str]]:
        return self.call("POST", "/tickets", body, token, {"Idempotency-Key": key})


@pytest.fixture
def service(tmp_path: Path) -> Iterator[tuple[Client, Path]]:
    db = tmp_path / "tickets.sqlite3"
    server = make_server(TicketStore(db), READ, WRITE)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield Client(server.server_address[1]), db
    server.shutdown()
    server.server_close()


def test_health_needs_no_token(service: tuple[Client, Path]) -> None:
    status, body, _ = service[0].call("GET", "/health")
    assert (status, body) == (200, {"status": "ok"})


def test_create_then_read_with_the_read_token(service: tuple[Client, Path]) -> None:
    c = service[0]
    status, ticket, headers = c.create("key-000001")
    assert status == 201
    assert headers["location"] == f"/tickets/{ticket['id']}"
    assert ticket["status"] == "open" and ticket["priority"] == "normal"
    got_status, got, _ = c.call("GET", f"/tickets/{ticket['id']}", token=READ)
    assert (got_status, got) == (200, ticket)


def test_same_key_and_payload_returns_the_same_ticket(service: tuple[Client, Path]) -> None:
    c = service[0]
    _, first, _ = c.create("key-000002")
    status, second, headers = c.create("key-000002")
    assert status == 200 and second == first
    assert headers["idempotent-replayed"] == "true"
    _, listing, _ = c.call("GET", "/tickets?reference=SYN-T-000001", token=READ)
    assert len(listing["items"]) == 1


def test_defaults_are_part_of_the_payload_identity(service: tuple[Client, Path]) -> None:
    c = service[0]
    c.create("key-000003", {"reference": "R1", "title": "t"})
    status, _, _ = c.create("key-000003", {"reference": "R1", "title": "t", "priority": "normal", "body": ""})
    assert status == 200


def test_same_key_with_a_different_payload_conflicts_and_creates_nothing(service: tuple[Client, Path]) -> None:
    c = service[0]
    c.create("key-000004")
    status, body, _ = c.create("key-000004", {**PAYLOAD, "title": "something else"})
    assert status == 409 and body["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    _, listing, _ = c.call("GET", "/tickets?idempotency_key=key-000004", token=READ)
    assert len(listing["items"]) == 1 and listing["items"][0]["title"] == PAYLOAD["title"]


def test_lookup_by_key_reconciles_after_a_lost_response(service: tuple[Client, Path]) -> None:
    c = service[0]
    _, listing, _ = c.call("GET", "/tickets?idempotency_key=key-lost-01", token=READ)
    assert listing["items"] == []  # absent: the write never happened
    c.create("key-lost-01")  # the write happened, the caller never saw the response
    _, listing, _ = c.call("GET", "/tickets?idempotency_key=key-lost-01", token=READ)
    assert [t["reference"] for t in listing["items"]] == ["SYN-T-000001"]


def test_concurrent_requests_with_one_key_create_one_ticket(service: tuple[Client, Path]) -> None:
    c = service[0]
    results: list[tuple[int, dict, dict[str, str]]] = []
    lock = threading.Lock()

    def worker() -> None:
        r = c.create("key-race-001")
        with lock:
            results.append(r)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r[0] for r in results).count(201) == 1
    assert {r[1]["id"] for r in results} == {results[0][1]["id"]}
    _, listing, _ = c.call("GET", "/tickets", token=READ)
    assert len(listing["items"]) == 1


def test_idempotency_survives_a_restart(tmp_path: Path) -> None:
    db = tmp_path / "t.sqlite3"
    first = TicketStore(db).create("key-restart-1", PAYLOAD)
    again = TicketStore(db).create("key-restart-1", PAYLOAD)
    assert not first.replayed and again.replayed and again.ticket == first.ticket


def test_scopes_are_disjoint(service: tuple[Client, Path]) -> None:
    c = service[0]
    _, ticket, _ = c.create("key-000005")
    assert c.create("key-000006", token=READ)[0] == 403
    assert c.call("GET", f"/tickets/{ticket['id']}", token=WRITE)[0] == 403
    assert c.call("GET", "/tickets", token=WRITE)[0] == 403


@pytest.mark.parametrize("token", [None, "wrong-token-0123456789"])
def test_missing_or_wrong_token_is_401(service: tuple[Client, Path], token: str | None) -> None:
    c = service[0]
    status, _, headers = c.call("GET", "/tickets/1", token=token)
    assert status == 401 and headers["www-authenticate"] == "Bearer"
    assert c.create("key-000007", token=token or "")[0] == 401


def test_a_rejected_write_has_no_side_effect(service: tuple[Client, Path]) -> None:
    c = service[0]
    c.create("key-000008", token=READ)
    c.create("key-000008", token="bad-token-0123456789")
    _, listing, _ = c.call("GET", "/tickets", token=READ)
    assert listing["items"] == []


def test_idempotency_key_is_required_and_validated(service: tuple[Client, Path]) -> None:
    c = service[0]
    status, body, _ = c.call("POST", "/tickets", PAYLOAD, WRITE)
    assert status == 400 and body["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    for bad in ("short", "x" * 201, "has space in it"):
        status, body, _ = c.create(bad)
        assert status == 400 and body["error"]["code"] == "VALIDATION_FAILED", bad


@pytest.mark.parametrize(
    "payload",
    [
        {**PAYLOAD, "extra": "x"},
        {**PAYLOAD, "priority": "urgent"},
        {**PAYLOAD, "title": ""},
        {**PAYLOAD, "title": "two\nlines"},
        {**PAYLOAD, "title": "x" * 201},
        {**PAYLOAD, "body": "x" * 2001},
        {**PAYLOAD, "reference": "has space"},
        {**PAYLOAD, "reference": 5},
        {"title": "no reference"},
        ["not", "an", "object"],
    ],
)
def test_invalid_payloads_are_rejected(service: tuple[Client, Path], payload: object) -> None:
    c = service[0]
    status, body, _ = c.create("key-invalid-1", payload)
    assert status == 400 and body["error"]["code"] == "VALIDATION_FAILED"
    assert c.call("GET", "/tickets", token=READ)[1]["items"] == []


def test_transport_level_errors(service: tuple[Client, Path]) -> None:
    c = service[0]
    h = {"Idempotency-Key": "key-transport-1"}
    assert c.call("POST", "/tickets", raw=b"{not json", token=WRITE,
                  headers={**h, "Content-Type": "application/json"})[0] == 400
    assert c.call("POST", "/tickets", raw=b"{}", token=WRITE, headers={**h, "Content-Type": "text/plain"})[0] == 415
    status, body, _ = c.call("POST", "/tickets", raw=b"x" * (16 * 1024 + 1), token=WRITE,
                             headers={**h, "Content-Type": "application/json"})
    assert status == 413 and body["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_routes_and_methods(service: tuple[Client, Path]) -> None:
    c = service[0]
    assert c.call("GET", "/tickets/999", token=READ)[0] == 404
    assert c.call("GET", "/tickets/abc", token=READ)[0] == 404
    assert c.call("GET", "/nope")[0] == 404
    assert c.call("GET", "/tickets?bogus=1", token=READ)[0] == 400
    for method in ("PUT", "PATCH", "DELETE"):
        status, _, headers = c.call(method, "/tickets/1", token=WRITE)
        assert status == 405 and headers["allow"] == "GET, POST"


def test_never_redirects_or_leaks_the_token_in_responses(service: tuple[Client, Path]) -> None:
    c = service[0]
    for path in ("/tickets", "/tickets/1", "/health", "/redirect", "//evil.example/x"):
        status, body, headers = c.call("GET", path, token=READ)
        assert status < 300 or status >= 400
        assert "location" not in headers
        assert READ not in json.dumps(body)


def test_equal_tokens_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="must differ"):
        make_server(TicketStore(tmp_path / "t.sqlite3"), READ, READ)

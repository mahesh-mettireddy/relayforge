"""Pi gateway client: typed failures and strict response parsing (SEC-91, INV-20, TASK-25).

A local HTTP server returns crafted bodies so every parse branch runs. It stands in for a malfunctioning or
hostile gateway, not for a model: the client must turn anything unexpected into a typed failure with unknown
usage and must never produce a proposal. The real gateway process is exercised in tests/integration/context.
"""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import pytest

from relayforge.application.ports.types import ModelRequest
from relayforge.domain.ids import RunId, TenantContext, TenantId
from relayforge.domain.proposal import Finish, ProposeAction
from relayforge.domain.values import UsageState
from relayforge.infrastructure.context.gateway import PiGatewayClient

CTX = TenantContext(TenantId(uuid4()), None, "req")
SECRET = bytes(range(48))


class _Server:
    def __init__(self, status: int, body: bytes) -> None:
        outer = self
        self.seen: dict[str, str] = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                outer.seen["auth"] = self.headers.get("authorization", "")
                outer.seen["path"] = self.path
                self.rfile.read(int(self.headers.get("content-length", 0)))
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a: object) -> None:
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def call(status: int, body: bytes | dict, envelope: dict | None = None):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    srv = _Server(status, raw)
    try:
        client = PiGatewayClient(srv.url, SECRET, timeout_seconds=3)
        res = asyncio.run(client.propose(CTX, ModelRequest(RunId(uuid4()), envelope or {"x": 1}, 10)))
        return res, srv.seen
    finally:
        srv.close()


def failed(code: str, retryable: bool, usage: dict | None = None) -> dict:
    unknown = {"state": "UNKNOWN", "value": None}
    return {
        "request_id": "r", "status": "FAILED", "proposal": None,
        "failure": {"code": code, "retryable": retryable, "safe_message": "m"},
        "usage": usage or {"input_tokens": unknown, "output_tokens": unknown, "cost": unknown},
    }  # fmt: skip


def test_gateway_failure_is_passed_through_with_unknown_usage_and_a_bearer_token():
    res, seen = call(200, failed("MODEL_UNAVAILABLE", False))
    assert res.proposal is None and res.failure and (res.failure.code, res.failure.retryable) == ("MODEL_UNAVAILABLE", False)
    assert res.usage.input_state is res.usage.output_state is res.usage.cost_state is UsageState.UNKNOWN
    assert res.usage.input_tokens is None and res.usage.cost is None  # unknown is never zero
    assert seen["path"] == "/internal/v1/proposals" and seen["auth"].startswith("Bearer ")
    assert seen["auth"].count(".") == 2


def test_only_a_reported_number_becomes_actual_usage():
    usage = {"input_tokens": {"state": "ACTUAL", "value": 77}, "output_tokens": {"state": "UNKNOWN", "value": None},
             "cost": {"state": "UNKNOWN", "value": None}}  # fmt: skip
    res, _ = call(200, failed("PROVIDER_ERROR", True, usage))
    assert (res.usage.input_tokens, res.usage.input_state) == (77, UsageState.ACTUAL)
    assert (res.usage.output_tokens, res.usage.output_state) == (None, UsageState.UNKNOWN)


@pytest.mark.parametrize("bad", [True, -1, "5", 1.5, None])
def test_malformed_actual_usage_values_are_treated_as_unknown(bad):
    usage = {"input_tokens": {"state": "ACTUAL", "value": bad}}
    res, _ = call(200, failed("PROVIDER_ERROR", True, usage))
    assert res.usage.input_state is UsageState.UNKNOWN and res.usage.input_tokens is None


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [(401, "SERVICE_AUTH_FAILED", False), (403, "SERVICE_AUTH_FAILED", False), (413, "GATEWAY_REQUEST_TOO_LARGE", False),
     (422, "GATEWAY_VALIDATION_FAILED", False), (429, "MODEL_RATE_LIMITED", True), (500, "GATEWAY_PROTOCOL_ERROR", True),
     (404, "GATEWAY_PROTOCOL_ERROR", False)],
)  # fmt: skip
def test_http_status_maps_to_a_typed_failure(status, code, retryable):
    res, _ = call(status, {"code": "whatever"})
    assert res.failure and (res.failure.code, res.failure.retryable) == (code, retryable)


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"status": "OK", "proposal": {"kind": "finish"}, "failure": None}).encode(),
        json.dumps({**failed("MODEL_UNAVAILABLE", False), "proposal": {"kind": "finish"}}).encode(),
        json.dumps(failed("INVENTED_CODE", False)).encode(),
        json.dumps(failed("MODEL_UNAVAILABLE", "yes")).encode(),
        json.dumps({"status": "FAILED", "proposal": None, "failure": "x"}).encode(),
    ],
)
def test_anything_unexpected_is_a_protocol_error_never_a_proposal(body):
    res, _ = call(200, body)
    assert res.proposal is None and res.failure and res.failure.code == "GATEWAY_PROTOCOL_ERROR"
    assert res.usage.input_state is UsageState.UNKNOWN


def test_unreachable_gateway_is_retryable():
    client = PiGatewayClient("http://127.0.0.1:9", SECRET, timeout_seconds=1)
    res = asyncio.run(client.propose(CTX, ModelRequest(RunId(uuid4()), {}, 1)))
    assert res.failure and (res.failure.code, res.failure.retryable) == ("GATEWAY_UNREACHABLE", True)


def test_url_must_be_http_or_https():
    with pytest.raises(ValueError):
        PiGatewayClient("file:///etc/passwd", SECRET)


# ---------------------------------------------------------------- the proposal path (TASK-26)
RUN, STEP, CAP = str(uuid4()), str(uuid4()), str(uuid4())
ENVELOPE = {
    "correlation": {"run_id": RUN, "step_id": STEP, "plan_revision": 1},
    "context": {"allowed_capabilities": [{"capability_id": CAP, "capability_version": 1}, {"capability_id": "not-a-uuid", "capability_version": 1}]},
}


def ok(proposal: dict, usage: dict | None = None) -> dict:
    unknown = {"state": "UNKNOWN", "value": None}
    return {
        "request_id": "r", "status": "OK", "failure": None, "provider": {"model_id_reported": "m"},
        "proposal": {"schema_version": 1, "proposal_id": str(uuid4()), "run_id": RUN, "plan_revision": 1, "step_id": STEP, **proposal},
        "usage": usage or {"input_tokens": unknown, "output_tokens": unknown, "cost": unknown},
    }  # fmt: skip


FINISH = {"kind": "finish", "summary": "done", "claimed_outcomes": [{"assertion_id": "A1"}], "evidence_refs": []}


def test_a_valid_proposal_becomes_a_domain_proposal_with_provider_usage():
    usage = {"input_tokens": {"state": "ACTUAL", "value": 812}, "output_tokens": {"state": "ACTUAL", "value": 40},
             "cost": {"state": "UNKNOWN", "amount": None, "currency": None}}  # fmt: skip
    res, _ = call(200, ok(FINISH, usage), ENVELOPE)
    assert res.failure is None and isinstance(res.proposal, Finish) and res.proposal.claimed_outcomes == ("A1",)
    assert (res.usage.input_tokens, res.usage.input_state, res.usage.output_tokens) == (812, UsageState.ACTUAL, 40)
    assert res.usage.cost_state is UsageState.UNKNOWN


def test_an_action_for_an_allowed_capability_parses():
    body = {"kind": "propose_action", "capability_id": CAP, "capability_version": 1, "arguments": {"id": "T-1"},
            "expected_resource_revision": None, "desired_outcome": "read", "justification": "match",
            "evidence_refs": []}  # fmt: skip
    res, _ = call(200, ok(body), ENVELOPE)
    assert isinstance(res.proposal, ProposeAction) and str(res.proposal.capability_id) == CAP


@pytest.mark.parametrize(
    "proposal",
    [
        {**FINISH, "run_id": str(uuid4())},  # bound to another run
        {**FINISH, "plan_revision": 2},
        {**FINISH, "note": "extra"},
        {"kind": "propose_action", "capability_id": str(uuid4()), "capability_version": 1, "arguments": {},
         "expected_resource_revision": None, "desired_outcome": "d", "justification": "j", "evidence_refs": []},
    ],
)  # fmt: skip
def test_an_invalid_proposal_is_a_protocol_error_that_keeps_the_reported_usage(proposal):
    usage = {"input_tokens": {"state": "ACTUAL", "value": 5}, "output_tokens": {"state": "ACTUAL", "value": 6},
             "cost": {"state": "UNKNOWN", "amount": None, "currency": None}}  # fmt: skip
    res, _ = call(200, ok(proposal, usage), ENVELOPE)
    assert res.proposal is None and res.failure and res.failure.code == "GATEWAY_PROTOCOL_ERROR"
    assert (res.usage.input_tokens, res.usage.output_tokens) == (5, 6)  # the provider was billed either way


def test_an_ok_status_with_a_failure_is_a_protocol_error():
    res, _ = call(200, {**ok(FINISH), "failure": {"code": "MODEL_UNAVAILABLE", "retryable": False, "safe_message": "m"}}, ENVELOPE)
    assert res.proposal is None and res.failure and res.failure.code == "GATEWAY_PROTOCOL_ERROR"

"""T11 (part): explicit configuration failure, request IDs, body limits and the error envelope (API_CONTRACTS 2)."""

import asyncio
import json
import logging
import sys
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relayforge.api.problem import RequestContextMiddleware, install_error_handlers
from relayforge.entrypoints import api
from relayforge.entrypoints.api import ApiConfigError, ApiSettings, main


def test_missing_dsn_fails_explicitly_and_names_the_variable() -> None:
    with pytest.raises(ApiConfigError, match="RELAYFORGE_API_DSN"):
        ApiSettings.from_env({})


@pytest.mark.parametrize(
    ("name", "value"),
    [("RF_API_POOL_MAX", "abc"), ("RF_API_POOL_MIN", "0"), ("RF_SSE_POLL_SECONDS", "0"), ("RF_SSE_BUFFER_EVENTS", "-3")],
)
def test_malformed_numbers_fail_explicitly(name: str, value: str) -> None:
    with pytest.raises(ApiConfigError, match=name):
        ApiSettings.from_env({"RELAYFORGE_API_DSN": "postgresql://x/y", name: value})


def test_pool_bounds_are_checked() -> None:
    with pytest.raises(ApiConfigError, match="RF_API_POOL_MAX"):
        ApiSettings.from_env({"RELAYFORGE_API_DSN": "postgresql://x/y", "RF_API_POOL_MIN": "5", "RF_API_POOL_MAX": "2"})


def test_defaults_are_bounded() -> None:
    s = ApiSettings.from_env({"RELAYFORGE_API_DSN": "postgresql://x/y"})
    assert (s.pool_min, s.pool_max, s.port) == (1, 10, 8000)
    assert s.stream.max_per_principal == 5 and s.stream.buffer_events == 256 and s.stream.heartbeat_seconds == 15.0


def test_main_exits_2_without_configuration_and_prints_no_value(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    for name in list(__import__("os").environ):
        if name.startswith(("RF_", "RELAYFORGE_")):
            monkeypatch.delenv(name)
    assert main() == 2
    err = capsys.readouterr().err
    assert "RELAYFORGE_API_DSN" in err


def make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware, max_body_bytes=100)
    install_error_handlers(app)

    @app.post("/echo")
    async def echo(body: dict[str, Any]) -> dict[str, Any]:
        return body

    @app.post("/v1/runs", status_code=202)
    async def admit() -> dict[str, Any]:
        return {}

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret-token-1234 in a message")

    return app


def test_request_id_is_kept_when_valid_and_generated_otherwise() -> None:
    client = TestClient(make_app())
    assert client.post("/echo", json={}, headers={"X-Request-ID": "abc-1.2_3"}).headers["x-request-id"] == "abc-1.2_3"
    generated = client.post("/echo", json={}, headers={"X-Request-ID": "has space"}).headers["x-request-id"]
    assert len(generated) == 32
    assert client.post("/echo", json={}, headers={"X-Request-ID": "x" * 65}).headers["x-request-id"] != "x" * 65


def test_admission_diagnostic_records_timing_and_status_without_request_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = TestClient(make_app())
    headers = {"X-Request-ID": "fixture-sensitive", "Authorization": "Bearer fixture-sensitive"}
    with caplog.at_level(logging.INFO, logger="relayforge.api"):
        assert client.post("/v1/runs?fixture-sensitive", headers=headers).status_code == 202
        assert client.post("/v1/runs", content=b"x" * 101, headers=headers).status_code == 413
        assert client.post("/echo", json={}).status_code == 200

    events = [json.loads(record.getMessage()) for record in caplog.records if record.name == "relayforge.api"]
    assert [event["status_code"] for event in events] == [202, 413]
    for event in events:
        assert set(event) == {"event", "status_code", "duration_ms"}
        assert event["event"] == "run_admission"
        assert event["duration_ms"] >= 0


def test_oversized_bodies_get_413_with_the_envelope_even_without_content_length() -> None:
    client = TestClient(make_app())
    declared = client.post("/echo", content=b'{"a": "' + b"x" * 200 + b'"}', headers={"Content-Type": "application/json"})
    assert declared.status_code == 413 and declared.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert declared.headers["cache-control"] == "no-store" and declared.json()["request_id"] == declared.headers["x-request-id"]

    def chunks() -> Any:
        yield b'{"a": "'
        yield b"x" * 200
        yield b'"}'

    streamed = client.post("/echo", content=chunks(), headers={"Content-Type": "application/json"})
    assert streamed.status_code == 413
    assert client.post("/echo", json={"a": 1}).json() == {"a": 1}


def test_unexpected_errors_return_a_generic_envelope_that_leaks_nothing() -> None:
    client = TestClient(make_app(), raise_server_exceptions=False)
    r = client.get("/boom")
    assert r.status_code == 500
    body = r.json()
    assert body["code"] == "INTERNAL_ERROR" and "secret-token" not in r.text and set(body) == {
        "code", "message", "request_id", "retryable"}
    assert r.headers["x-request-id"] == body["request_id"]


def test_server_exception_log_keeps_severity_without_request_data() -> None:
    try:
        raise ValueError("fixture payload value")
    except ValueError:
        record = logging.LogRecord(
            "uvicorn.error", logging.ERROR, __file__, 1, "fixture request text", (), sys.exc_info(),
            sinfo="fixture stack information",
        )

    assert api._SafeServerExceptions().filter(record)  # noqa: SLF001
    assert logging.Formatter("%(levelname)s %(message)s").format(record) == "ERROR server exception: ValueError"


def test_server_log_redacts_preformatted_lifespan_tracebacks() -> None:
    sanitizer = api._SafeServerExceptions()  # noqa: SLF001
    message = '  + Exception Group Traceback (most recent call last):\n  | fixture configuration value'
    failed = logging.LogRecord("uvicorn.error", logging.ERROR, __file__, 1, message, (), None)
    started = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, "Application startup complete.", (), None)
    assert sanitizer.filter(failed)
    assert sanitizer.filter(started)
    assert failed.getMessage() == "server exception: application lifespan failed"
    assert started.getMessage() == "Application startup complete."


def test_middleware_replays_the_body_exactly_once() -> None:
    seen: list[bytes] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        message = await receive()
        seen.append(message["body"])
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    wrapped = RequestContextMiddleware(app, max_body_bytes=50)
    sent: list[dict[str, Any]] = []

    async def go() -> None:
        parts = [{"type": "http.request", "body": b"ab", "more_body": True}, {"type": "http.request", "body": b"cd"}]

        async def receive() -> dict[str, Any]:
            return parts.pop(0)

        async def send(m: dict[str, Any]) -> None:
            sent.append(m)

        await wrapped({"type": "http", "method": "POST", "headers": [], "state": {}}, receive, send)  # type: ignore[arg-type]

    asyncio.run(go())
    assert seen == [b"abcd"] and sent[0]["status"] == 204
    assert (b"x-request-id" in {k for k, _ in sent[0]["headers"]}) and json.dumps(sent[0]["status"]) == "204"

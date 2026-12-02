"""T20 (part): the run event stream over SSE (API-045, API-S-01..S-10).

Real server, real PostgreSQL, real HTTP streaming. The test plays the worker by inserting committed run events
as rf_admin, which is what the worker role does in production.
"""

import json
import time
import uuid
from contextlib import contextmanager

import httpx
import psycopg
from api_helpers import admin, create_run, idem, make_world, schema_check

from relayforge.api.auth.router import SESSION_COOKIE
from relayforge.infrastructure.identity.sessions import SessionService, Workspace

STREAM_TIMEOUT = httpx.Timeout(10.0, read=6.0)


def emit(env, w, run_id, type_="plan.revised", *, notify=False, data=None):  # type: ignore[no-untyped-def]
    """Commit the next event of a run the way the worker does: sequence from runs.last_event_sequence."""
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        seq = c.execute(
            "UPDATE runs SET last_event_sequence = last_event_sequence + 1 WHERE tenant_id = %s AND id = %s"
            " RETURNING last_event_sequence", (w.tenant, run_id)).fetchone()[0]
        c.execute("INSERT INTO run_events (tenant_id, run_id, sequence, event_id, type, control_revision, data)"
                  " VALUES (%s,%s,%s,%s,%s,1,%s)",
                  (w.tenant, run_id, seq, uuid.uuid4(), type_, psycopg.types.json.Jsonb(data or {"n": seq})))
        if notify:
            c.execute("SELECT pg_notify('rf_run_events', %s)", (f"{w.tenant}:{run_id}",))
        c.commit()
    return seq


class Frames:
    """Reads SSE frames from a streaming response."""

    def __init__(self, response: httpx.Response) -> None:
        self.lines = response.iter_lines()
        self.comments: list[str] = []
        self.retry: str | None = None

    def next(self, deadline: float = 8.0):  # type: ignore[no-untyped-def]
        end = time.monotonic() + deadline
        frame: dict[str, str] = {}
        while time.monotonic() < end:
            line = next(self.lines)
            if line == "":
                if frame:
                    return frame
                continue
            if line.startswith(":"):
                self.comments.append(line)
            elif line.startswith("retry:"):
                self.retry = line.split(":", 1)[1].strip()
            else:
                name, _, value = line.partition(": ")
                frame[name] = value
        raise AssertionError("no frame before the deadline")

    def data(self, **kw):  # type: ignore[no-untyped-def]
        frame = self.next(**kw)
        return frame, json.loads(frame["data"])


@contextmanager
def open_stream(http, w, run_id, headers=None, params=None):  # type: ignore[no-untyped-def]
    with http.stream("GET", f"/v1/runs/{run_id}/events", headers={**w.headers, **(headers or {})}, params=params,
                     timeout=STREAM_TIMEOUT) as response:
        assert response.status_code == 200, response.read()
        yield response, Frames(response)


def err(response, status, code):  # type: ignore[no-untyped-def]
    assert response.status_code == status, response.text
    body = response.json()
    schema_check("ErrorEnvelope", body)
    assert body["code"] == code
    return body


def test_stream_replays_committed_events_then_follows_new_ones(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    http.post(f"/v1/runs/{run_id}/commands", json={"type": "PAUSE", "payload": {}}, headers={**world.headers, **idem()})
    with open_stream(http, world, run_id) as (response, frames):
        h = response.headers
        assert h["content-type"].startswith("text/event-stream") and h["cache-control"] == "no-store"
        assert h["x-accel-buffering"] == "no" and h["x-request-id"]
        first, d1 = frames.data()
        second, d2 = frames.data()
        assert (first["id"], first["event"]) == ("1", "run.created") and (second["id"], second["event"]) == ("2", "command.accepted")
        for event in (d1, d2):
            schema_check("RunEvent", event)
            assert event["run_id"] == run_id
        assert frames.retry == "3000"
        # the goal and the inputs never travel in events
        assert "reconcile the synthetic ledger" not in json.dumps([d1, d2])
        # polled: committed with no NOTIFY
        emit(env, world, run_id)
        third, d3 = frames.data()
        assert third["id"] == "3" and d3["sequence"] == 3 and d3["data"] == {"n": 3}
        # hinted: the NOTIFY wakes the poller early
        started = time.monotonic()
        emit(env, world, run_id, notify=True)
        fourth, _ = frames.data()
        assert fourth["id"] == "4" and time.monotonic() - started < 2.0
        # heartbeat comment while idle
        while not frames.comments:
            try:
                frames.next(deadline=1.5)
            except AssertionError:
                break
        assert any(c.startswith(": keepalive") for c in frames.comments)


def test_reconnect_with_last_event_id_resumes_after_the_cursor(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    for _ in range(4):
        emit(env, world, run_id)  # events 2..5
    with open_stream(http, world, run_id, headers={"Last-Event-ID": "3"}) as (_, frames):
        assert [frames.next()["id"] for _ in range(2)] == ["4", "5"]
        emit(env, world, run_id)
        assert frames.next()["id"] == "6"
    with open_stream(http, world, run_id, params={"after": "5"}) as (_, frames):
        assert frames.next()["id"] == "6"
    # Last-Event-ID (the browser's reconnect) wins over `after`
    with open_stream(http, world, run_id, headers={"Last-Event-ID": "5"}, params={"after": "0"}) as (_, frames):
        assert frames.next()["id"] == "6"
    # a client that is at the head gets nothing replayed and then the next event
    with open_stream(http, world, run_id, headers={"Last-Event-ID": "6"}) as (_, frames):
        emit(env, world, run_id)
        assert frames.next()["id"] == "7"


def test_replay_pages_through_a_long_history(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("INSERT INTO run_events (tenant_id, run_id, sequence, event_id, type, control_revision, data)"
                  " SELECT %s, %s, g, gen_random_uuid(), 'plan.revised', 1, '{}' FROM generate_series(2, 450) g",
                  (world.tenant, run_id))
        c.execute("UPDATE runs SET last_event_sequence = 450 WHERE tenant_id = %s AND id = %s", (world.tenant, run_id))
        c.commit()
    with open_stream(http, world, run_id, headers={"Last-Event-ID": "0"}) as (_, frames):
        ids = [int(frames.next()["id"]) for _ in range(450)]
    assert ids == list(range(1, 451))


def test_cursor_errors_are_reported_before_streaming(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    ahead = http.get(f"/v1/runs/{run_id}/events", headers={**world.headers, "Last-Event-ID": "9"})
    assert err(ahead, 409, "STREAM_CURSOR_AHEAD")["retryable"] is True and int(ahead.headers["retry-after"]) >= 0
    err(http.get(f"/v1/runs/{run_id}/events", headers={**world.headers, "Last-Event-ID": "-1"}), 400, "CURSOR_INVALID")
    err(http.get(f"/v1/runs/{run_id}/events", headers={**world.headers, "Last-Event-ID": "abc"}), 400, "CURSOR_INVALID")
    err(http.get(f"/v1/runs/{run_id}/events", headers=world.headers, params={"after": "abc"}), 400, "CURSOR_INVALID")
    for _ in range(3):
        emit(env, world, run_id)  # 2..4
    admin(env, "UPDATE runs SET event_retention_floor = 3 WHERE tenant_id = %s AND id = %s", (world.tenant, run_id))
    expired = http.get(f"/v1/runs/{run_id}/events", headers={**world.headers, "Last-Event-ID": "1"})
    assert err(expired, 410, "STREAM_CURSOR_EXPIRED")["retryable"] is False
    with open_stream(http, world, run_id, headers={"Last-Event-ID": "3"}) as (_, frames):
        assert frames.next()["id"] == "4"


def test_retention_advancing_during_a_stream_asks_for_a_snapshot(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    with open_stream(http, world, run_id) as (_, frames):
        assert frames.next()["id"] == "1"
        for _ in range(3):
            emit(env, world, run_id)
        admin(env, "UPDATE runs SET event_retention_floor = 10 WHERE tenant_id = %s AND id = %s", (world.tenant, run_id))
        seen = []
        for _ in range(6):
            frame = frames.next()
            seen.append(frame["event"])
            if frame["event"] == "stream.snapshot_required":
                break
        assert seen[-1] == "stream.snapshot_required"


def test_open_streams_are_bounded_per_principal_and_released_on_close(http, world) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    first = http.build_request("GET", f"/v1/runs/{run_id}/events", headers=world.headers)
    held = []
    try:
        for _ in range(3):  # the suite's stream settings allow three per principal
            response = http.send(first, stream=True)
            assert response.status_code == 200
            held.append(response)
        blocked = http.get(f"/v1/runs/{run_id}/events", headers=world.headers)
        body = err(blocked, 429, "STREAM_LIMIT_EXCEEDED")
        assert body["retryable"] is True and int(blocked.headers["retry-after"]) > 0
    finally:
        held.pop().close()
    deadline = time.monotonic() + 8
    status = 429
    while status == 429 and time.monotonic() < deadline:
        with http.stream("GET", f"/v1/runs/{run_id}/events", headers=world.headers) as again:
            status = again.status_code
        time.sleep(0.1)
    for response in held:
        response.close()
    assert status == 200, "a closed stream must release its slot"


def test_streams_close_when_the_caller_loses_permission(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    with open_stream(http, world, run_id) as (_, frames):
        assert frames.next()["id"] == "1"
        admin(env, "UPDATE grants SET status = 'REVOKED', revoked_at = now() WHERE tenant_id = %s AND principal_id = %s"
              " AND permission = 'run:read'", (world.tenant, world.principal))
        for _ in range(20):
            frame = frames.next()
            if frame["event"] == "stream.closing":
                assert json.loads(frame["data"]) == {"reason": "PERMISSION_REVOKED"}
                return
    raise AssertionError("the stream stayed open after the permission was revoked")


def test_streams_close_when_the_session_is_revoked(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    sessions = SessionService(lambda: psycopg.connect(env.dsn["rf_api"]), idle_seconds=600, absolute_seconds=3600)
    issued = sessions.create(Workspace(world.tenant, world.principal, "slug", "Name"))
    cookie = {"Cookie": f"{SESSION_COOKIE}={issued.cookie_value}"}
    with http.stream("GET", f"/v1/runs/{run_id}/events", headers=cookie, timeout=STREAM_TIMEOUT) as response:
        assert response.status_code == 200
        frames = Frames(response)
        assert frames.next()["id"] == "1"
        sessions.revoke_all(world.tenant, world.principal)
        for _ in range(20):
            frame = frames.next()
            if frame["event"] == "stream.closing":
                assert json.loads(frame["data"]) == {"reason": "SESSION_REVOKED"}
                return
    raise AssertionError("the stream stayed open after the session was revoked")


def test_stream_requires_run_read_and_the_right_tenant(http, world, env, keys) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    no_read = make_world(env, keys, perms=("run:create",))
    err(http.get(f"/v1/runs/{run_id}/events", headers=no_read.headers), 403, "FORBIDDEN")
    other = make_world(env, keys)
    err(http.get(f"/v1/runs/{run_id}/events", headers=other.headers), 404, "NOT_FOUND")
    # a bearer value in the URL is never read
    err(http.get(f"/v1/runs/{run_id}/events", params={"access_token": world.token, "token": world.token}), 401, "AUTH_REQUIRED")

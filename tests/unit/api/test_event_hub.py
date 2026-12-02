"""T20 (part): the shared event poller, stream bounds and slow-client handling (API-S-04, API-S-06, API-S-09).

The reader is a fake injected through the reader port. Everything else is the production hub.
"""

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import pytest

from relayforge.api.problem import ApiError
from relayforge.api.stream import EventHub, StreamSession, StreamSettings, event_stream
from relayforge.infrastructure.db.run_stream import RunHead, RunPoll, StoredEvent

TENANT, RUN, PRINCIPAL = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def event(seq: int) -> StoredEvent:
    return StoredEvent(RUN, seq, uuid.uuid4(), "plan.revised", "2025-01-01T00:00:00+00:00", 1, None, None, None, None, {"n": seq}, None)


class FakeReader:
    def __init__(self) -> None:
        self.events: list[StoredEvent] = []
        self.floor = 0
        self.polls = 0
        self.watched: list[dict[tuple[uuid.UUID, uuid.UUID], int]] = []
        self.missing = False

    def head(self, tenant_id: uuid.UUID, run_id: uuid.UUID) -> RunHead | None:
        return None if self.missing else RunHead(len(self.events), self.floor)

    def page(self, tenant_id: uuid.UUID, run_id: uuid.UUID, cursor: int) -> list[StoredEvent]:
        return [e for e in self.events if e.sequence > cursor][:200]

    def poll(self, wanted: dict[tuple[uuid.UUID, uuid.UUID], int]) -> dict[tuple[uuid.UUID, uuid.UUID], RunPoll]:
        self.polls += 1
        self.watched.append(dict(wanted))
        out = {}
        for key, cursor in wanted.items():
            head = None if self.missing else RunHead(len(self.events), self.floor)
            out[key] = RunPoll(head, [e for e in self.events if e.sequence > cursor][:200] if head else [])
        return out


def settings(**kw: Any) -> StreamSettings:
    base: dict[str, Any] = {"poll_interval": 0.02, "heartbeat_seconds": 0.2, "recheck_seconds": 5.0, "buffer_events": 4}
    return StreamSettings(**{**base, **kw})


def run(coro: Callable[[], Any]) -> Any:
    return asyncio.run(coro())


def test_one_poll_serves_every_subscriber_of_a_run() -> None:
    async def scenario() -> None:
        reader = FakeReader()
        hub = EventHub(reader, settings(buffer_events=20))  # type: ignore[arg-type]
        hub.start()
        subs = [hub.subscribe(TENANT, RUN, 0) for _ in range(10)]
        reader.events = [event(1), event(2)]
        await asyncio.sleep(0.2)
        for sub in subs:
            assert [(await sub.queue.get()).sequence for _ in range(2)] == [1, 2]  # type: ignore[union-attr]
        # ten subscribers of one run are one watched entry per tick, not ten reads
        assert all(len(w) == 1 for w in reader.watched if w)
        await hub.stop()

    run(scenario)


def test_a_full_buffer_closes_the_stream_as_slow_client_and_keeps_others_running() -> None:
    async def scenario() -> None:
        reader = FakeReader()
        hub = EventHub(reader, settings(buffer_events=3))  # type: ignore[arg-type]
        hub.start()
        slow = hub.subscribe(TENANT, RUN, 0)
        reader.events = [event(i) for i in range(1, 4)]
        await asyncio.sleep(0.15)
        assert slow.queue.full() and slow.closed_reason is None
        fast = hub.subscribe(TENANT, RUN, 3)
        reader.events.append(event(4))  # the slow client has not drained, so it cannot take event 4
        await asyncio.sleep(0.2)
        assert slow.closed_reason == "SLOW_CLIENT"
        assert (await fast.queue.get()).sequence == 4  # type: ignore[union-attr]
        assert fast.closed_reason is None
        await hub.stop()

    run(scenario)


def test_retention_past_the_cursor_ends_the_stream_with_snapshot_required() -> None:
    async def scenario() -> None:
        reader = FakeReader()
        hub = EventHub(reader, settings())  # type: ignore[arg-type]
        hub.start()
        sub = hub.subscribe(TENANT, RUN, 2)
        reader.events = [event(i) for i in range(1, 6)]
        reader.floor = 4
        await asyncio.sleep(0.15)
        assert sub.closed_reason == "SNAPSHOT_REQUIRED"
        await hub.stop()

    run(scenario)


def test_a_vanished_run_closes_its_streams() -> None:
    async def scenario() -> None:
        reader = FakeReader()
        hub = EventHub(reader, settings())  # type: ignore[arg-type]
        hub.start()
        sub = hub.subscribe(TENANT, RUN, 0)
        reader.missing = True
        await asyncio.sleep(0.15)
        assert sub.closed_reason == "RUN_UNAVAILABLE"
        await hub.stop()

    run(scenario)


def test_limits_are_per_principal_and_per_tenant_and_release_frees_them() -> None:
    hub = EventHub(FakeReader(), settings(max_per_principal=2, max_per_tenant=3))  # type: ignore[arg-type]
    hub.reserve(TENANT, PRINCIPAL)
    hub.reserve(TENANT, PRINCIPAL)
    with pytest.raises(ApiError) as exc:
        hub.reserve(TENANT, PRINCIPAL)
    assert exc.value.code == "STREAM_LIMIT_EXCEEDED"
    other = uuid.uuid4()
    hub.reserve(TENANT, other)
    with pytest.raises(ApiError):  # the tenant is at three
        hub.reserve(TENANT, uuid.uuid4())
    hub.release(TENANT, PRINCIPAL)
    hub.reserve(TENANT, PRINCIPAL)
    # another tenant is not affected
    hub.reserve(uuid.uuid4(), uuid.uuid4())


def test_stream_body_replays_then_follows_and_releases_its_slot() -> None:
    async def scenario() -> None:
        reader = FakeReader()
        reader.events = [event(1), event(2)]
        hub = EventHub(reader, settings(buffer_events=16))  # type: ignore[arg-type]
        hub.start()
        hub.reserve(TENANT, PRINCIPAL)
        session = StreamSession(hub, reader, TENANT, PRINCIPAL, RUN, 0, lambda: None)  # type: ignore[arg-type]
        body = event_stream(session)
        chunks = [await anext(body)]  # retry hint
        chunks += [await anext(body), await anext(body)]
        reader.events.append(event(3))
        chunks.append(await asyncio.wait_for(anext(body), 2))
        text = b"".join(chunks).decode()
        assert text.startswith("retry: 3000") and "id: 1\n" in text and "id: 3\nevent: plan.revised" in text
        await body.aclose()
        assert hub.open_streams == 0
        hub.reserve(TENANT, PRINCIPAL)  # the slot came back
        await hub.stop()

    run(scenario)


def test_stream_ends_with_closing_event_and_names_the_reason() -> None:
    async def scenario() -> None:
        reader = FakeReader()
        hub = EventHub(reader, settings())  # type: ignore[arg-type]
        hub.start()
        hub.reserve(TENANT, PRINCIPAL)
        session = StreamSession(hub, reader, TENANT, PRINCIPAL, RUN, 0, lambda: None)  # type: ignore[arg-type]
        body = event_stream(session)
        await anext(body)
        asyncio.get_running_loop().call_later(0.1, lambda: [s.close("SHUTDOWN") for s in list(hub._subs)])
        last = b""
        async for chunk in body:
            last = chunk
        assert last == b'event: stream.closing\ndata: {"reason":"SHUTDOWN"}\n\n'
        await hub.stop()

    run(scenario)


def test_a_failed_recheck_closes_with_the_reason() -> None:
    from relayforge.infrastructure.identity.errors import AuthExpired

    async def scenario(raised: Exception, expected: bytes) -> None:
        reader = FakeReader()
        hub = EventHub(reader, settings(heartbeat_seconds=0.05, recheck_seconds=0.05))  # type: ignore[arg-type]
        hub.start()
        hub.reserve(TENANT, PRINCIPAL)

        def recheck() -> None:
            raise raised

        body = event_stream(StreamSession(hub, reader, TENANT, PRINCIPAL, RUN, 0, recheck))  # type: ignore[arg-type]
        chunks = [chunk async for chunk in body]
        assert chunks[-1] == expected
        await hub.stop()

    asyncio.run(scenario(AuthExpired(), b'event: stream.closing\ndata: {"reason":"AUTH_EXPIRED"}\n\n'))
    asyncio.run(scenario(PermissionError("x"), b'event: stream.closing\ndata: {"reason":"PERMISSION_REVOKED"}\n\n'))

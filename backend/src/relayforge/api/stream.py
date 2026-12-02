"""Run event stream over SSE (API-045, API_CONTRACTS section 6).

Design, confirmed by SPK-06:
* One shared poller task per process reads `run_events` for every open stream, one pooled connection per tick.
  The number of database connections does not grow with the number of clients.
* LISTEN/NOTIFY runs on a dedicated non-pooled connection and only shortens the wait for the next tick.
* A new stream first replays committed events with `sequence > cursor` from its own pages, so a slow client
  holds back only itself. It then joins the shared poller from the last sequence it sent.
* Every stream has a bounded send buffer. A full buffer ends the stream with `stream.closing` SLOW_CLIENT.
* The stream rechecks session, membership and `run:read` at an interval and closes when any of them fails.
"""

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from relayforge.api.problem import ApiError
from relayforge.infrastructure.db.run_stream import NotifyListener, StoredEvent, StreamReader
from relayforge.infrastructure.identity.errors import AuthError, AuthExpired

log = logging.getLogger("relayforge.stream")

RETRY_MS = 3000


@dataclass(frozen=True)
class StreamSettings:
    poll_interval: float = 1.0
    heartbeat_seconds: float = 15.0
    recheck_seconds: float = 30.0
    buffer_events: int = 256
    max_per_principal: int = 5
    max_per_tenant: int = 50


@dataclass(eq=False)
class Subscriber:
    tenant_id: UUID
    run_id: UUID
    cursor: int
    queue: "asyncio.Queue[StoredEvent | None]"
    closed_reason: str | None = None

    def close(self, reason: str) -> None:
        if self.closed_reason is None:
            self.closed_reason = reason
        try:
            self.queue.put_nowait(
                None
            )  # wakes the sender. A full queue is drained first and then sees the reason.
        except asyncio.QueueFull:
            pass


def sse(event: str, data: dict[str, Any], event_id: int | None = None) -> bytes:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


class EventHub:
    def __init__(
        self, reader: StreamReader, settings: StreamSettings, listener: NotifyListener | None = None
    ) -> None:
        self._reader = reader
        self.settings = settings
        self._subs: set[Subscriber] = set()
        self._wake = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self._per_principal: dict[UUID, int] = defaultdict(int)
        self._per_tenant: dict[UUID, int] = defaultdict(int)
        self._listener = listener
        self._stopping = False

    @property
    def wake(self) -> Callable[[], None]:
        return self._wake.set

    def start(self) -> None:
        self._tasks.append(asyncio.create_task(self._poll_loop(), name="rf-stream-poller"))
        if self._listener is not None:
            self._tasks.append(asyncio.create_task(self._listener.run(), name="rf-stream-listener"))

    async def stop(self) -> None:
        self._stopping = True
        for sub in list(self._subs):
            sub.close("SHUTDOWN")
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    @property
    def open_streams(self) -> int:
        return len(self._subs)

    # ---- admission of streams (API-S-09) -----------------------------------------------------------------
    def reserve(self, tenant_id: UUID, principal_id: UUID) -> None:
        if self._stopping:
            raise ApiError("SERVICE_UNAVAILABLE", "The service is shutting down.")
        if (
            self._per_principal[principal_id] >= self.settings.max_per_principal
            or self._per_tenant[tenant_id] >= self.settings.max_per_tenant
        ):
            raise ApiError("STREAM_LIMIT_EXCEEDED", "Too many open event streams.")
        self._per_principal[principal_id] += 1
        self._per_tenant[tenant_id] += 1

    def release(self, tenant_id: UUID, principal_id: UUID) -> None:
        self._per_principal[principal_id] -= 1
        self._per_tenant[tenant_id] -= 1
        if self._per_principal[principal_id] <= 0:
            del self._per_principal[principal_id]
        if self._per_tenant[tenant_id] <= 0:
            del self._per_tenant[tenant_id]

    def subscribe(self, tenant_id: UUID, run_id: UUID, cursor: int) -> Subscriber:
        sub = Subscriber(tenant_id, run_id, cursor, asyncio.Queue(maxsize=self.settings.buffer_events))
        self._subs.add(sub)
        self._wake.set()  # events committed since the last replay page are picked up at once
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        self._subs.discard(sub)

    # ---- shared poller ------------------------------------------------------------------------------------
    async def _poll_loop(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.settings.poll_interval)
            except TimeoutError:
                pass
            self._wake.clear()
            subs = [s for s in self._subs if s.closed_reason is None]
            if not subs:
                continue
            wanted: dict[tuple[UUID, UUID], int] = {}
            for sub in subs:
                key = (sub.tenant_id, sub.run_id)
                wanted[key] = min(wanted.get(key, sub.cursor), sub.cursor)
            try:
                result = await asyncio.to_thread(self._reader.poll, wanted)
            except Exception as exc:  # the next tick retries. Clients keep their connection and heartbeat.
                log.warning("stream poll failed: %s", type(exc).__name__)
                continue
            more = False
            for sub in subs:
                polled = result.get((sub.tenant_id, sub.run_id))
                if polled is None or sub.closed_reason is not None:
                    continue
                if polled.head is None:
                    sub.close("RUN_UNAVAILABLE")
                    continue
                if polled.head.retention_floor > sub.cursor:
                    sub.close("SNAPSHOT_REQUIRED")
                    continue
                for event in polled.events:
                    if event.sequence <= sub.cursor:
                        continue
                    if sub.queue.full():
                        sub.close("SLOW_CLIENT")
                        break
                    sub.queue.put_nowait(event)
                    sub.cursor = event.sequence
                more = more or (sub.closed_reason is None and polled.head.last_event_sequence > sub.cursor)
            if more:
                self._wake.set()


@dataclass
class StreamSession:
    """What the sender needs to run one stream."""

    hub: EventHub
    reader: StreamReader
    tenant_id: UUID
    principal_id: UUID
    run_id: UUID
    cursor: int
    recheck: Callable[[], None]  # raises AuthError or PermissionError when the caller may no longer read


def _closing_reason(exc: Exception) -> str:
    if isinstance(exc, AuthExpired):
        return "AUTH_EXPIRED"
    if isinstance(exc, AuthError):
        return "SESSION_REVOKED"
    return "PERMISSION_REVOKED"


async def event_stream(session: StreamSession) -> AsyncIterator[bytes]:
    """The body of the SSE response. Releases the stream slot and the subscription however it ends."""
    hub, settings = session.hub, session.hub.settings
    sub: Subscriber | None = None
    try:
        yield f"retry: {RETRY_MS}\n\n".encode()
        cursor = session.cursor
        while True:  # replay committed events in pages, back-pressured by the client
            page = await asyncio.to_thread(session.reader.page, session.tenant_id, session.run_id, cursor)
            if not page:
                break
            for event in page:
                yield sse(event.type, event.message(), event.sequence)
                cursor = event.sequence
        sub = hub.subscribe(session.tenant_id, session.run_id, cursor)
        loop = asyncio.get_running_loop()
        next_recheck = loop.time() + settings.recheck_seconds
        next_beat = loop.time() + settings.heartbeat_seconds
        while True:
            wait = max(0.01, min(next_recheck, next_beat) - loop.time())
            try:
                item = await asyncio.wait_for(sub.queue.get(), timeout=wait)
            except TimeoutError:
                item = None
                if loop.time() >= next_beat and sub.closed_reason is None:
                    next_beat = loop.time() + settings.heartbeat_seconds
                    yield b": keepalive\n\n"
            if item is not None:
                yield sse(item.type, item.message(), item.sequence)
                next_beat = loop.time() + settings.heartbeat_seconds
            elif sub.closed_reason is not None and sub.queue.empty():
                if sub.closed_reason == "SNAPSHOT_REQUIRED":
                    yield sse("stream.snapshot_required", {"reason": "CURSOR_EXPIRED"})
                else:
                    yield sse("stream.closing", {"reason": sub.closed_reason})
                return
            if loop.time() >= next_recheck:
                next_recheck = loop.time() + settings.recheck_seconds
                try:
                    await asyncio.to_thread(session.recheck)
                except (AuthError, PermissionError) as exc:
                    yield sse("stream.closing", {"reason": _closing_reason(exc)})
                    return
    finally:
        if sub is not None:
            hub.unsubscribe(sub)
        hub.release(session.tenant_id, session.principal_id)

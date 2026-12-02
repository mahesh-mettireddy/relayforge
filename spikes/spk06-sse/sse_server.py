"""SPK-06 spike server: SSE tail of run_events through a psycopg connection pool.

Isolated spike code, not imported by production code. Behavior follows docs/API_CONTRACTS.md
API-S-01..S-10 for the parts the spike exercises. Authentication is out of scope: the tenant
comes from the X-Tenant-Id header (SPK-03 covers RLS, T22 covers real auth).

Design under test (API-S-04, DEPLOYMENT.md pool budget): one shared poller per process owns
one pooled connection per tick and fans out to all streams. Streams hold no connection while
open. LISTEN/NOTIFY runs on a separate non-pool connection and only shortens the poll wait.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger("spk06")
APP_NAME = "spk06-api"
LISTEN_APP_NAME = "spk06-listen"
CHANNEL = "run_events"


@dataclass(frozen=True)
class Settings:
    dsn: str
    poll_interval: float = 0.25
    keepalive_interval: float = 15.0
    retry_ms: int = 1000
    use_notify: bool = True
    pool_min: int = 1
    pool_max: int = 4
    batch: int = 500
    queue_max: int = 1000
    max_streams_per_tenant: int = 100


def sse_frame(event_id: int | None, event: str, data: dict) -> bytes:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, default=str, separators=(',', ':'))}\n\n".encode()


@dataclass(eq=False)
class Subscriber:
    tenant_id: uuid.UUID
    run_id: uuid.UUID
    cursor: int
    queue: asyncio.Queue
    done: bool = False
    delivered: int = 0


CLOSE = object()  # queue item marker: ("close", frame)


class Hub:
    def __init__(self, pool: AsyncConnectionPool, s: Settings):
        self.pool, self.s = pool, s
        self.subs: set[Subscriber] = set()
        self.wake = asyncio.Event()
        self.ticks = 0
        self._tasks: list[asyncio.Task] = []

    def subscribe(self, tenant_id, run_id, cursor) -> Subscriber:
        sub = Subscriber(tenant_id, run_id, cursor, asyncio.Queue(self.s.queue_max))
        self.subs.add(sub)
        self.wake.set()
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        self.subs.discard(sub)

    def count_for_tenant(self, tenant_id) -> int:
        return sum(1 for x in self.subs if x.tenant_id == tenant_id)

    async def start(self) -> None:
        self._tasks.append(asyncio.create_task(self._poll_loop()))
        if self.s.use_notify:
            self._tasks.append(asyncio.create_task(self._listen_loop()))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def _listen_loop(self) -> None:
        # Dedicated connection outside the pool: a LISTEN session must not be returned to the pool.
        try:
            async with await AsyncConnection.connect(
                self.s.dsn, autocommit=True, application_name=LISTEN_APP_NAME
            ) as conn:
                await conn.execute(f"LISTEN {CHANNEL}")
                async for _ in conn.notifies():
                    self.wake.set()
        except asyncio.CancelledError:
            raise
        except Exception:  # polling keeps correctness without the hint
            log.exception("listener stopped; polling continues")

    async def _poll_loop(self) -> None:
        while True:
            try:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), self.s.poll_interval)
                self.wake.clear()
                while await self._tick():
                    pass
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("poll tick failed")
                await asyncio.sleep(self.s.poll_interval)

    def _close(self, sub: Subscriber, event: str, data: dict) -> None:
        while not sub.queue.empty():
            sub.queue.get_nowait()
        sub.queue.put_nowait((CLOSE, sse_frame(None, event, data)))
        sub.done = True

    async def _tick(self) -> bool:
        """Poll once. Returns True when some run returned a full batch (more rows may wait)."""
        groups: dict[tuple, list[Subscriber]] = defaultdict(list)
        for sub in list(self.subs):
            if not sub.done:
                groups[(sub.tenant_id, sub.run_id)].append(sub)
        if not groups:
            return False
        self.ticks += 1
        more = False
        async with self.pool.connection() as conn:  # one pooled connection for all runs
            for (tenant_id, run_id), subs in groups.items():
                low = min(x.cursor for x in subs)
                cur = await conn.execute(
                    "SELECT sequence, event_id, type, data, occurred_at FROM run_events "
                    "WHERE tenant_id=%s AND run_id=%s AND sequence > %s ORDER BY sequence LIMIT %s",
                    (tenant_id, run_id, low, self.s.batch),
                )
                rows = await cur.fetchall()
                more = more or len(rows) == self.s.batch
                for sub in subs:
                    fresh = [r for r in rows if r[0] > sub.cursor]
                    if not fresh:
                        continue
                    if fresh[0][0] != sub.cursor + 1:  # sequences are contiguous (DATA-CAS-04)
                        self._close(sub, "stream.snapshot_required", {"reason": "CURSOR_EXPIRED"})
                        continue
                    for seq, event_id, typ, data, occurred_at in fresh:
                        frame = sse_frame(seq, typ, {
                            "event_id": event_id, "run_id": run_id, "sequence": seq, "type": typ,
                            "occurred_at": occurred_at, "data": data,
                        })
                        if sub.queue.full():
                            self._close(sub, "stream.closing", {"reason": "SLOW_CLIENT"})
                            break
                        sub.queue.put_nowait((None, frame))
                        sub.cursor = seq
                        sub.delivered += 1
        return more


def create_app(settings: Settings) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        pool = AsyncConnectionPool(
            settings.dsn, min_size=settings.pool_min, max_size=settings.pool_max,
            kwargs={"application_name": APP_NAME}, open=False,
        )
        await pool.open(wait=True, timeout=10)
        hub = Hub(pool, settings)
        await hub.start()
        app.state.pool, app.state.hub = pool, hub
        try:
            yield
        finally:
            await hub.stop()
            await pool.close()

    app = FastAPI(lifespan=lifespan)

    @app.get("/v1/runs/{run_id}/events")
    async def events(
        run_id: uuid.UUID,
        request: Request,
        x_tenant_id: Annotated[uuid.UUID, Header()],
        after: int | None = None,
        last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    ):
        hub: Hub = request.app.state.hub
        try:
            cursor = int(last_event_id) if last_event_id not in (None, "") else (after or 0)
        except ValueError:
            raise HTTPException(400, "INVALID_CURSOR") from None
        if cursor < 0:
            raise HTTPException(400, "INVALID_CURSOR")
        if hub.count_for_tenant(x_tenant_id) >= settings.max_streams_per_tenant:
            raise HTTPException(429, "STREAM_LIMIT_EXCEEDED")
        async with request.app.state.pool.connection() as conn:  # released before streaming
            row = await (await conn.execute(
                "SELECT last_seq, (SELECT min(sequence) FROM run_events WHERE tenant_id=%s AND run_id=%s) "
                "FROM runs WHERE tenant_id=%s AND id=%s", (x_tenant_id, run_id, x_tenant_id, run_id),
            )).fetchone()
        if row is None:
            raise HTTPException(404, "RUN_NOT_FOUND")
        last_seq, earliest = row
        if cursor > last_seq:
            raise HTTPException(409, "STREAM_CURSOR_AHEAD")
        if (earliest is None and cursor < last_seq) or (earliest is not None and cursor + 1 < earliest):
            raise HTTPException(410, "STREAM_CURSOR_EXPIRED")
        sub = hub.subscribe(x_tenant_id, run_id, cursor)

        async def body():
            try:
                yield f"retry: {settings.retry_ms}\n\n".encode()
                while True:
                    try:
                        marker, frame = await asyncio.wait_for(sub.queue.get(), settings.keepalive_interval)
                    except asyncio.TimeoutError:
                        yield b": keepalive\n\n"
                        continue
                    yield frame
                    if marker is CLOSE:
                        return
            finally:
                hub.unsubscribe(sub)

        return StreamingResponse(body(), media_type="text/event-stream", headers={
            "Cache-Control": "no-store", "X-Accel-Buffering": "no",
        })

    return app

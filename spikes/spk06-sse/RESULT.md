# SPK-06 result: SSE reconnect with `Last-Event-ID` through the connection pool

Status: passed locally on PostgreSQL 16.2. **Not yet verified in GitHub Actions** (workflow `spk-06-sse`, PostgreSQL 16.9 service). Do not mark TASK-11 VERIFIED until that run is green and linked.

## What ran locally

Environment: 8 CPU, 31 GB RAM, Python 3.11.15, PostgreSQL 16.2 binaries (pip `pgserver`, started as user `nobody` on 127.0.0.1:55432), pins from `requirements.txt`.

```
SPK06_ADMIN_DSN=postgresql://postgres@127.0.0.1:55432/postgres python -m pytest spikes/spk06-sse -q
11 passed (three consecutive runs, about 5.9 s each)
```

Measured in the last local run (the CI run writes the same fields to `spk06-measurements.json`):

| Measurement | Value |
|---|---|
| Open streams | 50 |
| Pool `max_size` | 4 |
| Pooled API connections observed with 50 streams open | 2 |
| Subscribers left after clients disconnect | 0 |
| Reconnect loop | 200 events, 4 concurrent writers, 12 reconnects, contiguous 1..200, no duplicates |
| First-event latency, poll 5 s, LISTEN on, writer NOTIFY on | 0.008 s |
| First-event latency, poll 0.1 s, listener off | 0.010 s |
| First-event latency, poll 0.1 s, listener on, writer sends no NOTIFY | 0.012 s |

## What the tests cover (expectations from API_CONTRACTS.md section 6)

- API-S-01, S-07: envelope (`id`, `event`, `data` fields), `retry:`, `: keepalive`, `Content-Type`, `Cache-Control: no-store`, `X-Accel-Buffering: no`.
- API-S-03, S-04: replay of `sequence > cursor` in order; `Last-Event-ID` header wins over `after`; invalid cursor gives 400.
- API-S-04: delivery works with NOTIFY as hint, with polling only, and when the NOTIFY is lost. A 5 s poll interval delivered in 8 ms, so NOTIFY does shorten the wait.
- API-S-05: reconnect loop under concurrent writers with no gap or duplicate. Sequences are allocated under the `runs` row lock, so commit order equals sequence order and the poller cannot skip a sequence.
- API-S-06: 409 `STREAM_CURSOR_AHEAD`, 410 `STREAM_CURSOR_EXPIRED`, a cursor equal to earliest-1 is valid, and `stream.snapshot_required` when retention advances during an open stream.
- API-S-09: per-tenant stream limit (429), `stream.closing` with `SLOW_CLIENT` on queue overflow, control messages carry no `id`, subscribers are released on disconnect.
- API-S-10: other tenant and unknown run give 404.

## Finding for DEPLOYMENT.md pool budget

One shared poller per API process uses one pooled connection per tick. Streams hold no database connection while open (connect-time validation borrows one and returns it). Fifty streams used at most 2 pooled connections (pool max 4), plus one dedicated non-pool connection for LISTEN. Budget per API process: pool size plus 1 listener connection. The listener must not come from the pool.

## Not verified (unknown)

- GitHub Actions run on the PostgreSQL 16.9 service container.
- Streaming through Caddy with buffering off (TRD and ADR-20 name this for SPK-06). No proxy was run.
- A real browser `EventSource` reconnect (Playwright). Tests use an httpx client that sends `Last-Event-ID` the way the browser does.
- Pinned FastAPI/uvicorn versions are used only by this spike. TRD asks SPK-06 to pin FastAPI and the ASGI server; the pins here are candidates.
- Auth recheck and revocation (API-S-08), RLS under the stream (SPK-03 covers RLS separately), per-principal limits, and behavior with PgBouncer transaction pooling (LISTEN would not work through it).
- Larger scale (more than 50 streams, high event rates).

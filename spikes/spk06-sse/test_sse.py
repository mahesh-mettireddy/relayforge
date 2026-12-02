"""SPK-06 evidence: SSE replay with Last-Event-ID through a psycopg connection pool.

Needs a real PostgreSQL (SPK06_ADMIN_DSN). A missing variable errors the module, never passes.
Expectations come from docs/API_CONTRACTS.md API-S-03..S-10, not from observed behaviour.
Measurements are written to SPK06_MEASUREMENTS (default spk06-measurements.json).
"""
import contextlib
import json
import os
import secrets
import socket
import threading
import time
import uuid

import httpx
import psycopg
import pytest
import uvicorn
from psycopg import sql

import sse_server
from sse_server import Settings, create_app

HERE = os.path.dirname(__file__)
ROLE = "rf_spk06_api"
MEASUREMENTS: dict = {}


@pytest.fixture(scope="module", autouse=True)
def _write_measurements():
    yield
    path = os.environ.get("SPK06_MEASUREMENTS", "spk06-measurements.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(MEASUREMENTS, f, indent=2, sort_keys=True)


@pytest.fixture(scope="module")
def db():
    admin = os.environ["SPK06_ADMIN_DSN"]  # KeyError on purpose when absent
    name, pw = "rf_spk06_" + uuid.uuid4().hex[:8], secrets.token_urlsafe(24)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}")
                  .format(sql.Identifier(ROLE), sql.Literal(pw)))
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    admin_db = psycopg.conninfo.make_conninfo(admin, dbname=name)
    with psycopg.connect(admin_db, autocommit=True) as c:
        with open(os.path.join(HERE, "schema.sql"), encoding="utf-8") as f:
            c.execute(f.read())
        c.execute(f"GRANT SELECT ON runs, run_events TO {ROLE}")
        c.execute("SELECT version()")
        MEASUREMENTS["postgres_version"] = c.execute("SELECT version()").fetchone()[0]
    app_dsn = psycopg.conninfo.make_conninfo(admin, dbname=name, user=ROLE, password=pw)
    yield {"admin": admin_db, "app": app_dsn, "name": name}
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(ROLE)))


def new_run(db) -> tuple[uuid.UUID, uuid.UUID]:
    tenant, run = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(db["admin"], autocommit=True) as c:
        c.execute("INSERT INTO runs (tenant_id, id) VALUES (%s, %s)", (tenant, run))
    return tenant, run


def append(db, tenant, run, typ="run.status_changed", notify=True) -> int:
    """Writer: sequence is allocated under the runs row lock, so commit order equals sequence order."""
    with psycopg.connect(db["admin"]) as c:
        seq = c.execute("UPDATE runs SET last_seq = last_seq + 1 WHERE tenant_id=%s AND id=%s RETURNING last_seq",
                        (tenant, run)).fetchone()[0]
        c.execute("INSERT INTO run_events (tenant_id, run_id, sequence, type, data) VALUES (%s,%s,%s,%s,%s)",
                  (tenant, run, seq, typ, json.dumps({"n": seq})))
        if notify:
            c.execute("SELECT pg_notify('run_events', %s)", (str(run),))
    return seq


class Server:
    def __init__(self, settings: Settings):
        self.app = create_app(settings)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        cfg = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning",
                             timeout_graceful_shutdown=2)
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.time() + 15
        while not self.server.started:
            assert time.time() < deadline and self.thread.is_alive(), "server did not start"
            time.sleep(0.05)
        self.url = f"http://127.0.0.1:{self.port}"
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=15)

    @property
    def hub(self):
        return self.app.state.hub


@contextlib.contextmanager
def serve(db, **kw):
    with Server(Settings(dsn=db["app"], **kw)) as srv:
        yield srv


def headers(tenant, last_id=None):
    h = {"X-Tenant-Id": str(tenant)}
    if last_id is not None:
        h["Last-Event-ID"] = str(last_id)
    return h


def read_messages(resp, want: int, timeout=10.0):
    """Parse SSE lines. Returns (events, comments, retry). Control events have no id."""
    events, comments, retry, cur = [], [], None, {}
    deadline = time.time() + timeout
    for line in resp.iter_lines():
        if line == "":
            if cur:
                events.append(cur)
                cur = {}
                if len(events) >= want:
                    break
        elif line.startswith(":"):
            comments.append(line)
        else:
            k, _, v = line.partition(": ")
            if k == "retry":
                retry = int(v)
            else:
                cur[k] = v
        assert time.time() < deadline, f"timeout, got {len(events)} of {want}"
    return events, comments, retry


def app_connections(db) -> int:
    with psycopg.connect(db["admin"], autocommit=True) as c:
        return c.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=%s AND application_name=%s",
                         (db["name"], sse_server.APP_NAME)).fetchone()[0]


def wait_until(fn, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


def test_envelope_headers_and_replay_after_cursor(db):
    t, r = new_run(db)
    for _ in range(5):
        append(db, t, r)
    with serve(db) as srv, httpx.Client(timeout=15) as c:
        with c.stream("GET", f"{srv.url}/v1/runs/{r}/events", headers=headers(t, 2)) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")  # API-S-07
            assert resp.headers["cache-control"] == "no-store"
            assert resp.headers["x-accel-buffering"] == "no"
            evs, _, retry = read_messages(resp, 3)
    assert retry == 1000
    assert [e["id"] for e in evs] == ["3", "4", "5"]  # strictly after the cursor, in order
    assert all(e["event"] == "run.status_changed" for e in evs)
    body = json.loads(evs[0]["data"])
    assert body["sequence"] == 3 and body["run_id"] == str(r) and body["data"] == {"n": 3}
    assert {"event_id", "type", "occurred_at"} <= body.keys()  # API-S-01


def test_after_parameter_and_header_precedence(db):
    t, r = new_run(db)
    for _ in range(4):
        append(db, t, r)
    with serve(db) as srv, httpx.Client(timeout=15) as c:
        with c.stream("GET", f"{srv.url}/v1/runs/{r}/events?after=1", headers=headers(t)) as resp:
            assert [e["id"] for e in read_messages(resp, 3)[0]] == ["2", "3", "4"]
        with c.stream("GET", f"{srv.url}/v1/runs/{r}/events?after=1", headers=headers(t, 3)) as resp:
            assert [e["id"] for e in read_messages(resp, 1)[0]] == ["4"]
        assert c.get(f"{srv.url}/v1/runs/{r}/events", headers=headers(t, "abc")).status_code == 400


def test_cursor_boundaries_and_tenant_isolation(db):
    t, r = new_run(db)
    for _ in range(5):
        append(db, t, r)
    with psycopg.connect(db["admin"], autocommit=True) as c:  # retention removes 1..3
        c.execute("DELETE FROM run_events WHERE tenant_id=%s AND run_id=%s AND sequence <= 3", (t, r))
    with serve(db) as srv, httpx.Client(timeout=15) as c:
        url = f"{srv.url}/v1/runs/{r}/events"
        assert c.get(url, headers=headers(t, 99)).status_code == 409  # STREAM_CURSOR_AHEAD
        assert c.get(url, headers=headers(t, 1)).status_code == 410  # STREAM_CURSOR_EXPIRED
        with c.stream("GET", url, headers=headers(t, 3)) as resp:  # earliest retained is 4: cursor 3 is valid
            assert resp.status_code == 200
            assert [e["id"] for e in read_messages(resp, 2)[0]] == ["4", "5"]
        assert c.get(url, headers=headers(uuid.uuid4(), 0)).status_code == 404  # other tenant (API-S-10)
        assert c.get(f"{srv.url}/v1/runs/{uuid.uuid4()}/events", headers=headers(t, 0)).status_code == 404


@pytest.mark.parametrize("mode", [
    {"use_notify": True, "poll_interval": 5.0, "notify": True},    # hint drives delivery
    {"use_notify": False, "poll_interval": 0.1, "notify": False},  # polling only
    {"use_notify": True, "poll_interval": 0.1, "notify": False},   # hint lost: polling still correct
], ids=["notify-hint", "poll-only", "lost-notify"])
def test_live_tail_delivery_modes(db, mode):
    t, r = new_run(db)
    with serve(db, use_notify=mode["use_notify"], poll_interval=mode["poll_interval"]) as srv, \
            httpx.Client(timeout=15) as c:
        with c.stream("GET", f"{srv.url}/v1/runs/{r}/events", headers=headers(t, 0)) as resp:
            time.sleep(0.5)  # let LISTEN register
            t0 = time.time()
            append(db, t, r, notify=mode["notify"])
            evs, _, _ = read_messages(resp, 1)
            latency = time.time() - t0
    assert evs[0]["id"] == "1"
    key = (f"first_event_latency_s_poll{mode['poll_interval']}_listener_{'on' if mode['use_notify'] else 'off'}"
           f"_write_notify_{'on' if mode['notify'] else 'off'}")
    MEASUREMENTS[key] = round(latency, 3)
    if mode["notify"] and mode["use_notify"]:
        assert latency < 3.0  # well below the 5 s poll interval, so NOTIFY did shorten the wait


def test_keepalive_comment(db):
    t, r = new_run(db)
    with serve(db, keepalive_interval=0.2) as srv, httpx.Client(timeout=15) as c:
        with c.stream("GET", f"{srv.url}/v1/runs/{r}/events", headers=headers(t, 0)) as resp:
            n = 0
            for line in resp.iter_lines():
                n += line == ": keepalive"
                if n >= 2:
                    break
    assert n == 2


def test_reconnect_loop_has_no_gaps_or_duplicates_under_concurrent_writers(db):
    t, r = new_run(db)
    total, writers = 200, 4

    def write():
        for _ in range(total // writers):
            append(db, t, r)
            time.sleep(0.003)

    threads = [threading.Thread(target=write) for _ in range(writers)]
    seen: list[int] = []
    reconnects = 0
    with serve(db, poll_interval=0.05) as srv, httpx.Client(timeout=15) as c:
        for th in threads:
            th.start()
        deadline = time.time() + 60
        while len(seen) < total:
            assert time.time() < deadline, f"stalled at {len(seen)}"
            last = seen[-1] if seen else 0
            with c.stream("GET", f"{srv.url}/v1/runs/{r}/events", headers=headers(t, last)) as resp:
                assert resp.status_code == 200
                evs, _, _ = read_messages(resp, min(17, total - len(seen)))  # then drop the connection
            seen += [int(e["id"]) for e in evs]
            reconnects += 1
        for th in threads:
            th.join()
    assert seen == list(range(1, total + 1))  # contiguous, ordered, no duplicates (API-S-04/05)
    MEASUREMENTS["reconnect_loop"] = {"events": total, "reconnects": reconnects, "writers": writers}


def test_many_streams_share_pool_connections_and_release_them(db):
    t, r = new_run(db)
    n = 50
    with serve(db, pool_max=4, poll_interval=0.1) as srv, httpx.Client(timeout=30) as c, \
            contextlib.ExitStack() as stack:
        resps = [stack.enter_context(c.stream("GET", f"{srv.url}/v1/runs/{r}/events", headers=headers(t, 0)))
                 for _ in range(n)]
        assert wait_until(lambda: len(srv.hub.subs) == n)
        append(db, t, r)
        for resp in resps:
            assert read_messages(resp, 1)[0][0]["id"] == "1"
        open_conns = app_connections(db)
        MEASUREMENTS["streams_open"] = n
        MEASUREMENTS["pool_max"] = 4
        MEASUREMENTS["api_pool_connections_with_50_streams"] = open_conns
        assert open_conns <= 4  # streams do not hold a connection each
        stack.close()  # client disconnects
        assert wait_until(lambda: len(srv.hub.subs) == 0), "subscribers not released after disconnect"
    MEASUREMENTS["subscribers_after_disconnect"] = 0


def test_slow_client_and_retention_advance_close_with_control_event(db):
    t, r = new_run(db)
    # SLOW_CLIENT: queue of 3 overflows on a backlog of 10 (API-S-09).
    for _ in range(10):
        append(db, t, r)
    with serve(db, queue_max=3) as srv, httpx.Client(timeout=15) as c:
        with c.stream("GET", f"{srv.url}/v1/runs/{r}/events", headers=headers(t, 0)) as resp:
            evs, _, _ = read_messages(resp, 1)
        assert evs[0]["event"] == "stream.closing" and json.loads(evs[0]["data"]) == {"reason": "SLOW_CLIENT"}
        assert "id" not in evs[0]  # control messages never move Last-Event-ID

    # Retention advances while the stream is open (API-S-06): a gap appears after the cursor.
    t2, r2 = new_run(db)
    for _ in range(3):
        append(db, t2, r2)
    with serve(db) as srv, httpx.Client(timeout=15) as c:
        with c.stream("GET", f"{srv.url}/v1/runs/{r2}/events", headers=headers(t2, 3)) as resp:
            assert wait_until(lambda: len(srv.hub.subs) == 1)
            with psycopg.connect(db["admin"]) as w:
                w.execute("UPDATE runs SET last_seq = 6 WHERE tenant_id=%s AND id=%s", (t2, r2))
                w.execute("INSERT INTO run_events (tenant_id, run_id, sequence, type) VALUES (%s,%s,6,'x')", (t2, r2))
            evs, _, _ = read_messages(resp, 1)
        assert evs[0]["event"] == "stream.snapshot_required"


def test_stream_limit_per_tenant(db):
    t, r = new_run(db)
    with serve(db, max_streams_per_tenant=2) as srv, httpx.Client(timeout=15) as c, contextlib.ExitStack() as st:
        for _ in range(2):
            st.enter_context(c.stream("GET", f"{srv.url}/v1/runs/{r}/events", headers=headers(t, 0)))
        assert wait_until(lambda: srv.hub.count_for_tenant(t) == 2)
        assert c.get(f"{srv.url}/v1/runs/{r}/events", headers=headers(t, 0)).status_code == 429

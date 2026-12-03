"""Scenarios. Each one returns a Result and sends only what its name says, to the target given.

Paths are parameters, not product contracts. Defaults point at health endpoints that exist in the compose
file, so a first run against a real deployment is harmless.
"""
from __future__ import annotations

import http.client
import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from .common import Result, run_bounded, summarize_latencies

TIMEOUT_S = 10


def _conn(url: str) -> tuple[http.client.HTTPConnection, str]:
    p = urlsplit(url)
    cls = http.client.HTTPSConnection if p.scheme == "https" else http.client.HTTPConnection
    return cls(p.hostname, p.port or (443 if p.scheme == "https" else 80), timeout=TIMEOUT_S), p.path or "/"


def _request(base: str, method: str, path: str, body: Optional[bytes] = None, headers: Optional[dict] = None) -> tuple[int, float]:
    conn, prefix = _conn(base)
    t0 = time.perf_counter()
    try:
        conn.request(method, prefix.rstrip("/") + path, body=body, headers=headers or {})
        resp = conn.getresponse()
        resp.read()
        return resp.status, (time.perf_counter() - t0) * 1000.0
    finally:
        conn.close()


def _http_load(name: str, base: str, kind: str, method: str, path: str, body: Optional[bytes], requests: int, concurrency: int, duration_s: float) -> Result:
    deadline = time.monotonic() + duration_s
    headers = {"Content-Type": "application/json"} if body else {}

    def task(_: int) -> dict:
        status, ms = _request(base, method, path, body, headers)
        return {"status": status, "ms": ms}

    t0 = time.monotonic()
    recs = run_bounded(task, requests, concurrency, deadline)
    elapsed = time.monotonic() - t0
    done = [r for r in recs if "status" in r]
    codes: dict[str, int] = {}
    for r in done:
        codes[str(r["status"])] = codes.get(str(r["status"]), 0) + 1
    errors = sum(1 for r in recs if "error" in r)
    data = {
        "method": method,
        "path": path,
        "requested": requests,
        "completed": len(done),
        "transport_errors": errors,
        "status_counts": codes,
        "concurrency": concurrency,
        "elapsed_s": round(elapsed, 3),
        "latency": summarize_latencies([r["ms"] for r in done]),
    }
    return Result(name, base, kind, "OK", data)


def api_admission(base, kind, path, requests, concurrency, duration_s) -> Result:
    """POST burst. Counts accepted, rejected (429, 503) and failed requests. It does not say what the limit should be."""
    r = _http_load("api-admission", base, kind, "POST", path, b"{}", requests, concurrency, duration_s)
    c = r.data["status_counts"]
    r.data["rejected_429_503"] = c.get("429", 0) + c.get("503", 0)
    return r


def reads(base, kind, path, requests, concurrency, duration_s) -> Result:
    return _http_load("reads", base, kind, "GET", path, None, requests, concurrency, duration_s)


def context_assembly(base, kind, path, requests, concurrency, duration_s) -> Result:
    """POST to a context assembly endpoint. No such endpoint exists in the product yet, so --path is required."""
    return _http_load("context-assembly", base, kind, "POST", path, b"{}", requests, concurrency, duration_s)


def queue_pressure(base, kind, path, requests, concurrency, duration_s) -> Result:
    """Submits a burst larger than the concurrency to one endpoint and reports how many were refused. It does not
    read queue depth. Pair it with pg-stats (outbox rows) and temporal-throughput for backlog."""
    r = _http_load("queue-pressure", base, kind, "POST", path, b"{}", requests, concurrency, duration_s)
    r.notes.append("Backlog is not read by this scenario. Combine with pg-stats and temporal-throughput.")
    return r


def sse(base, kind, path, streams, duration_s) -> Result:
    """Opens `streams` concurrent SSE connections for duration_s and counts `data:` lines and time to first event."""
    deadline = time.monotonic() + duration_s

    def task(_: int) -> dict:
        conn, prefix = _conn(base)
        t0 = time.perf_counter()
        first_ms = None
        events = 0
        try:
            conn.request("GET", prefix.rstrip("/") + path, headers={"Accept": "text/event-stream"})
            resp = conn.getresponse()
            if resp.status != 200:
                return {"status": resp.status, "events": 0, "first_ms": None}
            while time.monotonic() < deadline:
                try:
                    line = resp.fp.readline()
                except OSError:
                    break
                if not line:
                    break
                if line.startswith(b"data:"):
                    events += 1
                    if first_ms is None:
                        first_ms = (time.perf_counter() - t0) * 1000.0
            return {"status": 200, "events": events, "first_ms": first_ms}
        finally:
            conn.close()

    recs = run_bounded(task, streams, streams)
    ok = [r for r in recs if r.get("status") == 200]
    data = {
        "streams_requested": streams,
        "streams_opened": len(ok),
        "failed": len(recs) - len(ok),
        "events_total": sum(r["events"] for r in ok),
        "time_to_first_event": summarize_latencies([r["first_ms"] for r in ok if r["first_ms"] is not None]),
    }
    return Result("sse", base, kind, "OK", data)


def pg_stats(base, kind, runner, psql: str, host: str, port: str, user: str, dbname: str, pgpassfile: Optional[str]) -> Result:
    """Reads pg_stat_database and pg_stat_activity counts. Read-only SQL, no table names, no row data."""
    if shutil.which(psql) is None and not os.path.isabs(psql):
        return Result("pg-stats", base, kind, "SKIPPED_NO_TOOL", notes=[f"{psql} not found"])
    sql = (
        "SELECT json_build_object("
        "'connections', (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()),"
        "'max_connections', current_setting('max_connections')::int,"
        "'xact_commit', d.xact_commit, 'xact_rollback', d.xact_rollback, 'deadlocks', d.deadlocks,"
        "'blks_hit', d.blks_hit, 'blks_read', d.blks_read) "
        "FROM pg_stat_database d WHERE d.datname = current_database()"
    )
    env = {"PGPASSFILE": pgpassfile} if pgpassfile else {}
    res = runner.run([psql, "--host", host, "--port", port, "--username", user, "--no-password", "--dbname", dbname, "-X", "-A", "-t", "-c", sql], env)
    if res.returncode != 0:
        return Result("pg-stats", base, kind, "FAILED", notes=[f"psql exit {res.returncode}"])
    import json

    return Result("pg-stats", base, kind, "OK", json.loads(res.stdout.strip() or "{}"))


def temporal_throughput(base, kind, runner, tool: str, address: str, namespace: str, interval_s: float) -> Result:
    """Counts workflow executions twice with the `temporal` CLI and reports the difference over the interval."""
    if shutil.which(tool) is None and not os.path.isabs(tool):
        return Result("temporal-throughput", base, kind, "SKIPPED_NO_TOOL", notes=[f"{tool} not found"])

    def count() -> Optional[int]:
        res = runner.run([tool, "workflow", "count", "--address", address, "--namespace", namespace])
        m = re.search(r"(\d+)", res.stdout) if res.returncode == 0 else None
        return int(m.group(1)) if m else None

    first = count()
    time.sleep(interval_s)
    second = count()
    if first is None or second is None:
        return Result("temporal-throughput", base, kind, "FAILED", notes=["could not read the workflow count"])
    return Result("temporal-throughput", base, kind, "OK", {"count_before": first, "count_after": second, "interval_s": interval_s, "delta": second - first})


def _proc_sample(pid: int) -> Optional[dict]:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        ticks = int(stat[11]) + int(stat[12])  # utime + stime
        rss_kb = 0
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
        return {"ticks": ticks, "rss_kb": rss_kb}
    except (OSError, IndexError, ValueError):
        return None


def sample_cpu_mem(base, kind, pids: list[int], duration_s: float, interval_s: float) -> Result:
    """Samples CPU (percent of one core) and resident memory for local processes from /proc. Linux only."""
    if not Path("/proc/self/stat").exists():
        return Result("cpu-mem", base, kind, "SKIPPED_NO_TOOL", notes=["/proc is not available"])
    hz = os.sysconf("SC_CLK_TCK")
    series: dict[int, list[dict]] = {p: [] for p in pids}
    prev = {p: (_proc_sample(p), time.monotonic()) for p in pids}
    end = time.monotonic() + duration_s
    while time.monotonic() < end:
        time.sleep(interval_s)
        for p in pids:
            cur, now = _proc_sample(p), time.monotonic()
            before, t_before = prev[p]
            if cur and before and now > t_before:
                cpu = (cur["ticks"] - before["ticks"]) / hz / (now - t_before) * 100.0
                series[p].append({"cpu_pct": round(cpu, 2), "rss_kb": cur["rss_kb"]})
            prev[p] = (cur, now)
    data = {
        str(p): {
            "samples": len(v),
            "cpu_pct_max": max((s["cpu_pct"] for s in v), default=None),
            "rss_kb_max": max((s["rss_kb"] for s in v), default=None),
        }
        for p, v in series.items()
    }
    return Result("cpu-mem", base, kind, "OK", {"processes": data, "interval_s": interval_s})

"""Bench tools against a local stub HTTP server. No real RelayForge, no network beyond 127.0.0.1."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from bench import cli
from bench.common import (
    BenchRefused,
    check_limits,
    check_target,
    is_local_host,
    label_for,
    summarize_latencies,
)
from ops_common import Result as RunResult

ADMIT_LIMIT = 5


class Stub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.lock = threading.Lock()
        self.hits = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.admitted = 0

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    _left = False

    def _enter(self):
        self._left = False
        s = self.server
        with s.lock:
            s.hits += 1
            s.in_flight += 1
            s.max_in_flight = max(s.max_in_flight, s.in_flight)

    def _leave(self):
        # Must run before the response is written: once the client sees the reply it may start the next
        # request, and a late decrement would be counted as extra concurrency (measurement race).
        if self._left:
            return
        self._left = True
        with self.server.lock:
            self.server.in_flight -= 1

    def _send(self, code, body=b"{}"):
        self._leave()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._enter()
        try:
            if self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self._leave()
                self.end_headers()
                for i in range(3):
                    self.wfile.write(f"data: {i}\n\n".encode())
                    self.wfile.flush()
                return
            time.sleep(0.01)
            self._send(200, b'{"ok":true}')
        finally:
            self._leave()

    def do_POST(self):
        self._enter()
        try:
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            with self.server.lock:
                self.server.admitted += 1
                n = self.server.admitted
            time.sleep(0.005)
            self._send(202 if n <= ADMIT_LIMIT else 429)
        finally:
            self._leave()


@pytest.fixture()
def stub():
    s = Stub()
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()
    s.server_close()


def run_cli(capsys, *argv, runner=None):
    rc = cli.main(list(argv), runner)
    out = capsys.readouterr()
    return rc, (json.loads(out.out) if out.out.strip() else None), out.err


def test_reads_against_stub_are_labelled_simulated(stub, capsys):
    rc, res, _ = run_cli(capsys, "reads", "--target", stub.url, "--target-kind", "stub", "--requests", "20", "--concurrency", "4", "--path", "/health/ready")
    assert rc == 0
    assert res["label"] == "simulated" and res["status"] == "OK"
    assert res["data"]["completed"] == 20 and res["data"]["status_counts"] == {"200": 20}
    assert res["data"]["latency"]["count"] == 20
    assert any("No capacity" in n for n in res["notes"])


def test_deployment_kind_is_labelled_measured():
    assert label_for("deployment") == "measured" and label_for("stub") == "simulated"
    with pytest.raises(BenchRefused):
        label_for("production")


def test_concurrency_is_bounded(stub, capsys):
    rc, res, _ = run_cli(capsys, "reads", "--target", stub.url, "--target-kind", "stub", "--requests", "60", "--concurrency", "3")
    assert rc == 0
    assert stub.max_in_flight <= 3


def test_admission_counts_rejections(stub, capsys):
    rc, res, _ = run_cli(capsys, "api-admission", "--target", stub.url, "--target-kind", "stub", "--path", "/admit", "--requests", "12", "--concurrency", "2")
    assert rc == 0
    assert res["data"]["status_counts"] == {"202": ADMIT_LIMIT, "429": 12 - ADMIT_LIMIT}
    assert res["data"]["rejected_429_503"] == 12 - ADMIT_LIMIT


def test_queue_pressure_and_context_assembly_use_post(stub, capsys):
    for name in ("queue-pressure", "context-assembly"):
        rc, res, _ = run_cli(capsys, name, "--target", stub.url, "--target-kind", "stub", "--path", "/x", "--requests", "4", "--concurrency", "2")
        assert rc == 0 and res["data"]["method"] == "POST" and res["data"]["completed"] == 4


def test_sse_counts_events(stub, capsys):
    rc, res, _ = run_cli(capsys, "sse", "--target", stub.url, "--target-kind", "stub", "--path", "/events", "--streams", "3", "--duration", "5")
    assert rc == 0
    assert res["data"]["streams_opened"] == 3 and res["data"]["events_total"] == 9
    assert res["data"]["time_to_first_event"]["count"] == 3


def test_unreachable_target_is_counted_not_raised(capsys):
    rc, res, _ = run_cli(capsys, "reads", "--target", "http://127.0.0.1:9", "--target-kind", "stub", "--requests", "3", "--concurrency", "1")
    assert rc == 0
    assert res["data"]["transport_errors"] == 3 and res["data"]["completed"] == 0


def test_non_local_target_refused_and_nothing_sent(stub, capsys):
    rc, res, err = run_cli(capsys, "reads", "--target", "http://example.com", "--target-kind", "stub")
    assert rc == 2 and res is None and "not local" in err
    assert stub.hits == 0


def test_dns_names_are_never_local_without_flag():
    assert is_local_host("localhost") and is_local_host("127.0.0.1") and is_local_host("::1") and is_local_host("[::1]")
    assert not is_local_host("127.0.0.1.example.com") and not is_local_host("10.0.0.5") and not is_local_host("")
    assert check_target("http://10.0.0.5:8000/", allow_non_local=True) == "http://10.0.0.5:8000"


def test_bad_targets_and_limits_refused():
    for url in ("ftp://127.0.0.1", "http://user:pw@127.0.0.1", "127.0.0.1:8000"):
        with pytest.raises(BenchRefused):
            check_target(url, False)
    for args in ((0, 5), (65, 5), (4, 0), (4, 301), (4, 5, 0), (4, 5, 100_001)):
        with pytest.raises(BenchRefused):
            check_limits(*args)
    check_limits(64, 300, 100_000)


def test_cli_refuses_excess_concurrency_without_sending(stub, capsys):
    rc, _, err = run_cli(capsys, "reads", "--target", stub.url, "--target-kind", "stub", "--concurrency", "500")
    assert rc == 2 and "--concurrency" in err and stub.hits == 0


def test_target_kind_is_required(stub):
    with pytest.raises(SystemExit):
        cli.main(["reads", "--target", stub.url])


class FakeRunner:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    def run(self, argv, env=None):
        self.calls.append((list(argv), dict(env or {})))
        return self.results.pop(0)


def test_pg_stats_uses_read_only_sql_and_no_password_on_command_line(capsys):
    payload = json.dumps({"connections": 3, "max_connections": 100, "xact_commit": 1, "xact_rollback": 0, "deadlocks": 0, "blks_hit": 5, "blks_read": 1})
    r = FakeRunner([RunResult(0, payload + "\n")])
    rc, res, _ = run_cli(capsys, "pg-stats", "--target-kind", "stub", "--psql", "/bin/true", "--pgpassfile", "/secure/pgpass", runner=r)
    assert rc == 0 and res["data"]["max_connections"] == 100
    argv, env = r.calls[0]
    assert env == {"PGPASSFILE": "/secure/pgpass"} and "--no-password" in argv
    sql = argv[argv.index("-c") + 1].upper()
    assert sql.startswith("SELECT") and not any(w in sql for w in ("INSERT", "UPDATE", "DELETE", "DROP"))


def test_pg_stats_non_local_host_refused(capsys):
    rc, _, err = run_cli(capsys, "pg-stats", "--target-kind", "stub", "--pg-host", "db.example.com", runner=FakeRunner([]))
    assert rc == 2 and "not local" in err


def test_pg_stats_and_temporal_skip_when_tool_missing(capsys):
    rc, res, _ = run_cli(capsys, "pg-stats", "--target-kind", "stub", "--psql", "definitely-not-installed-psql", runner=FakeRunner([]))
    assert rc == 1 and res["status"] == "SKIPPED_NO_TOOL"
    rc, res, _ = run_cli(capsys, "temporal-throughput", "--target-kind", "stub", "--temporal-bin", "definitely-not-installed-temporal", runner=FakeRunner([]))
    assert rc == 1 and res["status"] == "SKIPPED_NO_TOOL"


def test_temporal_throughput_reports_delta(capsys):
    r = FakeRunner([RunResult(0, "Total: 10\n"), RunResult(0, "Total: 25\n")])
    rc, res, _ = run_cli(capsys, "temporal-throughput", "--target-kind", "stub", "--temporal-bin", "/bin/true", "--interval", "0.01", runner=r)
    assert rc == 0 and res["data"]["delta"] == 15


def test_temporal_non_local_address_refused(capsys):
    rc, _, err = run_cli(capsys, "temporal-throughput", "--target-kind", "stub", "--temporal-address", "temporal.example.com:7233", runner=FakeRunner([]))
    assert rc == 2


@pytest.mark.skipif(not os.path.exists("/proc/self/stat"), reason="needs /proc")
def test_cpu_mem_samples_own_process(capsys):
    rc, res, _ = run_cli(capsys, "cpu-mem", "--target-kind", "stub", "--pid", str(os.getpid()), "--duration", "0.5", "--interval", "0.1")
    assert rc == 0
    p = res["data"]["processes"][str(os.getpid())]
    assert p["samples"] >= 1 and p["rss_kb_max"] > 0


def test_cpu_mem_needs_pid(capsys):
    rc, _, err = run_cli(capsys, "cpu-mem", "--target-kind", "stub")
    assert rc == 2 and "--pid" in err


def test_output_file_and_no_em_dash(stub, tmp_path, capsys):
    out = tmp_path / "r.json"
    rc, res, _ = run_cli(capsys, "reads", "--target", stub.url, "--target-kind", "stub", "--requests", "2", "--concurrency", "1", "--output", str(out))
    assert rc == 0 and res is None
    text = out.read_text(encoding="utf-8")
    assert "\u2014" not in text and json.loads(text)["label"] == "simulated"


def test_summarize_empty():
    assert summarize_latencies([]) == {"count": 0, "min_ms": None, "p50_ms": None, "p95_ms": None, "max_ms": None}

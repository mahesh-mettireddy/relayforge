"""Fixtures of the performance suite (T24, TEST_STRATEGY section 9, SRD NFR-01, NFR-02, NFR-09, NFR-13).

The system under test is real: PostgreSQL with the production migrations and restricted roles, the API application
in its own process with production settings from the environment, the real outbox relay, a real Temporal dev
server (`start_local`) and the production RunWorkflow and run activities. No model is called: the planner activity
is the scripted test double of the run suite, so every figure here is inference-free and the model-dependent part
is reported as SKIPPED, never as a pass (SRD 2.1).

Every figure carries the fields NFR-09 requires. The report is written as JSON to RF_PERF_REPORT (default: the
pytest temporary directory) and each measured value is also attached to the JUnit XML as a property.
"""
import json
import os
import platform
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from psycopg import sql
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
for _d in (TESTS / "fixtures", TESTS / "integration" / "api", TESTS / "reliability" / "run", TESTS / "security",
           HERE):
    if str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

from dbroles import create_database  # noqa: E402
from identity_keys import AUDIENCE, ISSUER, KeySet  # noqa: E402
from perfutil import Report  # noqa: E402

from relayforge.infrastructure.db.migrate import upgrade  # noqa: E402


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--concurrency", type=int, default=5,
                     help="users, each in its own workspace, in the demo admission check (default 5)")


@pytest.fixture(scope="session")
def concurrency(request: pytest.FixtureRequest) -> int:
    return int(request.config.getoption("--concurrency"))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "requires_db: needs a real PostgreSQL, runs only in CI")


@pytest.fixture(scope="session")
def report(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Report]:
    out = Path(os.environ.get("RF_PERF_REPORT") or tmp_path_factory.mktemp("perf") / "performance-report.json")
    r = Report()
    yield r
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(r.document(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"\nT24 report written to {out}")


@pytest.fixture(scope="session")
def env() -> Iterator[SimpleNamespace]:
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    name = "rf_perf_" + uuid.uuid4().hex[:8]
    dsn = create_database(super_dsn, "rf_perf_", name)
    upgrade(dsn["rf_admin"])
    yield SimpleNamespace(dsn=dsn, name=name, super_dsn=super_dsn)
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def keys() -> KeySet:
    return KeySet("kid-perf")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def api(env: SimpleNamespace, keys: KeySet, tmp_path_factory: pytest.TempPathFactory,
        report: Report) -> Iterator[SimpleNamespace]:
    """The API in a separate process. The first request after start is recorded as the cold sample."""
    d = tmp_path_factory.mktemp("api")
    jwks = d / "jwks.json"
    jwks.write_text(json.dumps({"keys": [keys.jwk]}), encoding="utf-8")
    port = _free_port()
    child_env = {
        "PATH": os.environ.get("PATH", ""), "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
        "RELAYFORGE_API_DSN": env.dsn["rf_api"], "RF_API_HOST": "127.0.0.1", "RF_API_PORT": str(port),
        "RF_PERF_JWKS_FILE": str(jwks), "RF_PERF_ISSUER": ISSUER, "RF_PERF_AUDIENCE": AUDIENCE,
        # Capacity settings under test (the demo profile sets small pools). Unset means the application defaults.
        **{k: v for k, v in os.environ.items() if k.startswith(("RF_API_POOL_", "RF_SSE_"))},
    }
    proc = subprocess.Popen([sys.executable, str(HERE / "perf_api_server.py")], env=child_env,  # noqa: S603
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}"
    end = time.monotonic() + 30
    while True:
        assert proc.poll() is None, proc.stderr.read().decode()[-2000:] if proc.stderr else "API exited"
        try:
            if httpx.get(base + "/health/ready", timeout=1.0).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        assert time.monotonic() < end, "the API did not become ready"
        time.sleep(0.1)
    report.configuration["api"] = {
        "process": "separate uvicorn process, ApiSettings.from_env defaults (pool 1..10, SSE 5 per principal, "
                   "50 per tenant) unless RF_API_POOL_* or RF_SSE_* are set in the environment",
        "capacity_overrides": {k: v for k, v in os.environ.items() if k.startswith(("RF_API_POOL_", "RF_SSE_"))},
        "load_generator": "pytest process on the same host, httpx clients",
    }
    yield SimpleNamespace(base=base, pid=proc.pid, proc=proc)
    report.resources["api_process"] = _proc_resources(proc.pid)
    proc.terminate()
    proc.wait(timeout=20)


def _proc_resources(pid: int) -> dict[str, Any]:
    """Peak resident memory and CPU seconds of a local process, from /proc (Linux). Unknown elsewhere."""
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
    except OSError:
        return {"peak_rss_mib": "unknown", "cpu_seconds": "unknown"}
    hwm = next((int(line.split()[1]) for line in status.splitlines() if line.startswith("VmHWM:")), None)
    ticks = os.sysconf("SC_CLK_TCK")
    cpu = (int(stat[11]) + int(stat[12])) / ticks  # utime + stime
    return {"peak_rss_mib": round(hwm / 1024, 1) if hwm else "unknown", "cpu_seconds": round(cpu, 2)}


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def temporal(report: Report) -> AsyncIterator[WorkflowEnvironment]:
    env = await WorkflowEnvironment.start_local()
    report.configuration["temporal"] = "temporalio WorkflowEnvironment.start_local (dev server, in-memory)"
    try:
        yield env
    finally:
        await env.shutdown()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(temporal: WorkflowEnvironment) -> Client:
    return temporal.client


@pytest.fixture(scope="session", autouse=True)
def _software(env: SimpleNamespace, report: Report) -> None:
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        pg = c.execute("SHOW server_version").fetchone()
    report.software.update({"python": platform.python_version(), "postgresql": pg[0] if pg else "unknown",
                            "commit": _commit()})


def _commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=TESTS, capture_output=True, text=True,  # noqa: S607
                             timeout=10, check=False)
    except OSError:
        return "unknown"
    return out.stdout.strip() or "unknown"

"""The real example ticket service as a local process (TASK-36). No database is needed."""
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

SERVICE_DIR = Path(__file__).resolve().parents[3] / "examples" / "financial-reconciliation"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def service(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SimpleNamespace]:
    d = tmp_path_factory.mktemp("tickets")
    read, write = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    (d / "read").write_text(read)
    (d / "write").write_text(write)
    port = _free_port()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "TICKETS_DB": str(d / "t.sqlite3"),
        "TICKETS_READ_TOKEN_FILE": str(d / "read"),
        "TICKETS_WRITE_TOKEN_FILE": str(d / "write"),
        "TICKETS_PORT": str(port),
        "PYTHONPATH": str(SERVICE_DIR),
    }
    proc = subprocess.Popen([sys.executable, "-m", "ticket_service"], cwd=SERVICE_DIR, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    end = time.monotonic() + 20
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(base + "/health", timeout=1):  # noqa: S310 - fixed local URL
                break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("ticket service did not start")
    yield SimpleNamespace(base=base, read=read, write=write, port=port)
    proc.terminate()
    proc.wait(timeout=10)

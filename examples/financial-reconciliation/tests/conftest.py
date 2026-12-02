"""Shared fixtures. The database fixtures use a real PostgreSQL started by the pgserver package."""
from __future__ import annotations

import os
import pwd
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DB_DIR = ROOT / "db"
DATA_DIR = ROOT / "data"
BUSINESS_DATE = "2026-12-01"
READER_PASSWORD = "test-only-reader-password"  # noqa: S105 (throwaway password of a disposable test database)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pg_bin(name: str) -> str:
    """PostgreSQL binaries: $EXAMPLE_PG_BIN, then PATH, then the ones bundled in the pgserver package."""
    override = os.environ.get("EXAMPLE_PG_BIN")
    if override:
        return str(Path(override) / name)
    found = shutil.which(name)
    if found:
        return found
    import pgserver

    return str(Path(pgserver.__file__).parent / "pginstall" / "bin" / name)


class ExampleDb:
    def __init__(self, socket_dir: str, psql: str) -> None:
        self.socket_dir, self.psql = socket_dir, psql

    def conninfo(self, user: str, dbname: str = "example") -> str:
        return f"host={self.socket_dir} user={user} dbname={dbname}"

    def run_psql(self, *args: str, env: dict[str, str] | None = None, dbname: str = "example") -> str:
        cmd = [self.psql, "-X", "-v", "ON_ERROR_STOP=1", "-h", self.socket_dir, "-U", "postgres", "-d", dbname, *args]
        done = subprocess.run(cmd, capture_output=True, text=True, check=True, env=env)  # noqa: S603
        return done.stdout


@pytest.fixture(scope="session")
def example_db() -> Iterator[ExampleDb]:
    """A disposable PostgreSQL 16 started for the test session. PostgreSQL refuses to run as root, so under
    root (some sandboxes) it runs as `nobody`. Authentication is `trust` on a private unix socket, so these
    tests prove privileges (what the example_reader role may do), not password handling."""
    root = os.geteuid() == 0
    base = Path(tempfile.mkdtemp(prefix="exdb"))
    prefix: list[str] = []
    if root:
        nobody = pwd.getpwnam("nobody")
        os.chown(base, nobody.pw_uid, nobody.pw_gid)
        prefix = ["setpriv", f"--reuid={nobody.pw_uid}", f"--regid={nobody.pw_gid}", "--clear-groups"]
    base.chmod(0o700)
    data = base / "data"
    sockets = base / "s"

    def run(*cmd: str) -> None:
        subprocess.run([*prefix, *cmd], check=True, capture_output=True, text=True, cwd=base)  # noqa: S603

    run("mkdir", str(sockets))
    run(_pg_bin("initdb"), "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8", "--locale=C")
    run(_pg_bin("pg_ctl"), "-D", str(data), "-w", "-l", str(base / "pg.log"), "-o",
        f"-c listen_addresses= -c unix_socket_directories={sockets} -c fsync=off", "start")
    try:
        db = ExampleDb(str(sockets), _pg_bin("psql"))
        db.run_psql("-c", "CREATE DATABASE example", dbname="postgres")
        secret = base / "example_pg_reader"
        secret.write_text(READER_PASSWORD + "\n")
        secret.chmod(0o644)
        # roles.sql reads the password from the secret file path in this variable, as the container does.
        env = {**os.environ, "EXAMPLE_PG_READER_FILE": str(secret)}
        db.run_psql("-f", str(DB_DIR / "schema.sql"), "-f", str(DB_DIR / "seed.sql"), "-f", str(DB_DIR / "roles.sql"),
                    env=env)
        yield db
    finally:
        run(_pg_bin("pg_ctl"), "-D", str(data), "-m", "immediate", "stop")
        shutil.rmtree(base, ignore_errors=True)

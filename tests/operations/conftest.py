"""Fixtures for the backup and restore tests. Unit tests use FakeRunner, so no PostgreSQL or openssl is needed."""
import os
import pathlib
import secrets
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))

import ops_common  # noqa: E402
from ops_common import Result, Runner  # noqa: E402

# The live T06 suite (tests/operations/live) needs the production Postgres init path and runs only in
# .github/workflows/ci-t06.yml, which sets RF_T06_LIVE=1. Elsewhere it is not collected, so the ci-fast operations
# gate sees no skipped tests. tests/operations/test_t06_prod_workflow.py checks the wiring.
collect_ignore = [] if os.environ.get("RF_T06_LIVE") == "1" else ["live"]

KEY_TEXT = "KEYMATERIAL-" + "k" * 40
# Generated per test session so no literal credential is committed.
EPHEMERAL_PW = "pw" + secrets.token_hex(12)
EPHEMERAL_PW2 = "pw" + secrets.token_hex(12)
PGPASS_TEXT = f"db:5432:*:rf_backup:{EPHEMERAL_PW}"


class FakeRunner(Runner):
    """Records every call. psql answers come from `rules`: (substring of the SQL, rows) in order."""

    def __init__(self, rules=None, pg_dump_rc=0, pg_dump_stderr="", server="16.2"):
        self.calls = []
        self.rules = list(rules or [])
        self.pg_dump_rc, self.pg_dump_stderr, self.server = pg_dump_rc, pg_dump_stderr, server
        self.dump_bytes = b"PGDMP-fake-dump-bytes"

    def sql_calls(self):
        return [c[0][c[0].index("-c") + 1] for c in self.calls if c[0][0] == "psql"]

    def run(self, argv, env=None):
        self.calls.append((list(argv), dict(env or {})))
        prog = argv[0]
        if prog == "psql":
            sql = argv[argv.index("-c") + 1]
            for needle, rows in self.rules:
                if needle in sql:
                    rows = rows(sql) if callable(rows) else rows
                    if "FROM pg_roles r" in sql:  # the server reports the user that connected
                        rows = [(rows[0][0], rows[0][1], argv[argv.index("--username") + 1], rows[0][3])]
                    return Result(0, "".join("|".join(map(str, r)) + "\n" for r in rows))
            if "SHOW server_version" in sql:
                return Result(0, self.server + "\n")
            return Result(0, "")
        if prog == "pg_dump":
            if "--version" in argv:
                return Result(0, "pg_dump (PostgreSQL) 16.2\n")
            if self.pg_dump_rc == 0:
                pathlib.Path(argv[argv.index("--file") + 1]).write_bytes(self.dump_bytes)
            return Result(self.pg_dump_rc, "", self.pg_dump_stderr)
        if prog == "pg_restore":
            return Result(0)
        if prog == "openssl":
            src, dst = argv[argv.index("-in") + 1], argv[argv.index("-out") + 1]
            data = pathlib.Path(src).read_bytes()
            pathlib.Path(dst).write_bytes(data[::-1])  # reversible stand-in for a cipher
            return Result(0)
        return Result(127, "", "unknown")


def backup_rules(owned="0", sup="f", bypass="t", counts=None, alembic="0003_rls_roles_grants"):
    counts = counts if counts is not None else [("tenants", "t1", 1), ("runs", "t1", 4)]
    return [
        ("FROM pg_roles r", [(sup, bypass, "rf_backup", owned)]),
        ("SELECT version_num FROM alembic_version", [(alembic,)]),
        ("information_schema.columns", [("runs",)]),
        ("UNION ALL SELECT 'runs'", counts),
        ("tenant_event_seq", [("tenant_event_seq", "t1", "7"), ("outbox_state", "DELIVERED", "2"),
                              ("outbox_max_ordinal", "all", "9")]),
    ]


@pytest.fixture
def allow_tmp(monkeypatch):
    """tmp_path lives under /tmp, which the tool rightly refuses. Lift only that check for tests."""
    monkeypatch.setattr(ops_common, "EPHEMERAL_PREFIXES", ())
    monkeypatch.setattr(ops_common, "read_mounts", lambda: "")


@pytest.fixture
def key_file(tmp_path):
    d = tmp_path / "keys"
    d.mkdir()
    p = d / "backup.key"
    p.write_text(KEY_TEXT)
    p.chmod(0o600)
    return p


@pytest.fixture
def out_dir(tmp_path):
    d = tmp_path / "out"
    d.mkdir()
    return d


@pytest.fixture
def pgpass_file(tmp_path):
    p = tmp_path / "pgpass"
    p.write_text(PGPASS_TEXT)
    p.chmod(0o600)
    return p


@pytest.fixture
def backup_kwargs(out_dir, key_file, pgpass_file):
    return dict(
        out_dir=str(out_dir), key_file=str(key_file), databases=["app=relayforge"], host="db", port="5432",
        user="rf_backup", temporal_user=None, pgpassfile=str(pgpass_file), retention_days=30,
        app_version="1.2.3", temporal_version="1.26.2", quiesce_attested=True, partial=True,
    )


def pytest_configure(config):
    config.addinivalue_line("markers", "pg_integration: needs native PostgreSQL binaries, skipped when absent")

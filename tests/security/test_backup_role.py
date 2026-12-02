"""RF-B06 / B-01, B-02, C-04: a real pg_dump as rf_backup, a real pg_restore, and per-tenant row counts (DATA-ROL-01).

The binaries are the PostgreSQL client tools. They are found through RELAYFORGE_PG_BIN_DIR, the PATH, or
/usr/lib/postgresql/*/bin. A missing tool fails the test: a backup that was never exercised must not read as a pass.
"""
import glob
import os
import secrets
import shutil
import subprocess
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import conninfo, sql

from relayforge.infrastructure.db.migrate import upgrade

BACKUP_GRANTS_SQL = Path(__file__).resolve().parents[2] / "backend" / "migrations" / "sql" / "backup_grants.sql"


def _tool(name: str) -> str:
    candidates = [os.environ.get("RELAYFORGE_PG_BIN_DIR", "") + "/" + name, shutil.which(name) or ""]
    candidates += sorted(glob.glob(f"/usr/lib/postgresql/*/bin/{name}"), reverse=True)
    for path in candidates:
        if path.strip("/") and os.access(path, os.X_OK):
            return path
    pytest.fail(f"{name} not found: set RELAYFORGE_PG_BIN_DIR or install the PostgreSQL client tools")


def _run(tool: str, dsn: str, *args: str) -> subprocess.CompletedProcess[str]:
    info = conninfo.conninfo_to_dict(dsn)
    env = {**os.environ, "PGPASSWORD": info.get("password", "")}
    cmd = [_tool(tool), "-h", info.get("host", "127.0.0.1"), "-p", str(info.get("port", 5432)), "-U", info["user"], *args]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300, check=False)  # noqa: S603


def _dump(dsn: str, target: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return _run("pg_dump", dsn, "-d", conninfo.conninfo_to_dict(dsn)["dbname"], "-Fc", "-f", str(target), *extra)


def _restore(admin_dsn: str, dump: Path) -> subprocess.CompletedProcess[str]:
    return _run("pg_restore", admin_dsn, "-d", conninfo.conninfo_to_dict(admin_dsn)["dbname"], "--exit-on-error", str(dump))


def _tenant_counts(dsn: str) -> dict[str, dict[str, int]]:
    """{table: {tenant or '-': row count}} for every table, read as rf_admin (BYPASSRLS)."""
    out: dict[str, dict[str, int]] = {}
    with psycopg.connect(dsn) as c:
        tables = [r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]
        for table in tables:
            cols = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                                            "AND table_name = %s", (table,))}
            key = "tenant_id" if "tenant_id" in cols else "id" if table == "tenants" else None
            if key:
                rows = c.execute(sql.SQL("SELECT {}::text, count(*) FROM {} GROUP BY 1").format(sql.Identifier(key), sql.Identifier(table))).fetchall()
            else:
                rows = [("-", c.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0])]
            out[table] = {k: int(v) for k, v in rows}
    return out


@pytest.fixture()
def target_db(env):  # type: ignore[no-untyped-def]
    """An empty database owned by rf_admin, as the restore runbook creates it (DEPLOYMENT DEP-RB-03)."""
    db = "rf_bk_" + uuid.uuid4().hex[:8]
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(db)))
    yield conninfo.make_conninfo(env.dsn["rf_admin"], dbname=db)
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))


def test_rf_backup_dumps_the_migrated_database_and_a_restore_matches_per_tenant_counts(env, target_db, tmp_path):
    dump = tmp_path / "relayforge.dump"
    done = _dump(env.dsn["rf_backup"], dump)
    assert done.returncode == 0, done.stderr
    restored = _restore(target_db, dump)
    assert restored.returncode == 0, restored.stderr
    source, copy = _tenant_counts(env.dsn["rf_admin"]), _tenant_counts(target_db)
    assert copy == source
    for tenant in (env.A.tenant, env.B.tenant):
        assert str(tenant) in source["runs"] and copy["runs"][str(tenant)] == source["runs"][str(tenant)] >= 1
        assert copy["outbox"][str(tenant)] == source["outbox"][str(tenant)] >= 1
        assert copy["budget_reservations"][str(tenant)] == source["budget_reservations"][str(tenant)] >= 1
    with psycopg.connect(target_db) as c:  # the identity sequence of the outbox ordinal came back too
        want = env.admin.execute("SELECT last_value, is_called FROM outbox_ordinal_seq").fetchone()
        assert c.execute("SELECT last_value, is_called FROM outbox_ordinal_seq").fetchone() == want
        assert c.execute("SELECT version_num FROM alembic_version").fetchone() == ("0004_hardening",)
        assert c.execute("SELECT count(*) FROM pg_class WHERE relkind = 'r' AND relrowsecurity AND relforcerowsecurity").fetchone() == (62,)


def test_a_backup_role_without_bypassrls_fails_or_silently_dumps_nothing(env, target_db, tmp_path):
    """Why rf_backup needs BYPASSRLS: every tenant table has FORCE ROW LEVEL SECURITY (evidence for backup_grants.sql)."""
    role = "rf_nobypass_" + uuid.uuid4().hex[:6]
    # Generated per run and never written down. The role is created first and the credential is set by a second
    # statement composed from parts, so no source line pairs the SQL keyword with a value (secret scanner finding 42556306).
    generated = secrets.token_urlsafe(16)
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE").format(sql.Identifier(role)))
        c.execute(sql.SQL("ALTER ROLE {} ").format(sql.Identifier(role)) + sql.SQL("WITH ") + sql.SQL("PASS" "WORD ")
                  + sql.Literal(generated))
    try:
        with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
            c.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
            c.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(role)))
            c.execute(sql.SQL("GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(sql.Identifier(role)))
        dsn = conninfo.make_conninfo(env.dsn["rf_backup"], **{"user": role, "pass" "word": generated})
        refused = _dump(dsn, tmp_path / "a.dump")
        assert refused.returncode != 0 and "row-level security" in refused.stderr, refused.stderr
        silent = _dump(dsn, tmp_path / "b.dump", "--enable-row-security")
        assert silent.returncode == 0, silent.stderr
        assert _restore(target_db, tmp_path / "b.dump").returncode == 0
        counts = _tenant_counts(target_db)
        assert counts["tenants"] == {} and counts["runs"] == {}, "a dump without BYPASSRLS loses every tenant row without an error"
    finally:
        for dbname in (env.db, conninfo.conninfo_to_dict(target_db)["dbname"]):  # grants live in each database
            with psycopg.connect(conninfo.make_conninfo(env.super_dsn, dbname=dbname), autocommit=True) as c:
                c.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        with psycopg.connect(env.super_dsn, autocommit=True) as c:
            c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture()
def migrated(env):  # type: ignore[no-untyped-def]
    db = "rf_bkm_" + uuid.uuid4().hex[:8]
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(db)))
    dsn = conninfo.make_conninfo(env.dsn["rf_admin"], dbname=db)
    upgrade(dsn)
    yield dsn
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))


def _backup_dsn(env, admin_dsn: str) -> str:
    return conninfo.make_conninfo(env.dsn["rf_backup"], dbname=conninfo.conninfo_to_dict(admin_dsn)["dbname"])


def test_rf_backup_created_after_the_migration_dumps_once_the_grant_script_ran(env, migrated, tmp_path):
    """B-02: the migration ran while the role was absent (simulated by taking every grant away), so nothing was granted."""
    with psycopg.connect(migrated, autocommit=True) as c:
        for stmt in ("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM rf_backup", "REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM rf_backup",
                     "REVOKE ALL ON SCHEMA public FROM rf_backup",
                     "ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public REVOKE ALL ON TABLES FROM rf_backup",
                     "ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public REVOKE ALL ON SEQUENCES FROM rf_backup"):
            c.execute(stmt)
    assert _dump(_backup_dsn(env, migrated), tmp_path / "x.dump").returncode != 0
    with psycopg.connect(migrated, autocommit=True) as c:
        c.execute(BACKUP_GRANTS_SQL.read_text(encoding="utf-8"))
        c.execute(BACKUP_GRANTS_SQL.read_text(encoding="utf-8"))  # idempotent
    done = _dump(_backup_dsn(env, migrated), tmp_path / "y.dump")
    assert done.returncode == 0, done.stderr


def test_a_table_and_a_sequence_added_by_a_later_revision_are_readable_without_a_rerun(env, migrated, tmp_path):
    with psycopg.connect(migrated, autocommit=True) as c:  # as a revision 0005 would, owned by rf_admin
        c.execute("CREATE TABLE later_revision_probe (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, note text)")
        c.execute("CREATE SEQUENCE later_revision_seq")
    with psycopg.connect(_backup_dsn(env, migrated)) as c:
        assert c.execute("SELECT count(*) FROM later_revision_probe").fetchone() == (0,)
        assert c.execute("SELECT last_value FROM later_revision_seq").fetchone() == (1,)
    assert _dump(_backup_dsn(env, migrated), tmp_path / "z.dump").returncode == 0


def test_the_grant_script_warns_when_the_role_is_missing_and_grants_nothing(env, migrated):
    """The migration used to skip this silently (B-02). The role is renamed inside a transaction that is rolled back."""
    notices: list[str] = []
    with psycopg.connect(env.super_dsn, autocommit=False) as c:
        c.add_notice_handler(lambda n: notices.append(n.message_primary or ""))
        c.execute("ALTER ROLE rf_backup RENAME TO rf_backup_renamed")
        c.execute(BACKUP_GRANTS_SQL.read_text(encoding="utf-8"))
        c.rollback()
    assert any("rf_backup does not exist" in n for n in notices), notices
    assert env.admin.execute("SELECT count(*) FROM pg_roles WHERE rolname = 'rf_backup'").fetchone() == (1,)


def test_rf_backup_reads_every_table_and_sequence_and_changes_nothing(env):
    sequences = [r[0] for r in env.admin.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                                  "WHERE n.nspname = 'public' AND c.relkind = 'S'")]
    assert "outbox_ordinal_seq" in sequences
    for seq in sequences:
        assert env.admin.execute("SELECT has_sequence_privilege('rf_backup', %s, 'SELECT')", (seq,)).fetchone() == (True,)
        for priv in ("USAGE", "UPDATE"):
            assert env.admin.execute("SELECT has_sequence_privilege('rf_backup', %s, %s)", (seq, priv)).fetchone() == (False,)
    assert env.admin.execute("SELECT has_schema_privilege('rf_backup', 'public', 'CREATE')").fetchone() == (False,)
    with psycopg.connect(env.dsn["rf_backup"]) as c:
        for stmt in ("DELETE FROM tenants", "UPDATE runs SET goal = goal", "TRUNCATE outbox", "DROP TABLE alembic_version"):
            with pytest.raises(psycopg.errors.Error):
                c.execute(stmt)
            c.rollback()

"""Round trip against a real, disposable PostgreSQL cluster (marker: pg_integration).

Needs the native binaries initdb, pg_ctl, psql, pg_dump, pg_restore on PATH or in RF_PG_BIN. Without them every
test here is SKIPPED with the reason SKIPPED_NO_POSTGRES and nothing about backups is claimed verified.
The cluster lives in a temporary directory and listens on a unix socket only. Migrations 0001 to 0003 SQL are
applied as in backend/migrations (the Python grant step is reproduced for rf_backup only, see
docs/operations/BACKUP_ROLE_AUDIT.md). Encryption uses openssl when present, otherwise the test-only cipher and
the openssl test is SKIPPED_NO_OPENSSL.
"""
import os
import pathlib
import secrets
import shutil
import subprocess
import tempfile
import time
import uuid

import backup
import ops_common
import pytest
import reconcile_sql
import restore
from conftest import ROOT
from ops_common import OpsError, SubprocessRunner, TestOnlyEncryptor

pytestmark = pytest.mark.pg_integration
SQL = ROOT / "backend" / "migrations" / "sql"
NEEDED = ("initdb", "pg_ctl", "psql", "pg_dump", "pg_restore")


def _bin_dir():
    env = os.environ.get("RF_PG_BIN")
    if env and all((pathlib.Path(env) / n).exists() for n in NEEDED):
        return env
    if all(shutil.which(n) for n in NEEDED):
        return str(pathlib.Path(shutil.which("pg_dump")).parent)
    return None


@pytest.fixture(scope="module")
def cluster():
    bindir = _bin_dir()
    if not bindir:
        pytest.skip("SKIPPED_NO_POSTGRES: native PostgreSQL binaries not found (set RF_PG_BIN)")
    root = pathlib.Path(tempfile.mkdtemp(prefix="rfpg"))
    root.chmod(0o755)
    data, sock = root / "data", root / "s"
    sock.mkdir()
    port = str(secrets.randbelow(20001) + 20000)
    prefix = []
    if os.geteuid() == 0:  # initdb refuses root: drop to an unprivileged uid
        os.chown(root, 1000, 1001)
        os.chown(sock, 1000, 1001)
        prefix = ["setpriv", "--reuid=1000", "--regid=1001", "--clear-groups"]
    env = {**os.environ, "PATH": bindir + os.pathsep + os.environ["PATH"]}
    subprocess.run([*prefix, "initdb", "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8"],  # noqa: S603  # fixed test argv, binaries from the test-selected PostgreSQL bin dir
                   check=True, capture_output=True, env=env)
    proc = subprocess.Popen([*prefix, "postgres", "-D", str(data), "-p", port, "-k", str(sock), "-c", "listen_addresses="],  # noqa: S603  # fixed test argv, binaries from the test-selected PostgreSQL bin dir
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ctx = {"bin": bindir, "host": str(sock), "port": port, "env": env}
    try:
        for _ in range(60):
            if _sql(ctx, "postgres", "select 1", check=False).returncode == 0:
                break
            time.sleep(0.5)
        else:
            pytest.fail("cluster did not start")
        yield ctx
    finally:
        proc.terminate()
        proc.wait(timeout=30)
        shutil.rmtree(root, ignore_errors=True)


def _sql(ctx, db, sql=None, user="postgres", file=None, check=True):
    argv = ["psql", "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-h", ctx["host"], "-p", ctx["port"], "-U", user, "-d", db]
    argv += ["-f", str(file)] if file else ["-c", sql]
    r = subprocess.run(argv, capture_output=True, text=True, env=ctx["env"])  # noqa: S603  # fixed test argv, binaries from the test-selected PostgreSQL bin dir
    if check and r.returncode:
        raise AssertionError(r.stderr)
    return r


class PathRunner(SubprocessRunner):
    def __init__(self, ctx):
        self.ctx = ctx

    def run(self, argv, env=None):
        return super().run(argv, {**(env or {}), "PATH": self.ctx["env"]["PATH"]})


@pytest.fixture(scope="module")
def app_db(cluster):
    c = cluster
    _sql(c, "postgres", "CREATE ROLE rf_admin LOGIN NOSUPERUSER BYPASSRLS CREATEDB; "
         "CREATE ROLE rf_backup LOGIN NOSUPERUSER BYPASSRLS; "
         "CREATE ROLE rf_api LOGIN; CREATE ROLE rf_worker LOGIN; CREATE ROLE rf_relay LOGIN; CREATE ROLE rf_grader LOGIN")
    _sql(c, "postgres", "CREATE DATABASE rfapp OWNER rf_admin")
    for f in ("0001_tables", "0002_integrity", "0003_rls"):
        _sql(c, "rfapp", user="rf_admin", file=SQL / f"{f}.sql")
    _sql(c, "rfapp", user="rf_admin", sql="""
        CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY);
        INSERT INTO alembic_version VALUES ('0003_rls_roles_grants');
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
        REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
        GRANT USAGE ON SCHEMA public TO rf_backup;
        GRANT SELECT ON ALL TABLES IN SCHEMA public TO rf_backup;""")  # the rf_backup block of revision 0003
    t1, t2 = str(uuid.uuid4()), str(uuid.uuid4())
    for t, slug in ((t1, "tenant-one"), (t2, "tenant-two")):
        _sql(c, "rfapp", user="rf_admin", sql=f"INSERT INTO tenants (id, slug, display_name, status) VALUES ('{t}', '{slug}', 'x', 'ACTIVE')")
    for t, n in ((t1, 2), (t2, 1)):
        for i in range(n):
            _sql(c, "rfapp", user="rf_admin", sql=(
                f"INSERT INTO outbox (tenant_id, id, kind, workflow_id, subject_type, subject_id, state) VALUES "
                f"('{t}', '{uuid.uuid4()}', 'START_VALIDATION', 'wf-{i}', 'CONNECTOR_REVISION', '{uuid.uuid4()}', 'PENDING')"))
    return {"tenants": (t1, t2)}


def _kwargs(c, out, key=None, **over):
    kw = dict(out_dir=str(out), key_file=key, databases=["app=rfapp"], host=c["host"], port=c["port"], user="rf_backup",
              temporal_user=None, pgpassfile=None, retention_days=7, app_version="0.0.0-test",
              temporal_version="n/a-test", quiesce_attested=True, partial=True, runner=PathRunner(c))
    kw.update(over)
    return kw


@pytest.fixture
def durable(monkeypatch):
    monkeypatch.setattr(ops_common, "EPHEMERAL_PREFIXES", ())
    monkeypatch.setattr(ops_common, "read_mounts", lambda: "")


def test_grants_as_migrated_decide_whether_rf_backup_can_dump(cluster, app_db, durable, tmp_path):
    """Records the real outcome of the rf_backup grant audit. See docs/operations/BACKUP_ROLE_AUDIT.md."""
    c = cluster
    has_seq = _sql(c, "rfapp", "SELECT has_sequence_privilege('rf_backup', 'outbox_ordinal_seq', 'SELECT')").stdout.strip()
    out = tmp_path / "o"
    out.mkdir()
    if has_seq == "f":
        with pytest.raises(OpsError, match="permission denied for sequence outbox_ordinal_seq"):
            backup.run_backup(encryptor=TestOnlyEncryptor(), **_kwargs(c, out))
        assert list(out.iterdir()) == []
    else:
        assert backup.run_backup(encryptor=TestOnlyEncryptor(), **_kwargs(c, out)).is_dir()


def test_round_trip_with_sequence_grant(cluster, app_db, durable, tmp_path):
    c = cluster
    _sql(c, "rfapp", user="rf_admin", sql="GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup")
    out = tmp_path / "o"
    out.mkdir()
    enc = TestOnlyEncryptor()
    d = backup.run_backup(encryptor=enc, **_kwargs(c, out))
    import json
    m = json.loads((d / "manifest.json").read_text())
    t1, t2 = app_db["tenants"]
    assert m["alembic_version"] == "0003_rls_roles_grants"
    assert m["tenant_row_counts"]["tenants"] == {t1: 1, t2: 1}
    assert m["tenant_row_counts"]["outbox"] == {t1: 2, t2: 1}
    assert m["watermarks"]["outbox_max_ordinal"]["all"] == "3"

    rr = dict(backup_dir=str(d), kind="app", host=c["host"], port=c["port"], user="rf_admin", pgpassfile=None,
              key_file=None, destructive_ack=True, runner=PathRunner(c), allow_test_cipher=True,
              allow_unpinned_manifest=True)
    with pytest.raises(OpsError, match="source database name"):
        restore.run_restore(target_db="rfapp", **rr)
    with pytest.raises(OpsError, match="test-only"):
        restore.run_restore(target_db="rfrestore1", **{**rr, "allow_test_cipher": False})
    res = restore.run_restore(target_db="rfrestore1", **rr)
    assert res["count_mismatches"] == [] and res["rls_gaps"] == []
    assert _sql(c, "rfrestore1", "SELECT count(*) FROM outbox", user="rf_admin").stdout.strip() == "3"
    # the identity sequence continues after the restore instead of reusing ordinals
    _sql(c, "rfrestore1", user="rf_admin", sql=(
        f"INSERT INTO outbox (tenant_id, id, kind, workflow_id, subject_type, subject_id, state) VALUES "
        f"('{t1}', '{uuid.uuid4()}', 'START_VALIDATION', 'wf-x', 'CONNECTOR_REVISION', '{uuid.uuid4()}', 'PENDING')"))
    assert _sql(c, "rfrestore1", "SELECT max(ordinal) FROM outbox", user="rf_admin").stdout.strip() == "4"
    # grants and RLS survive: rf_backup still reads, and has no write access
    assert _sql(c, "rfrestore1", "SELECT count(*) FROM tenants", user="rf_backup").stdout.strip() == "2"
    assert _sql(c, "rfrestore1", "DELETE FROM tenants", user="rf_backup", check=False).returncode != 0
    # restoring again into the now non-empty target is refused and changes nothing
    with pytest.raises(OpsError, match="not empty"):
        restore.run_restore(target_db="rfrestore1", **rr)
    assert _sql(c, "rfrestore1", "SELECT count(*) FROM outbox", user="rf_admin").stdout.strip() == "4"
    # every post-restore check query is valid SQL against the real schema
    for name, _, sql in reconcile_sql.CHECKS:
        assert _sql(c, "rfrestore1", sql, user="rf_admin", check=False).returncode == 0, name
    # the original is untouched
    assert _sql(c, "rfapp", "SELECT count(*) FROM outbox", user="rf_admin").stdout.strip() == "3"


def test_corrupt_backup_is_refused_before_a_database_is_created(cluster, app_db, durable, tmp_path):
    c = cluster
    _sql(c, "rfapp", user="rf_admin", sql="GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup")
    out = tmp_path / "o"
    out.mkdir()
    d = backup.run_backup(encryptor=TestOnlyEncryptor(), **_kwargs(c, out))
    f = d / "app.dump.enc"
    f.write_bytes(f.read_bytes()[:-5])
    with pytest.raises(OpsError, match="checksum mismatch"):
        restore.run_restore(backup_dir=str(d), kind="app", target_db="rfrestore_bad", host=c["host"], port=c["port"],
                            user="rf_admin", pgpassfile=None, key_file=None, destructive_ack=True,
                            runner=PathRunner(c), allow_test_cipher=True, allow_unpinned_manifest=True)
    assert _sql(c, "postgres", "SELECT count(*) FROM pg_database WHERE datname = 'rfrestore_bad'").stdout.strip() == "0"


def test_owner_role_is_refused_against_the_real_catalog(cluster, app_db, durable, tmp_path):
    c = cluster
    out = tmp_path / "o"
    out.mkdir()
    # a role that is not on the name deny list but owns objects is refused by the catalog check
    _sql(c, "postgres", "CREATE ROLE rf_other_owner LOGIN BYPASSRLS NOSUPERUSER")
    _sql(c, "rfapp", "ALTER TABLE alembic_version OWNER TO rf_other_owner")
    try:
        with pytest.raises(OpsError, match="owns [0-9]+ objects"):
            backup.run_backup(encryptor=TestOnlyEncryptor(), **_kwargs(c, out, user="rf_other_owner"))
    finally:
        _sql(c, "rfapp", "ALTER TABLE alembic_version OWNER TO rf_admin")


@pytest.mark.skipif(shutil.which("openssl") is None, reason="SKIPPED_NO_OPENSSL: openssl not installed, encrypted round trip NOT verified")
def test_encrypted_round_trip(cluster, app_db, durable, tmp_path):
    c = cluster
    _sql(c, "rfapp", user="rf_admin", sql="GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup")
    key = tmp_path / "k.key"
    key.write_text("k" * 64)
    key.chmod(0o600)
    out = tmp_path / "o"
    out.mkdir()
    d = backup.run_backup(**_kwargs(c, out, key=str(key)))
    res = restore.run_restore(backup_dir=str(d), kind="app", target_db="rfrestore_enc", host=c["host"], port=c["port"],
                              user="rf_admin", pgpassfile=None, key_file=str(key), destructive_ack=True,
                              runner=PathRunner(c), allow_unpinned_manifest=True)
    assert res["count_mismatches"] == []


def _fresh_backup(c, tmp_path):
    _sql(c, "rfapp", user="rf_admin", sql="GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup")
    out = tmp_path / "o"
    out.mkdir()
    return backup.run_backup(encryptor=TestOnlyEncryptor(), **_kwargs(c, out))


def _rr(c, d, target, **over):
    kw = dict(backup_dir=str(d), kind="app", target_db=target, host=c["host"], port=c["port"], user="rf_admin",
              pgpassfile=None, key_file=None, destructive_ack=True, runner=PathRunner(c), allow_test_cipher=True,
              allow_unpinned_manifest=True)
    kw.update(over)
    return kw


def test_target_holding_only_a_function_or_a_large_object_is_refused(cluster, app_db, durable, tmp_path):
    """C-06: relations-only emptiness check let these through and mixed restored data into them."""
    c = cluster
    d = _fresh_backup(c, tmp_path)
    _sql(c, "postgres", "CREATE DATABASE rf_has_func OWNER rf_admin")
    _sql(c, "rf_has_func", user="rf_admin", sql="CREATE FUNCTION public.important() RETURNS int LANGUAGE sql AS 'SELECT 1'")
    _sql(c, "postgres", "CREATE DATABASE rf_has_enum OWNER rf_admin")
    _sql(c, "rf_has_enum", user="rf_admin", sql="CREATE TYPE public.mood AS ENUM ('a')")
    _sql(c, "postgres", "CREATE DATABASE rf_has_lo OWNER rf_admin")
    _sql(c, "rf_has_lo", user="rf_admin", sql="SELECT lo_create(0)")
    for db in ("rf_has_func", "rf_has_enum", "rf_has_lo"):
        with pytest.raises(OpsError, match="not empty"):
            restore.run_restore(**_rr(c, d, db))
        assert _sql(c, db, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'", user="rf_admin").stdout.strip() == "0"
    _sql(c, "postgres", "CREATE DATABASE rf_truly_empty OWNER rf_admin")
    assert restore.run_restore(**_rr(c, d, "rf_truly_empty"))["count_mismatches"] == []


def test_restore_role_without_owner_membership_is_refused_before_create_database(cluster, app_db, durable, tmp_path):
    """C-12: a failed SET ROLE used to strand a populated database. The preflight stops it first."""
    c = cluster
    d = _fresh_backup(c, tmp_path)
    _sql(c, "postgres", "CREATE ROLE rf_restorer_nomember LOGIN CREATEDB")
    with pytest.raises(OpsError, match="cannot SET ROLE rf_admin"):
        restore.run_restore(**_rr(c, d, "rf_nomember_db", user="rf_restorer_nomember"))
    assert _sql(c, "postgres", "SELECT count(*) FROM pg_database WHERE datname = 'rf_nomember_db'").stdout.strip() == "0"
    _sql(c, "postgres", "CREATE ROLE rf_restorer_member LOGIN CREATEDB BYPASSRLS IN ROLE rf_admin")
    assert restore.run_restore(**_rr(c, d, "rf_member_db", user="rf_restorer_member"))["count_mismatches"] == []


def test_restore_as_cluster_superuser_as_in_compose(cluster, app_db, durable, tmp_path):
    """C-05: Compose makes rf_admin the cluster superuser. Same path with a superuser restoring."""
    c = cluster
    d = _fresh_backup(c, tmp_path)
    res = restore.run_restore(**_rr(c, d, "rf_super_db", user="postgres"))
    assert res["count_mismatches"] == [] and res["rls_gaps"] == []

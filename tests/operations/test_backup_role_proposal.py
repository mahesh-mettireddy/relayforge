"""Applies docs/operations/BACKUP_ROLE_PROPOSAL.md to a scratch PostgreSQL after migrations 0001 to 0003 SQL.

SKIPPED_NO_POSTGRES without native binaries (RF_PG_BIN). Proves the proposal only; it does not change any migration
and the audit finding A2 stays OPEN until the backend owner ships a revision and the CI job runs against it.
"""
import pathlib
import subprocess

import pytest
from conftest import ROOT
from test_backup_restore_pg import SQL, _sql, cluster  # noqa: F401  # cluster is a pytest fixture

pytestmark = pytest.mark.pg_integration
ROLE_DIR = ROOT / "docs" / "operations" / "backup_role"
DOC = ROOT / "docs" / "operations" / "BACKUP_ROLE_PROPOSAL.md"


def _base(c, backup_attrs):
    _sql(c, "postgres", "CREATE ROLE rf_admin LOGIN NOSUPERUSER BYPASSRLS CREATEDB; "
         f"CREATE ROLE rf_backup LOGIN NOSUPERUSER {backup_attrs}; "
         "CREATE ROLE rf_api LOGIN; CREATE ROLE rf_worker LOGIN; CREATE ROLE rf_relay LOGIN; CREATE ROLE rf_grader LOGIN")
    _sql(c, "postgres", "CREATE DATABASE rfapp OWNER rf_admin")
    for f in ("0001_tables", "0002_integrity", "0003_rls"):
        _sql(c, "rfapp", user="rf_admin", file=SQL / f"{f}.sql")
    _sql(c, "rfapp", user="rf_admin", sql="""
        CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY);
        REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;
        INSERT INTO tenants (id, slug, display_name, status) VALUES (gen_random_uuid(), 'tenant-aa', 'x', 'ACTIVE'), (gen_random_uuid(), 'tenant-bb', 'x', 'ACTIVE');""")


def _dump(c, extra=()):
    dump_file = pathlib.Path(c["host"]) / "out.dump"
    argv = ["pg_dump", "-h", c["host"], "-p", c["port"], "-U", "rf_backup", "-d", "rfapp", "--format=custom", "-f", str(dump_file), *extra]
    r = subprocess.run(argv, capture_output=True, env=c["env"])  # noqa: S603  # fixed test argv, binaries from the test-selected PostgreSQL bin dir
    r.dump_file = dump_file
    return r


def _teardown(c):
    _sql(c, "postgres", "DROP DATABASE rfapp")
    _sql(c, "postgres", "DROP OWNED BY rf_backup; DROP ROLE rf_backup, rf_admin, rf_api, rf_worker, rf_relay, rf_grader", check=False)


def _tenant_rows_in_dump(c, extra):
    r = _dump(c, extra)
    assert r.returncode == 0, r.stderr.decode()[:300]
    out = subprocess.run([str(pathlib.Path(c["bin"]) / "pg_restore"), "--data-only", "-t", "tenants", "-f", "-", str(r.dump_file)],  # noqa: S603  # fixed argv, test-selected bin dir
                         capture_output=True, env=c["env"])
    assert out.returncode == 0
    lines = out.stdout.decode().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("COPY public.tenants"))
    return len(lines[start + 1:lines.index("\\.", start)])


def test_doc_embeds_the_committed_sql_files():
    text = DOC.read_text()
    for f in ("rf_backup_grants.sql", "rf_backup_rls_policies.sql"):
        assert (ROLE_DIR / f).read_text().strip() in text, f
    assert "A2 stays OPEN" in text


def test_variant_a_bypassrls_role_dumps_with_grants(cluster):  # noqa: F811
    c = cluster
    _base(c, "BYPASSRLS")
    try:
        assert _dump(c).returncode != 0, "baseline: without grants the dump must fail"
        _sql(c, "rfapp", user="rf_admin", file=ROLE_DIR / "rf_backup_grants.sql")
        _sql(c, "rfapp", user="rf_admin", file=ROLE_DIR / "rf_backup_grants.sql")  # idempotent
        assert _tenant_rows_in_dump(c, ()) == 2
        # default privileges: a later table and sequence are readable without a new grant
        _sql(c, "rfapp", user="rf_admin", sql="CREATE TABLE later (id serial PRIMARY KEY)")
        assert _sql(c, "rfapp", "SELECT count(*) FROM later", user="rf_backup").returncode == 0
        assert _sql(c, "rfapp", "SELECT 1 FROM later_id_seq", user="rf_backup").returncode == 0
        assert _sql(c, "rfapp", "SELECT has_table_privilege('rf_backup','tenants','INSERT,UPDATE,DELETE')").stdout.strip() == "f"
    finally:
        _teardown(c)


def test_variant_b_nobypassrls_role_needs_policies_and_enable_row_security(cluster):  # noqa: F811
    c = cluster
    _base(c, "NOBYPASSRLS")
    try:
        _sql(c, "rfapp", user="rf_admin", file=ROLE_DIR / "rf_backup_grants.sql")
        # grants alone are not enough: FORCE RLS hides every row from a role with no policy
        assert _sql(c, "rfapp", "SELECT count(*) FROM tenants", user="rf_backup").stdout.strip() == "0"
        assert _dump(c).returncode != 0
        _sql(c, "rfapp", user="rf_admin", file=ROLE_DIR / "rf_backup_rls_policies.sql")
        _sql(c, "rfapp", user="rf_admin", file=ROLE_DIR / "rf_backup_rls_policies.sql")  # idempotent
        assert _dump(c).returncode != 0, "default pg_dump sets row_security=off and is refused"
        assert _tenant_rows_in_dump(c, ("--enable-row-security",)) == 2
        assert _sql(c, "rfapp", "DELETE FROM tenants", user="rf_backup", check=False).returncode != 0
    finally:
        _teardown(c)

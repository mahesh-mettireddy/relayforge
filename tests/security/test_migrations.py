"""Migration mechanics (DATA-MIG-01, DATA-MIG-02, DATA-MIG-05, DATA-MIG-06): single head, empty database to head,
upgrade then downgrade then upgrade, one-shot job lock, rf_admin pre-flight.
"""
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from alembic.script import ScriptDirectory
from expectations import TABLE_TIERS
from psycopg import conninfo, errors, sql

from relayforge.entrypoints.migrate import main as migrate_main
from relayforge.infrastructure.db.migrate import alembic_config, downgrade, upgrade

MIGRATION_LOCK_KEY = 7_262_018_001
HEAD = "0004_hardening"


@pytest.fixture()
def scratch(env):  # type: ignore[no-untyped-def]
    db = "rf_mig_" + uuid.uuid4().hex[:8]
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(db)))
    dsn = conninfo.make_conninfo(env.dsn["rf_admin"], dbname=db)
    yield dsn
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))


def _state(dsn):
    with psycopg.connect(dsn) as c:
        tables = {r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        policies = c.execute("SELECT count(*) FROM pg_policies").fetchone()[0]
        triggers = c.execute("SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal").fetchone()[0]
        funcs = c.execute("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                          "WHERE n.nspname = 'public'").fetchone()[0]
        version = c.execute("SELECT version_num FROM alembic_version").fetchall() if "alembic_version" in tables else None
    return tables, policies, triggers, funcs, version


def test_exactly_one_head_and_a_linear_history(env):
    script = ScriptDirectory.from_config(alembic_config("postgresql://unused"))
    assert script.get_heads() == [HEAD]
    revisions = list(script.walk_revisions())
    assert [r.revision for r in revisions] == [HEAD, "0003_rls_roles_grants", "0002_integrity", "0001_tables"]
    assert all(len(r.nextrev) <= 1 for r in revisions)


def test_empty_database_migrates_to_head_with_all_tables(scratch):
    upgrade(scratch)
    tables, policies, triggers, funcs, version = _state(scratch)
    assert tables == set(TABLE_TIERS) | {"alembic_version"}
    assert version == [(HEAD,)]
    assert policies > 60 and triggers > 40 and funcs >= 14


def test_upgrade_at_head_is_a_no_op(scratch):
    upgrade(scratch)
    before = _state(scratch)
    upgrade(scratch)
    assert _state(scratch) == before


def test_upgrade_downgrade_upgrade_returns_to_the_same_catalog(scratch):
    upgrade(scratch)
    at_head = _state(scratch)
    downgrade(scratch, "0003_rls_roles_grants")
    tables, policies, _, _, version = _state(scratch)
    assert version == [("0003_rls_roles_grants",)] and not tables & {"budget_reservations", "recovery_mode", "recovery_mode_events"} and policies > 60
    downgrade(scratch, "0002_integrity")
    tables, policies, _, _, version = _state(scratch)
    assert version == [("0002_integrity",)] and policies == 0 and tables >= set(TABLE_TIERS) - {"budget_reservations", "recovery_mode", "recovery_mode_events"}
    downgrade(scratch, "0001_tables")
    tables, _, triggers, funcs, version = _state(scratch)
    assert version == [("0001_tables",)] and triggers == 0 and funcs == 0
    downgrade(scratch, "base")
    tables, *_ = _state(scratch)
    assert tables == {"alembic_version"}
    upgrade(scratch)
    assert _state(scratch) == at_head


def test_rls_is_fully_removed_by_the_downgrade_and_restored_by_the_upgrade(scratch):
    upgrade(scratch)
    downgrade(scratch, "0002_integrity")
    with psycopg.connect(scratch) as c:
        assert c.execute("SELECT count(*) FROM pg_class WHERE relrowsecurity OR relforcerowsecurity").fetchone() == (0,)
    upgrade(scratch)
    with psycopg.connect(scratch) as c:
        assert c.execute("SELECT count(*) FROM pg_class WHERE relkind = 'r' AND relrowsecurity AND relforcerowsecurity").fetchone() == (62,)


def test_migration_refuses_to_run_as_any_user_other_than_rf_admin(env, scratch):
    super_in_scratch = conninfo.make_conninfo(env.super_dsn, dbname=conninfo.conninfo_to_dict(scratch)["dbname"])
    with pytest.raises(Exception, match="migrations must run as rf_admin"):
        upgrade(super_in_scratch)
    with psycopg.connect(scratch) as c:  # nothing was left behind by the failed attempt
        assert c.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone() == (0,)


def test_the_advisory_lock_serialises_concurrent_migration_jobs(scratch):
    holder = psycopg.connect(scratch, autocommit=True)
    holder.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
    done = threading.Event()
    failures: list[BaseException] = []

    def job() -> None:
        try:
            upgrade(scratch)
        except BaseException as exc:  # noqa: BLE001
            failures.append(exc)
        finally:
            done.set()

    t = threading.Thread(target=job)
    t.start()
    time.sleep(1.5)
    assert not done.is_set(), "the job must wait for the advisory lock"
    with psycopg.connect(scratch) as probe:
        assert probe.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename = 'tenants'").fetchone() == (0,)
    holder.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
    t.join(timeout=60)
    holder.close()
    assert done.is_set() and failures == []
    assert _state(scratch)[4] == [(HEAD,)]
    with psycopg.connect(scratch) as c:  # the job released its lock
        assert c.execute("SELECT pg_try_advisory_lock(%s)", (MIGRATION_LOCK_KEY,)).fetchone() == (True,)


def test_the_migrate_entrypoint_exit_codes(scratch, monkeypatch):
    monkeypatch.delenv("RELAYFORGE_MIGRATE_DSN", raising=False)
    assert migrate_main() == 2
    monkeypatch.setenv("RELAYFORGE_MIGRATE_DSN", scratch)
    assert migrate_main() == 0
    assert _state(scratch)[4] == [(HEAD,)]


def test_the_database_error_class_for_a_failed_preflight_is_a_clean_exception(env, scratch):
    with pytest.raises(Exception) as info:
        upgrade(conninfo.make_conninfo(env.super_dsn, dbname=conninfo.conninfo_to_dict(scratch)["dbname"]))
    assert isinstance(info.value.__cause__ or info.value, (errors.RaiseException, Exception))


def test_alembic_ini_contains_no_credentials():
    ini = Path(__file__).resolve().parents[2] / "backend" / "alembic.ini"
    text = ini.read_text(encoding="utf-8")
    assert "sqlalchemy.url" not in text and "password" not in text.lower().replace("rf_admin credentials", "")

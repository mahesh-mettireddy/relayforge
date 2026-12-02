"""The retention entrypoint end to end on the production schema (TASK-46)."""

import json

import psycopg
from dbseed import ins, u
from helpers import add_artifact, admin_exec, bare_tenant, scalar

from relayforge.entrypoints import retention as entry


def test_missing_configuration_is_an_explicit_error(monkeypatch, capsys):
    monkeypatch.delenv("RELAYFORGE_RETENTION_ADMIN_DSN", raising=False)
    monkeypatch.delenv("RELAYFORGE_RETENTION_WORKER_DSN", raising=False)
    assert entry.main([]) == 2
    assert "must be set" in capsys.readouterr().err


def test_scheduled_purge_and_export_run_from_the_entrypoint(env, monkeypatch):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        tenant = bare_tenant(c)
        ins(c, "workspace_settings", tenant_id=tenant, max_concurrent_runs=5, retention_days={"ret:operational": 30})
        c.commit()
    # a principal is needed for the export request, and a run with old events for the purge
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        principal = u()
        ins(c, "principals", tenant_id=tenant, id=principal, issuer="https://idp.test", subject=f"s-{principal}",
            kind="HUMAN", status="ACTIVE")
        c.commit()
    monkeypatch.setenv("RELAYFORGE_RETENTION_ADMIN_DSN", env.dsn["rf_admin"])
    monkeypatch.setenv("RELAYFORGE_RETENTION_WORKER_DSN", env.dsn["rf_worker"])
    export_id = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at) "
               "VALUES (%s, %s, %s, %s, 'REQUESTED', now() + interval '1 day')",
               (tenant, export_id, principal, json.dumps({})))

    # the shared seed holds retention jobs with placeholder criteria. They are not part of this scenario
    admin_exec(env.dsn["rf_admin"], "UPDATE retention_jobs SET state = 'VERIFIED' WHERE tenant_id <> %s", (tenant,))
    assert entry.main([]) == 0
    jobs = admin_exec(env.dsn["rf_admin"], "SELECT target_type, state FROM retention_jobs WHERE tenant_id = %s ORDER BY 1",
                      (tenant,))
    assert jobs == [("artifacts", "VERIFIED"), ("idempotency_keys", "VERIFIED"), ("outbox", "VERIFIED"),
                    ("run_events", "VERIFIED"), ("tenant_events", "VERIFIED")], (
        "no ret:audit duration is configured, so audit rows are never purged by default")
    assert scalar(env.dsn["rf_admin"], "SELECT state FROM audit_exports WHERE tenant_id = %s AND id = %s",
                  (tenant, export_id)) == "READY"
    before = scalar(env.dsn["rf_admin"], "SELECT count(*) FROM retention_jobs WHERE tenant_id = %s", (tenant,))
    assert entry.main([]) == 0, "a second run the same day schedules nothing new"
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM retention_jobs WHERE tenant_id = %s", (tenant,)) == before


def test_erase_subcommand_needs_a_ready_export_then_ends_partial_and_says_what_it_did_not_erase(env, fresh, monkeypatch, caplog):
    monkeypatch.setenv("RELAYFORGE_RETENTION_ADMIN_DSN", env.dsn["rf_admin"])
    monkeypatch.setenv("RELAYFORGE_RETENTION_WORKER_DSN", env.dsn["rf_worker"])
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        aid = add_artifact(c, fresh, expires_at=None)
        c.commit()
    export_id = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at) "
               "VALUES (%s, %s, %s, '{}', 'REQUESTED', now() + interval '1 day')", (fresh.tenant, export_id, fresh.maker))
    assert entry.main(["erase", str(fresh.tenant), str(export_id)]) == 1  # no READY export: nothing happens
    assert scalar(env.dsn["rf_admin"], "SELECT status FROM tenants WHERE id = %s", (fresh.tenant,)) == "ACTIVE"
    assert scalar(env.dsn["rf_admin"], "SELECT state FROM artifacts WHERE tenant_id = %s AND id = %s",
                  (fresh.tenant, aid)) == "ACTIVE"
    admin_exec(env.dsn["rf_admin"], "UPDATE audit_exports SET state = 'READY' WHERE tenant_id = %s AND id = %s",
               (fresh.tenant, export_id))
    with caplog.at_level("INFO", logger="relayforge.retention"):
        assert entry.main(["erase", str(fresh.tenant), str(export_id)]) == 3  # PARTIAL, never 0
    assert scalar(env.dsn["rf_admin"], "SELECT status FROM tenants WHERE id = %s", (fresh.tenant,)) == "DELETING"
    assert scalar(env.dsn["rf_admin"], "SELECT state FROM artifacts WHERE tenant_id = %s AND id = %s",
                  (fresh.tenant, aid)) == "DELETED"
    text = caplog.text
    assert "state=PARTIAL" in text and "NOT covered store=temporal_history" in text and "NOT covered store=backups" in text
    assert "NOT erased table=audit_events" in text
    assert entry.main(["erase", "not-a-uuid", "x"]) == 1
    assert entry.main(["erase"]) == 2


def test_the_entrypoint_warns_for_every_tenant_class_without_a_duration(env, monkeypatch, caplog):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        tenant = bare_tenant(c)
        ins(c, "workspace_settings", tenant_id=tenant, max_concurrent_runs=5, retention_days={"ret:operational": 30})
        c.commit()
    monkeypatch.setenv("RELAYFORGE_RETENTION_ADMIN_DSN", env.dsn["rf_admin"])
    monkeypatch.setenv("RELAYFORGE_RETENTION_WORKER_DSN", env.dsn["rf_worker"])
    admin_exec(env.dsn["rf_admin"], "UPDATE retention_jobs SET state = 'VERIFIED' WHERE tenant_id <> %s", (tenant,))
    with caplog.at_level("WARNING", logger="relayforge.retention"):
        entry.main([])
    line = [r.getMessage() for r in caplog.records if f"tenant={tenant}" in r.getMessage() and "not configured" in r.getMessage()]
    assert line and "ret:audit,ret:ephemeral" in line[0] and "ret:operational" not in line[0]

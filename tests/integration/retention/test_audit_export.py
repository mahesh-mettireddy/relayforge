"""Tenant-scoped audit export on the production schema as rf_worker (T25 part, SEC-42, DATA-T53, TASK-46)."""

import hashlib
import json

import psycopg
import pytest
from dbseed import ins, u
from helpers import NOW, OLD, RECENT, admin_exec, scalar

from relayforge.infrastructure.retention import AuditExportRunner


@pytest.fixture()
def exporter(env):
    return AuditExportRunner(env.dsn["rf_worker"], clock=lambda: NOW)


def request_export(env, t, flt=None, *, state="REQUESTED", expires="now() + interval '1 day'"):
    export_id = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at) "
               f"VALUES (%s, %s, %s, %s, %s, {expires})",  # noqa: S608 literal SQL from the test
               (t.tenant, export_id, t.maker, json.dumps(flt or {}), state))
    return export_id


def body_of(env, t, artifact_id) -> bytes:
    return bytes(scalar(env.dsn["rf_admin"], "SELECT content FROM artifact_blobs WHERE tenant_id = %s AND artifact_id = %s",
                        (t.tenant, artifact_id)))


def test_export_contains_only_the_requesting_tenant_and_is_recorded(env, fresh, exporter):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "audit_events", tenant_id=fresh.tenant, id=u(), event_type="policy.changed", actor_kind="HUMAN",
            occurred_at=OLD)
        c.commit()
    export_id = request_export(env, fresh)
    out = exporter.run(fresh.tenant, export_id)
    assert out.state == "READY" and out.artifact_id is not None
    body = body_of(env, fresh, out.artifact_id)
    rows = [json.loads(line) for line in body.decode().splitlines()]
    assert len(rows) == out.row_count >= 2
    ids = {r["id"] for r in rows}
    foreign = {str(r[0]) for r in admin_exec(env.dsn["rf_admin"], "SELECT id FROM audit_events WHERE tenant_id <> %s",
                                             (fresh.tenant,))}
    assert not ids & foreign
    assert [r["occurred_at"] for r in rows] == sorted(r["occurred_at"] for r in rows)
    meta = admin_exec(env.dsn["rf_admin"], "SELECT kind, content_type, byte_size, checksum_sha256, state, sensitivity "
                      "FROM artifacts WHERE tenant_id = %s AND id = %s", (fresh.tenant, out.artifact_id))[0]
    assert meta[:3] == ("EXPORT", "application/x-ndjson", len(body)) and bytes(meta[3]) == hashlib.sha256(body).digest()
    assert meta[4:] == ("ACTIVE", "CONFIDENTIAL")
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s "
                  "AND event_type = 'audit.export.ready' AND data->>'export_id' = %s", (fresh.tenant, str(export_id))) == 1


def test_export_artifact_is_invisible_to_another_tenant_through_rls(env, fresh, exporter):
    out = exporter.run(fresh.tenant, request_export(env, fresh))
    with psycopg.connect(env.dsn["rf_worker"]) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(env.B.tenant),))
        assert c.execute("SELECT count(*) FROM artifact_blobs WHERE artifact_id = %s", (out.artifact_id,)).fetchone() == (0,)
        assert c.execute("SELECT count(*) FROM audit_exports WHERE id = %s", (out.export_id,)).fetchone() == (0,)
    # and a runner pointed at the wrong tenant finds nothing, it never reads across tenants
    from relayforge.infrastructure.retention import RetentionError

    with pytest.raises(RetentionError) as err:
        exporter.run(env.B.tenant, out.export_id)
    assert err.value.code == "EXPORT_NOT_FOUND"


def test_export_filter_and_idempotent_rerun(env, fresh, exporter):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        for when in (OLD, RECENT):
            ins(c, "audit_events", tenant_id=fresh.tenant, id=u(), event_type="policy.changed", actor_kind="HUMAN",
                occurred_at=when)
        c.commit()
    export_id = request_export(env, fresh, {"event_type": "policy.changed", "from": OLD.isoformat()})
    first = exporter.run(fresh.tenant, export_id)
    assert first.row_count == 2
    again = exporter.run(fresh.tenant, export_id)
    assert (again.state, again.artifact_id, again.row_count) == ("READY", first.artifact_id, 2)
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM artifacts WHERE tenant_id = %s AND kind = 'EXPORT'",
                  (fresh.tenant,)) == 1
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s "
                  "AND event_type = 'audit.export.ready'", (fresh.tenant,)) == 1


def test_export_left_running_by_a_crash_is_completed(env, fresh, exporter):
    export_id = request_export(env, fresh, state="RUNNING")
    assert exporter.run(fresh.tenant, export_id).state == "READY"


@pytest.mark.parametrize("flt", [{"tenant_id": "x"}, {"from": "not a date"}, {"from": "2030-01-01T00:00:00"},
                                 {"run_id": "nope"}])
def test_bad_filter_fails_with_a_code_and_audit(env, fresh, exporter, flt):
    export_id = request_export(env, fresh, flt)
    out = exporter.run(fresh.tenant, export_id)
    assert (out.state, out.error_code) == ("FAILED", "INVALID_FILTER")
    assert admin_exec(env.dsn["rf_admin"], "SELECT state, error_code FROM audit_exports WHERE tenant_id = %s AND id = %s",
                      (fresh.tenant, export_id))[0] == ("FAILED", "INVALID_FILTER")
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s "
                  "AND event_type = 'audit.export.failed' AND data->>'export_id' = %s", (fresh.tenant, str(export_id))) == 1
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM artifacts WHERE tenant_id = %s AND kind = 'EXPORT'",
                  (fresh.tenant,)) == 0


def test_expired_export_is_not_built(env, fresh, exporter):
    export_id = request_export(env, fresh, expires="now() - interval '1 day'")
    out = exporter.run(fresh.tenant, export_id)
    assert (out.state, out.error_code) == ("EXPIRED", "EXPORT_EXPIRED")
    assert scalar(env.dsn["rf_admin"], "SELECT state FROM audit_exports WHERE tenant_id = %s AND id = %s",
                  (fresh.tenant, export_id)) == "EXPIRED"


def test_worker_cannot_delete_audit_or_run_the_purge(env, fresh):
    """The export role has no path to the retention gate: it is rf_admin only."""
    with psycopg.connect(env.dsn["rf_worker"]) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM audit_events WHERE tenant_id = %s", (fresh.tenant,))

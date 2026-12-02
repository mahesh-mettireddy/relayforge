"""T06 / A2-01 / DATA-RLS-04 / DATA-RLS-09: the relay role cannot reach tenant business data.

rf_relay sees the outbox across tenants (IDs, kinds and state), the security-barrier view of command status, and
tenant-scoped command and reconciliation delivery columns. Everything else is a permission error.
"""
import uuid

import pytest
from dbutil import execute, q
from expectations import TABLE_TIERS
from psycopg import errors

RELAY_VISIBLE = {"outbox", "commands", "reconciliations", "relay_command_status", "alembic_version"}
BUSINESS_TABLES = sorted(set(TABLE_TIERS) - RELAY_VISIBLE)


@pytest.mark.parametrize("table", BUSINESS_TABLES)
def test_relay_has_no_privilege_on_any_other_table(env, table):
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn["rf_relay"], f"SELECT count(*) FROM {table}")
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn["rf_relay"], f"SELECT count(*) FROM {table}", tenant=env.A.tenant)


def test_relay_cannot_read_goal_arguments_or_payloads(env):
    for stmt in ("SELECT goal FROM runs", "SELECT arguments FROM action_proposals", "SELECT payload FROM commands",
                 "SELECT reason FROM reconciliations", "SELECT * FROM commands", "SELECT * FROM outbox"):
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn["rf_relay"], stmt, tenant=env.A.tenant)


def test_relay_sees_outbox_across_tenants_with_the_granted_columns_only(env):
    rows = q(env.dsn["rf_relay"], "SELECT DISTINCT tenant_id FROM outbox")
    assert {env.A.tenant, env.B.tenant} <= {r[0] for r in rows}
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn["rf_relay"], "SELECT created_at FROM outbox")


def test_relay_command_access_is_tenant_scoped_and_column_limited(env):
    assert q(env.dsn["rf_relay"], "SELECT count(*) FROM commands")[0][0] == 0  # tenant unset: zero rows
    rows = q(env.dsn["rf_relay"], "SELECT DISTINCT tenant_id FROM commands", tenant=env.A.tenant)
    assert {r[0] for r in rows} == {env.A.tenant}
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn["rf_relay"], "SELECT payload FROM commands", tenant=env.A.tenant)


def test_relay_status_view_exposes_ids_and_state_only(env):
    rows = q(env.dsn["rf_relay"], "SELECT tenant_id, run_id, command_id, state FROM relay_command_status")
    assert {env.A.tenant, env.B.tenant} <= {r[0] for r in rows}
    with pytest.raises(errors.UndefinedColumn):
        q(env.dsn["rf_relay"], "SELECT payload FROM relay_command_status")
    for role in ("rf_api", "rf_worker", "rf_grader"):
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "SELECT * FROM relay_command_status")


def test_relay_sees_no_other_tenant_row_when_a_tenant_is_set(env):
    # with tenant A set, only the two documented id-level exceptions show tenant B
    for table, col in (("commands", "tenant_id"), ("reconciliations", "tenant_id")):
        assert {r[0] for r in q(env.dsn["rf_relay"], f"SELECT DISTINCT {col} FROM {table}", tenant=env.A.tenant)} == {env.A.tenant}
    assert {env.A.tenant, env.B.tenant} <= {r[0] for r in q(env.dsn["rf_relay"], "SELECT DISTINCT tenant_id FROM outbox", tenant=env.A.tenant)}


def test_relay_can_only_move_a_command_persisted_to_delivered(env):
    run = env.A
    with pytest.raises(errors.InsufficientPrivilege):  # trigger: the relay may not resolve a command
        execute(env.dsn["rf_relay"], "UPDATE commands SET state = 'APPLIED' WHERE true", tenant=run.tenant)
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "UPDATE commands SET state = 'REJECTED' WHERE true", tenant=run.tenant)
    assert q(env.dsn["rf_admin"], "SELECT state FROM commands WHERE tenant_id = %s", params=(run.tenant,))[0][0] == "PERSISTED"
    assert execute(env.dsn["rf_relay"], "UPDATE commands SET state = 'DELIVERED', delivered_at = now() WHERE true",
                   tenant=run.tenant) == 1
    assert q(env.dsn["rf_admin"], "SELECT state FROM commands WHERE tenant_id = %s", params=(run.tenant,))[0][0] == "DELIVERED"
    with pytest.raises((errors.CheckViolation, errors.InsufficientPrivilege)):
        execute(env.dsn["rf_relay"], "UPDATE commands SET state = 'PERSISTED' WHERE true", tenant=run.tenant)
    with pytest.raises(errors.InsufficientPrivilege):  # DELIVERED to APPLIED is the worker's transition
        execute(env.dsn["rf_relay"], "UPDATE commands SET state = 'APPLIED' WHERE true", tenant=run.tenant)
    # tenant B's command is untouched by an update made in tenant A's context
    assert q(env.dsn["rf_admin"], "SELECT state FROM commands WHERE tenant_id = %s", params=(env.B.tenant,))[0][0] == "PERSISTED"


def test_relay_cannot_change_other_command_columns_or_tenant(env):
    for stmt in ("UPDATE commands SET payload = '{}'", "UPDATE commands SET tenant_id = tenant_id",
                 "UPDATE commands SET resolved_at = now()", "UPDATE commands SET reject_reason_code = 'X'"):
        with pytest.raises(errors.InsufficientPrivilege):
            execute(env.dsn["rf_relay"], stmt, tenant=env.B.tenant)


def test_relay_delivers_outbox_rows_across_tenants_but_cannot_change_their_tenant(env):
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "UPDATE outbox SET tenant_id = %s", params=(env.B.tenant,))
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "UPDATE outbox SET payload = '{}'")
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "UPDATE outbox SET workflow_id = 'rf-run-other'")
    claimed = execute(
        env.dsn["rf_relay"],
        "UPDATE outbox SET state = 'CLAIMED', lease_owner = 'relay-1', lease_expires_at = now() + interval '1 minute', "
        "claim_generation = claim_generation + 1, attempt = attempt + 1 WHERE id = %s",
        params=(env.B.outbox,),
    )
    assert claimed == 1  # cross-tenant claim by the documented policy, no tenant setting needed
    assert q(env.dsn["rf_admin"], "SELECT state, claim_generation FROM outbox WHERE id = %s", params=(env.B.outbox,)) == [("CLAIMED", 1)]
    assert execute(env.dsn["rf_relay"], "UPDATE outbox SET state = 'DELIVERED', delivered_at = now(), lease_owner = NULL, "
                                        "lease_expires_at = NULL WHERE id = %s", params=(env.B.outbox,)) == 1


def test_relay_cannot_insert_or_delete_outbox_rows(env):
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "INSERT INTO outbox (tenant_id, id, kind, workflow_id, state) VALUES (%s, %s, 'START_RUN', 'w', 'PENDING')",
                params=(env.A.tenant, uuid.uuid4()))
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "DELETE FROM outbox")


def test_relay_reconciliation_delivery_is_tenant_scoped_forward_only_and_state_only(env):
    assert q(env.dsn["rf_relay"], "SELECT count(*) FROM reconciliations")[0][0] == 0  # tenant unset
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "UPDATE reconciliations SET state = 'APPLIED'", tenant=env.A.tenant)
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_relay"], "UPDATE reconciliations SET reason = 'x'", tenant=env.A.tenant)
    assert execute(env.dsn["rf_relay"], "UPDATE reconciliations SET state = 'DELIVERED'", tenant=env.A.tenant) == 1
    assert q(env.dsn["rf_admin"], "SELECT state FROM reconciliations WHERE tenant_id = %s", params=(env.B.tenant,))[0][0] == "PERSISTED"


def test_the_worker_sweep_reads_only_ids_and_due_times_across_tenants(env):
    rows = q(env.dsn["rf_worker"], "SELECT DISTINCT tenant_id FROM reconcile_queue")
    assert {env.A.tenant, env.B.tenant} <= {r[0] for r in rows}
    # discovery is read-only across tenants: writes stay under the standard tenant policy
    assert execute(env.dsn["rf_worker"], "UPDATE reconcile_queue SET attempts = attempts + 1") == 0
    assert execute(env.dsn["rf_worker"], "UPDATE reconcile_queue SET attempts = attempts + 1", tenant=env.A.tenant) == 1
    # one tenant Tx per queue row: with tenant A set, a read of tenant A's real state works and tenant B's does not
    assert q(env.dsn["rf_worker"], "SELECT count(*) FROM runs WHERE id = %s", tenant=env.A.tenant, params=(env.B.run,)) == [(0,)]


def test_other_roles_cannot_use_the_cross_tenant_policies(env):
    assert q(env.dsn["rf_worker"], "SELECT count(*) FROM outbox")[0][0] == 0  # worker has the tenant policy only
    for role in ("rf_api", "rf_grader"):
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "SELECT count(*) FROM reconcile_queue")

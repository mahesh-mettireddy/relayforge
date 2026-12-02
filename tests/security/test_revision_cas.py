"""Revision columns and compare-and-set (DATA-GEN-07, DATA-CAS-01..06) on the production schema, as the service roles."""
import threading
import uuid

import psycopg
import pytest
from dbutil import execute, q
from psycopg import errors

from relayforge.infrastructure.db.tenant_context import RevisionConflict, compare_and_set, tenant_transaction


def _rev(env, table, tenant, row_id, col="revision"):
    return q(env.dsn["rf_admin"], f"SELECT {col} FROM {table} WHERE tenant_id = %s AND id = %s", params=(tenant, row_id))[0][0]


def test_mutable_tables_have_a_revision_of_at_least_one_and_immutable_ones_have_none(env):
    rows = q(env.dsn["rf_admin"], "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' "
                                  "AND column_name = 'revision' ORDER BY table_name")
    with_revision = {r[0] for r in rows}
    assert {"tenants", "principals", "memberships", "grants", "workspace_settings", "connector_instances", "contracts",
            "contract_revisions", "entities", "steps", "action_proposals", "action_intents", "action_attempts",
            "resource_reservations", "approvals", "eval_runs", "activations", "run_clarifications", "feedback",
            "retention_jobs", "audit_exports", "run_budgets"} <= with_revision
    assert "runs" not in with_revision  # runs uses control_revision (DATA-T24, D-A20)
    for immutable in ("capabilities", "plan_revisions", "run_events", "audit_events", "approval_decisions", "receipts",
                      "artifact_blobs", "model_profiles"):
        assert immutable not in with_revision
    with pytest.raises(errors.CheckViolation):
        execute(env.dsn["rf_worker"], "UPDATE approvals SET revision = 0", tenant=env.A.tenant)
    with pytest.raises(errors.CheckViolation):
        execute(env.dsn["rf_worker"], "UPDATE runs SET control_revision = 0", tenant=env.A.tenant)


def test_generic_cas_succeeds_once_and_conflicts_on_a_stale_revision(env):
    with psycopg.connect(env.dsn["rf_worker"]) as c:
        with tenant_transaction(c, env.A.tenant):
            before = compare_and_set(c, "approvals", env.A.tenant, env.A.approval, 1, {"reason_code": "DEPENDENCY_CHANGED"})
        assert before == 2
        with pytest.raises(RevisionConflict):
            with tenant_transaction(c, env.A.tenant):
                compare_and_set(c, "approvals", env.A.tenant, env.A.approval, 1, {"reason_code": "STALE"})
        with tenant_transaction(c, env.A.tenant):
            assert compare_and_set(c, "approvals", env.A.tenant, env.A.approval, 2, {"reason_code": "OK"}) == 3
    assert _rev(env, "approvals", env.A.tenant, env.A.approval) == 3
    assert _rev(env, "approvals", env.A.tenant, env.A.approval, "reason_code") == "OK"


def test_cas_cannot_touch_another_tenants_row_even_with_the_right_revision(env):
    with psycopg.connect(env.dsn["rf_worker"]) as c:
        with pytest.raises(RevisionConflict):
            with tenant_transaction(c, env.A.tenant):
                compare_and_set(c, "approvals", env.A.tenant, env.B.approval, _rev(env, "approvals", env.B.tenant, env.B.approval),
                                {"reason_code": "X"})
        with pytest.raises(RevisionConflict):  # the tenant column in the WHERE matches A, the RLS context is B
            with tenant_transaction(c, env.B.tenant):
                compare_and_set(c, "approvals", env.A.tenant, env.A.approval, 3, {"reason_code": "X"})


def test_cas_helper_refuses_autocommit_and_bad_identifiers(env):
    from relayforge.infrastructure.db.tenant_context import TenantContextError

    with psycopg.connect(env.dsn["rf_worker"], autocommit=True) as c:
        with pytest.raises(TenantContextError):
            compare_and_set(c, "approvals", env.A.tenant, env.A.approval, 1, {"reason_code": "X"})
    with psycopg.connect(env.dsn["rf_worker"]) as c, tenant_transaction(c, env.A.tenant):
        with pytest.raises(errors.UndefinedTable):  # the table name is an identifier, so injection does not parse as SQL
            compare_and_set(c, 'approvals"; DROP TABLE runs; --', env.A.tenant, env.A.approval, 1, {"reason_code": "X"})


def test_exactly_one_of_many_concurrent_cas_writers_wins(env):
    start = _rev(env, "approvals", env.A.tenant, env.A.approval)
    winners: list[int] = []
    losers: list[int] = []
    barrier = threading.Barrier(8)

    def writer(n: int) -> None:
        with psycopg.connect(env.dsn["rf_worker"]) as c:
            barrier.wait()
            try:
                with tenant_transaction(c, env.A.tenant):
                    compare_and_set(c, "approvals", env.A.tenant, env.A.approval, start, {"reason_code": f"W{n}"})
                winners.append(n)
            except RevisionConflict:
                losers.append(n)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 1 and len(losers) == 7
    assert _rev(env, "approvals", env.A.tenant, env.A.approval) == start + 1


def test_run_control_revision_cas_as_the_worker(env):
    stmt = "UPDATE runs SET control_revision = control_revision + 1, updated_at = now() WHERE id = %s AND control_revision = %s"
    current = _rev(env, "runs", env.A.tenant, env.A.run, "control_revision")
    assert execute(env.dsn["rf_worker"], stmt, tenant=env.A.tenant, params=(env.A.run, current)) == 1
    assert execute(env.dsn["rf_worker"], stmt, tenant=env.A.tenant, params=(env.A.run, current)) == 0  # stale
    assert execute(env.dsn["rf_worker"], stmt, tenant=env.B.tenant, params=(env.A.run, current + 1)) == 0  # wrong tenant context


def test_api_command_acceptance_does_not_change_control_revision(env):
    """DATA-CAS-04: accepting a command writes command_seq_next and last_event_sequence, never control_revision."""
    before = _rev(env, "runs", env.A.tenant, env.A.run, "control_revision")
    assert execute(env.dsn["rf_api"], "UPDATE runs SET command_seq_next = command_seq_next + 1, last_event_sequence = "
                   "last_event_sequence + 1, pause_requested = true, updated_at = now() WHERE id = %s",
                   tenant=env.A.tenant, params=(env.A.run,)) == 1
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_api"], "UPDATE runs SET control_revision = control_revision + 1 WHERE id = %s",
                tenant=env.A.tenant, params=(env.A.run,))
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_api"], "UPDATE runs SET status = 'PAUSED' WHERE id = %s", tenant=env.A.tenant, params=(env.A.run,))
    assert _rev(env, "runs", env.A.tenant, env.A.run, "control_revision") == before


def test_commands_that_need_a_revision_require_expected_control_revision(env):
    base = ("INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, request_hash, requested_by"
            "{extra}) VALUES (%s, %s, %s, %s, %s, %s, 'PERSISTED', %s, %s{val})")
    args = (env.A.tenant, uuid.uuid4(), env.A.run, uuid.uuid4(), 90, "REVISE_GOAL", b"\x00" * 32, env.A.maker)
    with pytest.raises(errors.CheckViolation):
        q(env.dsn["rf_api"], base.format(extra="", val=""), tenant=env.A.tenant, params=args)
    ok = (env.A.tenant, uuid.uuid4(), env.A.run, uuid.uuid4(), 91, "REVISE_GOAL", b"\x00" * 32, env.A.maker, 1)
    q(env.dsn["rf_api"], base.format(extra=", expected_control_revision", val=", %s"), tenant=env.A.tenant, params=ok)
    pause = (env.A.tenant, uuid.uuid4(), env.A.run, uuid.uuid4(), 92, "PAUSE", b"\x00" * 32, env.A.maker)
    q(env.dsn["rf_api"], base.format(extra="", val=""), tenant=env.A.tenant, params=pause)  # PAUSE does not need one


def test_duplicate_command_id_and_sequence_are_rejected(env):
    row = q(env.dsn["rf_admin"], "SELECT command_id, command_seq FROM commands WHERE tenant_id = %s AND command_seq = 91",
            params=(env.A.tenant,))[0]
    stmt = ("INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, request_hash, requested_by) "
            "VALUES (%s, %s, %s, %s, %s, 'PAUSE', 'PERSISTED', %s, %s)")
    with pytest.raises(errors.UniqueViolation):  # command_id is the DB-level dedupe key
        q(env.dsn["rf_api"], stmt, tenant=env.A.tenant,
          params=(env.A.tenant, uuid.uuid4(), env.A.run, row[0], 93, b"\x00" * 32, env.A.maker))
    with pytest.raises(errors.UniqueViolation):
        q(env.dsn["rf_api"], stmt, tenant=env.A.tenant,
          params=(env.A.tenant, uuid.uuid4(), env.A.run, uuid.uuid4(), row[1], b"\x00" * 32, env.A.maker))


def test_run_event_sequence_is_gapless_under_concurrent_writers(env):
    """DATA-CAS-04: the sequence comes from an UPDATE on the run row, so commits happen in sequence order without gaps."""
    run = env.A.run
    base = _rev(env, "runs", env.A.tenant, run, "last_event_sequence")
    n_threads, per_thread = 6, 10

    def writer() -> None:
        with psycopg.connect(env.dsn["rf_worker"]) as c:
            for _ in range(per_thread):
                with tenant_transaction(c, env.A.tenant):
                    seq = c.execute("UPDATE runs SET last_event_sequence = last_event_sequence + 1, updated_at = now() "
                                    "WHERE id = %s RETURNING last_event_sequence", (run,)).fetchone()[0]
                    c.execute("INSERT INTO run_events (tenant_id, run_id, sequence, event_id, type, control_revision) "
                              "VALUES (%s, %s, %s, %s, 'test.event', 1)", (env.A.tenant, run, seq, uuid.uuid4()))

    # the seeded run has an event at sequence 1 but last_event_sequence 0: align the counter first (admin, test setup)
    execute(env.dsn["rf_admin"], "UPDATE runs SET last_event_sequence = (SELECT max(sequence) FROM run_events WHERE tenant_id = %s "
                                 "AND run_id = %s) WHERE tenant_id = %s AND id = %s", params=(env.A.tenant, run, env.A.tenant, run))
    base = _rev(env, "runs", env.A.tenant, run, "last_event_sequence")
    threads = [threading.Thread(target=writer) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    seqs = [r[0] for r in q(env.dsn["rf_admin"], "SELECT sequence FROM run_events WHERE tenant_id = %s AND run_id = %s ORDER BY sequence",
                            params=(env.A.tenant, run))]
    assert seqs == list(range(1, base + n_threads * per_thread + 1))
    assert _rev(env, "runs", env.A.tenant, run, "last_event_sequence") == base + n_threads * per_thread


def test_a_rolled_back_transaction_does_not_consume_an_event_sequence(env):
    before = _rev(env, "runs", env.A.tenant, env.A.run, "last_event_sequence")
    with psycopg.connect(env.dsn["rf_worker"]) as c:
        with pytest.raises(RuntimeError):
            with tenant_transaction(c, env.A.tenant):
                c.execute("UPDATE runs SET last_event_sequence = last_event_sequence + 1 WHERE id = %s", (env.A.run,))
                raise RuntimeError("abort")
    assert _rev(env, "runs", env.A.tenant, env.A.run, "last_event_sequence") == before


def test_tenant_event_sequence_comes_from_the_tenant_row(env):
    def emit(c: psycopg.Connection) -> int:
        seq = c.execute("UPDATE tenants SET last_event_sequence = last_event_sequence + 1, updated_at = now() "
                        "WHERE id = %s RETURNING last_event_sequence", (env.B.tenant,)).fetchone()[0]
        c.execute("INSERT INTO tenant_events (tenant_id, sequence, event_id, type, subject_type, subject_id) "
                  "VALUES (%s, %s, %s, 'connector.health_changed', 'CONNECTOR_REVISION', %s)",
                  (env.B.tenant, seq, uuid.uuid4(), env.B.connector_rev))
        return int(seq)

    execute(env.dsn["rf_admin"], "UPDATE tenants SET last_event_sequence = 1 WHERE id = %s", params=(env.B.tenant,))
    got: list[int] = []
    lock = threading.Lock()

    def writer() -> None:
        with psycopg.connect(env.dsn["rf_api"]) as c:
            for _ in range(5):
                with tenant_transaction(c, env.B.tenant):
                    s = emit(c)
                with lock:
                    got.append(s)

    threads = [threading.Thread(target=writer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == list(range(2, 22))
    rows = q(env.dsn["rf_admin"], "SELECT sequence FROM tenant_events WHERE tenant_id = %s ORDER BY sequence", params=(env.B.tenant,))
    assert [r[0] for r in rows] == list(range(1, 22))


def test_revocation_epoch_bump_is_allowed_to_api_and_worker_only_on_their_columns(env):
    for role in ("rf_api", "rf_worker"):
        assert execute(env.dsn[role], "UPDATE tenants SET revocation_epoch = revocation_epoch + 1, updated_at = now() WHERE id = %s",
                       tenant=env.A.tenant, params=(env.A.tenant,)) == 1
        with pytest.raises(errors.InsufficientPrivilege):
            execute(env.dsn[role], "UPDATE tenants SET status = 'SUSPENDED' WHERE id = %s", tenant=env.A.tenant, params=(env.A.tenant,))
        with pytest.raises(errors.InsufficientPrivilege):
            execute(env.dsn[role], "UPDATE tenants SET slug = 'hijack-slug' WHERE id = %s", tenant=env.A.tenant, params=(env.A.tenant,))


def test_entity_update_cas_inserts_the_next_revision_in_one_transaction(env):
    """DATA-CAS-02: CAS on entities, insert revision n+1, mark n SUPERSEDED, commit. A stale writer gets zero rows."""
    t, e = env.A.tenant, env.A.entity

    def bump(expected: int, value: str) -> int:
        with psycopg.connect(env.dsn["rf_worker"]) as c, tenant_transaction(c, t):
            n = c.execute("UPDATE entities SET current_revision_no = %s + 1, revision = %s + 1, updated_at = now() "
                          "WHERE id = %s AND revision = %s", (expected, expected, e, expected)).rowcount
            if n == 0:
                return 0
            c.execute("INSERT INTO entity_revisions (tenant_id, entity_id, revision_no, value, value_hash, provenance, "
                      "verification_state, lifecycle, supersedes_revision_no) VALUES (%s, %s, %s, %s::jsonb, %s, '{}', "
                      "'VERIFIED', 'CURRENT', %s)", (t, e, expected + 1, f'{{"amount": "{value}"}}', b"\x07" * 32, expected))
            c.execute("UPDATE entity_revisions SET lifecycle = 'SUPERSEDED' WHERE entity_id = %s AND revision_no = %s", (e, expected))
            return 1

    assert bump(1, "75000") == 1
    assert bump(1, "99999") == 0  # stale writer
    rows = q(env.dsn["rf_admin"], "SELECT revision_no, lifecycle, value FROM entity_revisions WHERE tenant_id = %s AND entity_id = %s "
                                  "ORDER BY revision_no", params=(t, e))
    assert [(r[0], r[1]) for r in rows] == [(1, "SUPERSEDED"), (2, "CURRENT")]
    assert rows[0][2] == {"amount": "50000"}  # revision 7 stays as authorized history


def test_entity_pointer_without_a_matching_revision_row_fails_at_commit(env):
    with psycopg.connect(env.dsn["rf_worker"]) as c:
        with pytest.raises(errors.ForeignKeyViolation):
            with tenant_transaction(c, env.B.tenant):
                c.execute("UPDATE entities SET current_revision_no = 42 WHERE id = %s", (env.B.entity,))


def test_entity_api_role_is_read_only_and_revisions_are_append_only(env):
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_api"], "UPDATE entities SET tombstoned = true", tenant=env.A.tenant)
    with pytest.raises(errors.InsufficientPrivilege):
        execute(env.dsn["rf_worker"], "UPDATE entity_revisions SET value = '{}'", tenant=env.A.tenant)
    with pytest.raises(errors.IntegrityError):  # trigger: only lifecycle and legal_hold may change
        execute(env.dsn["rf_admin"], "UPDATE entity_revisions SET value = '{}'")

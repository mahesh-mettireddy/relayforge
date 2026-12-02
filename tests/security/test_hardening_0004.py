"""Revision 0004: identity lookup (B-06), outbox shape (B-07), role membership (B-08), approval transitions per role
(V2-N01, DATA-ROL-04, STM-P-02..10) and frozen action proposals (V2-N02).

Every transition runs as the service role that LLD section 4 names for it. A transition that a role must not make is
attempted as that role and has to fail, at the statement or at commit.
"""
import contextlib
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from dbseed import h, ins, u
from dbutil import q
from psycopg import errors
from psycopg.types.json import Jsonb

from relayforge.infrastructure.db.tenant_context import tenant_transaction

SERVICE_ROLES = ("rf_api", "rf_worker", "rf_relay", "rf_grader")


@contextlib.contextmanager
def as_role(env, role, tenant):
    """One transaction as `role` with the tenant set. Leaving the block commits, so deferred triggers fire inside it."""
    with psycopg.connect(env.dsn[role]) as conn, tenant_transaction(conn, tenant):
        yield conn


# ---------------------------------------------------------------- B-06
def test_an_empty_issuer_or_subject_cannot_be_stored(env, fresh):
    for issuer, subject in (("", "someone"), ("https://idp.test", ""), ("", "")):
        with psycopg.connect(env.dsn["rf_admin"]) as c, pytest.raises(errors.CheckViolation):
            ins(c, "principals", tenant_id=fresh.tenant, id=u(), issuer=issuer, subject=subject, kind="HUMAN", status="ACTIVE")


def test_a_reused_connection_without_an_identity_sees_no_principal_membership_or_tenant(env, fresh):
    """A transaction-local setting reads as '' (not NULL) on a connection that an earlier transaction set it on."""
    with psycopg.connect(env.dsn["rf_api"]) as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('app.issuer', %s, true), set_config('app.subject', %s, true)",
                         ("https://idp.test", "m-maker"))
        with conn.transaction():
            assert conn.execute("SHOW app.issuer").fetchone() == ("",)
            for table in ("principals", "memberships", "tenants"):
                assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table
        with conn.transaction():
            conn.execute("SELECT set_config('app.issuer', %s, true), set_config('app.subject', %s, true)",
                         ("https://idp.test", f"{fresh.label}-maker"))
            # the same identity may exist in several tenants (every fresh tenant is named "m"), never none
            assert conn.execute("SELECT count(*) FROM principals").fetchone()[0] >= 1
            assert conn.execute("SELECT count(*) FROM tenants WHERE id = %s", (fresh.tenant,)).fetchone() == (1,)


# ---------------------------------------------------------------- B-07
def _outbox(env, tenant, run, **cols):
    base = dict(tenant_id=tenant, id=u(), run_id=run, kind="SIGNAL_COMMAND", workflow_id=f"rf-run-{tenant}-{run}", state="PENDING")
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "outbox", **{**base, **cols})


@pytest.mark.parametrize("cols", [
    {"payload": {"watermark": 3}},
    {"payload": {"decision": "APPROVE", "approval_revision": 2}},
    {"payload": {}},
    {"workflow_id": "recon:11111111-1111-1111-1111-111111111111:22222222-2222-2222-2222-222222222222:1"},
    {"workflow_id": "val:abc:def"},
])
def test_outbox_accepts_ids_numbers_and_codes(env, fresh, cols):
    _outbox(env, fresh.tenant, fresh.run, **cols)


@pytest.mark.parametrize("cols", [
    {"workflow_id": "ann@example.com"},
    {"workflow_id": "has space"},
    {"workflow_id": ""},
    {"workflow_id": "x" * 201},
    {"workflow_id": "-leading-dash"},
    {"payload": {"goal": "free text"}},
    {"payload": {"watermark": "3"}},
    {"payload": {"approval_revision": "two"}},
    {"payload": {"decision": "because I said so"}},
    {"payload": [1, 2]},
    {"payload": Jsonb("text")},
    {"payload": {"watermark": 1, "ssn": "123-45-6789"}},
])
def test_outbox_rejects_free_text_and_unknown_payload_keys(env, fresh, cols):
    with pytest.raises(errors.CheckViolation):
        _outbox(env, fresh.tenant, fresh.run, **cols)


def test_outbox_delivery_note_is_a_code_and_the_relay_cannot_write_prose(env, fresh):
    row = u()
    _outbox(env, fresh.tenant, fresh.run, id=row)
    with as_role(env, "rf_relay", fresh.tenant) as conn:
        conn.execute("UPDATE outbox SET delivery_note = 'WORKFLOW_CLOSED' WHERE tenant_id = %s AND id = %s", (fresh.tenant, row))
    with pytest.raises(errors.CheckViolation), as_role(env, "rf_relay", fresh.tenant) as conn:
        conn.execute("UPDATE outbox SET delivery_note = 'customer Ann Lee asked' WHERE tenant_id = %s AND id = %s",
                     (fresh.tenant, row))


# ---------------------------------------------------------------- B-08
def test_no_service_role_is_a_member_of_any_role_and_nobody_is_a_member_of_rf_admin(env):
    """pg_auth_members: a membership in rf_admin or in a pg_* predefined role would void the grant matrix."""
    rows = env.admin.execute(
        "SELECT m.rolname, g.rolname FROM pg_auth_members a JOIN pg_roles m ON m.oid = a.member "
        "JOIN pg_roles g ON g.oid = a.roleid WHERE m.rolname LIKE 'rf\\_%' OR g.rolname LIKE 'rf\\_%'").fetchall()
    assert rows == []


def test_the_backup_role_has_no_write_ownership_or_predefined_role_rights(env):
    row = env.admin.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
                            "FROM pg_roles WHERE rolname = 'rf_backup'").fetchone()
    assert row == (False, False, False, False, True)  # BYPASSRLS is the single privilege flag, see backup_grants.sql
    assert env.admin.execute("SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                             "WHERE r.rolname = 'rf_backup'").fetchone() == (0,)
    for role in (*SERVICE_ROLES, "rf_backup"):
        assert env.admin.execute("SELECT count(*) FROM pg_auth_members a JOIN pg_roles m ON m.oid = a.member "
                                 "WHERE m.rolname = %s", (role,)).fetchone() == (0,)
        assert env.admin.execute("SELECT pg_has_role(%s, 'pg_read_all_data', 'USAGE') OR "
                                 "pg_has_role(%s, 'pg_write_all_data', 'USAGE') OR pg_has_role(%s, 'rf_admin', 'USAGE')",
                                 (role, role, role)).fetchone() == (False,)


# ---------------------------------------------------------------- V2-N01
def _approval(env, fresh, status="PENDING"):
    """A new action and a new approval bound to it, written by rf_admin."""
    action, aid = u(), u()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "action_proposals", tenant_id=fresh.tenant, id=action, run_id=fresh.run, plan_revision_no=1, step_id=fresh.step,
            proposal_id=u(), capability_id=fresh.write_cap, effect_class="WRITE", status="AWAITING_APPROVAL", arguments={},
            arguments_classification="INTERNAL", canonical_hash=h(), hash_version=1, resource_key=f"r-{action}",
            desired_outcome="x", justification="y", risk_class="LOW", dependency_vector_hash=h(), idempotency_key=f"ik-{action}")
        ins(c, "approvals", tenant_id=fresh.tenant, id=aid, action_id=action, run_id=fresh.run, status=status,
            action_hash=h(), hash_version=1, bound_resources=[], dependency_vector={}, dependency_vector_hash=h(),
            revocation_epoch=1, maker_principal_id=fresh.maker, scope={}, expires_at=datetime.now(UTC) + timedelta(hours=1),
            consumed_logical_action_id=action if status == "CONSUMED" else None,
            consumed_at=datetime.now(UTC) if status == "CONSUMED" else None)
    return aid, action


def _decision(conn, fresh, approval, decision, actor="checker", revision=1, bound=None):
    human = actor in ("checker", "maker")
    who = {"checker": fresh.checker, "maker": fresh.maker}.get(actor)
    if bound is None:
        bound = conn.execute("SELECT action_hash FROM approvals WHERE tenant_id = %s AND id = %s", (fresh.tenant, approval)).fetchone()[0]
    ins(conn, "approval_decisions", tenant_id=fresh.tenant, id=u(), approval_id=approval, decision=decision,
        actor_kind="HUMAN" if human else "SYSTEM", actor_principal_id=who, maker_principal_id=fresh.maker,
        expected_approval_revision=revision, bound_action_hash=bound)


def _move(conn, fresh, approval, status, **extra):
    sets = ", ".join(["status = %s", "revision = revision + 1", *[f"{k} = %s" for k in extra]])
    conn.execute(f"UPDATE approvals SET {sets} WHERE tenant_id = %s AND id = %s",
                 (status, *extra.values(), fresh.tenant, approval))


def _status(env, fresh, approval):
    return env.admin.execute("SELECT status FROM approvals WHERE tenant_id = %s AND id = %s", (fresh.tenant, approval)).fetchone()[0]


# (STM row, role, from, to, decision row or None): every legal move, made by the role that LLD section 4 names.
LEGAL = [
    ("STM-P-02", "rf_api", "PENDING", "APPROVED", "APPROVE"),
    ("STM-P-03", "rf_api", "PENDING", "REJECTED", "REJECT"),
    ("STM-P-04", "rf_worker", "PENDING", "EXPIRED", "EXPIRE"),
    ("STM-P-04", "rf_worker", "APPROVED", "EXPIRED", "EXPIRE"),
    ("STM-P-05", "rf_api", "PENDING", "REVOKED", "REVOKE"),
    ("STM-P-05", "rf_api", "APPROVED", "REVOKED", "REVOKE"),
    ("STM-P-07", "rf_worker", "PENDING", "REVOKED", "INVALIDATE"),
    ("STM-P-07", "rf_worker", "APPROVED", "REVOKED", "INVALIDATE"),
    ("STM-P-08", "rf_worker", "CONSUMED", "REVOKED", "INVALIDATE"),
    ("STM-P-10", "rf_worker", "CONSUMED", "EXPIRED", "EXPIRE"),
]


@pytest.mark.parametrize(("row", "role", "old", "new", "decision"), LEGAL, ids=[f"{r[0]}-{r[2]}-{r[3]}" for r in LEGAL])
def test_each_legal_approval_move_succeeds_as_the_named_role_with_its_decision_row(env, fresh, row, role, old, new, decision):
    approval, _ = _approval(env, fresh, old)
    actor = "checker" if decision in ("APPROVE", "REJECT", "REVOKE") else "system"
    with as_role(env, role, fresh.tenant) as conn:
        _move(conn, fresh, approval, new)
        _decision(conn, fresh, approval, decision, actor)
    assert _status(env, fresh, approval) == new


def test_consumption_by_the_worker_binds_the_approval_to_its_own_action(env, fresh):
    approval, action = _approval(env, fresh, "APPROVED")  # STM-P-06
    with as_role(env, "rf_worker", fresh.tenant) as conn:
        _move(conn, fresh, approval, "CONSUMED", consumed_logical_action_id=action, consumed_at=datetime.now(UTC))
    assert _status(env, fresh, approval) == "CONSUMED"


@pytest.mark.parametrize("target", ["APPROVED", "REJECTED"])
def test_the_worker_cannot_decide_an_approval_even_with_a_decision_row(env, fresh, target):
    approval, _ = _approval(env, fresh)
    with pytest.raises(errors.InsufficientPrivilege), as_role(env, "rf_worker", fresh.tenant) as conn:
        _decision(conn, fresh, approval, "APPROVE" if target == "APPROVED" else "REJECT")
        _move(conn, fresh, approval, target)
    assert _status(env, fresh, approval) == "PENDING"


def test_the_api_cannot_consume_an_approval(env, fresh):
    approval, action = _approval(env, fresh, "APPROVED")
    with pytest.raises(errors.InsufficientPrivilege), as_role(env, "rf_api", fresh.tenant) as conn:
        _move(conn, fresh, approval, "CONSUMED")  # rf_api has no column grant for the consumption columns either
    with pytest.raises(errors.InsufficientPrivilege), as_role(env, "rf_api", fresh.tenant) as conn:
        _move(conn, fresh, approval, "CONSUMED", consumed_logical_action_id=action)
    assert _status(env, fresh, approval) == "APPROVED"


def test_the_api_cannot_approve_without_a_decision_row(env, fresh):
    approval, _ = _approval(env, fresh)
    with pytest.raises(errors.CheckViolation, match="without a matching decision row"), as_role(env, "rf_api", fresh.tenant) as conn:
        _move(conn, fresh, approval, "APPROVED")
    assert _status(env, fresh, approval) == "PENDING"


@pytest.mark.parametrize("case", ["maker", "stale_revision", "other_hash", "wrong_decision", "system_actor"])
def test_a_decision_row_that_does_not_prove_the_move_is_refused(env, fresh, case):
    approval, _ = _approval(env, fresh)
    with pytest.raises((errors.CheckViolation, errors.InsufficientPrivilege, errors.IntegrityConstraintViolation)):
        with as_role(env, "rf_api", fresh.tenant) as conn:
            _move(conn, fresh, approval, "APPROVED")
            kw = {"maker": dict(actor="maker"), "stale_revision": dict(revision=2), "other_hash": dict(bound=h()),
                  "wrong_decision": {}, "system_actor": dict(actor="system")}[case]
            _decision(conn, fresh, approval, "REJECT" if case == "wrong_decision" else "APPROVE", **kw)
    assert _status(env, fresh, approval) == "PENDING"


@pytest.mark.parametrize(("old", "new"), [
    ("REJECTED", "APPROVED"), ("REVOKED", "APPROVED"), ("EXPIRED", "APPROVED"), ("CONSUMED", "APPROVED"),
    ("APPROVED", "PENDING"), ("PENDING", "CONSUMED"), ("APPROVED", "REJECTED"), ("REJECTED", "REVOKED"),
])
@pytest.mark.parametrize("role", ["rf_api", "rf_worker", "rf_admin"])
def test_an_illegal_move_fails_for_every_role_including_the_owner(env, fresh, old, new, role):
    approval, action = _approval(env, fresh, old)
    extra = {"consumed_logical_action_id": action, "consumed_at": datetime.now(UTC)} if new == "CONSUMED" else {}
    with pytest.raises((errors.CheckViolation, errors.InsufficientPrivilege)):
        with psycopg.connect(env.dsn[role]) as conn, tenant_transaction(conn, fresh.tenant):
            _move(conn, fresh, approval, new, **extra)
    assert _status(env, fresh, approval) == old


@pytest.mark.parametrize("column", ["action_hash", "bound_resources", "maker_principal_id", "scope", "expires_at",
                                    "dependency_vector_hash", "revocation_epoch", "action_id", "run_id", "hash_version"])
@pytest.mark.parametrize("role", ["rf_worker", "rf_api", "rf_admin"])
def test_what_an_approval_is_bound_to_never_changes_after_insert(env, fresh, column, role):
    approval, _ = _approval(env, fresh)
    value = {"action_hash": h(), "bound_resources": "[1]", "maker_principal_id": u(), "scope": '{"a":1}',
             "expires_at": datetime(2999, 1, 1, tzinfo=UTC), "dependency_vector_hash": h(), "revocation_epoch": 99,
             "action_id": u(), "run_id": u(), "hash_version": 7}[column]
    with pytest.raises((errors.InsufficientPrivilege, errors.IntegrityConstraintViolation, errors.ForeignKeyViolation)):
        with psycopg.connect(env.dsn[role]) as conn, tenant_transaction(conn, fresh.tenant):
            conn.execute(f"UPDATE approvals SET {column} = %s WHERE tenant_id = %s AND id = %s", (value, fresh.tenant, approval))


def test_the_approval_catalog_has_the_transition_and_decision_guards(env):
    rows = env.admin.execute("SELECT tgname, tgdeferrable, tginitdeferred FROM pg_trigger "
                             "WHERE tgrelid = 'approvals'::regclass AND NOT tgisinternal ORDER BY tgname").fetchall()
    assert rows == [("approvals_decision_guard", True, True), ("approvals_restrict", False, False),
                    ("approvals_transition_guard", False, False)]


# ---------------------------------------------------------------- V2-N02
FROZEN = {"arguments": '{"amount": "5000000"}', "canonical_hash": None, "hash_version": 9, "capability_id": None,
          "resource_key": "other", "expected_resource_revision": "r9", "idempotency_key": "ik-other",
          "arguments_classification": "PUBLIC", "effect_class": "READ", "run_id": None, "step_id": None, "proposal_id": None,
          "desired_outcome": "other", "justification": "other", "risk_class": "LOW", "dependency_vector_hash": None}


@pytest.mark.parametrize("column", sorted(FROZEN))
@pytest.mark.parametrize("role", ["rf_worker", "rf_admin"])
def test_an_action_proposal_cannot_be_rewritten_after_insert(env, fresh, column, role):
    value = FROZEN[column]
    if value is None:
        value = h() if column.endswith("hash") else u()
    with pytest.raises((errors.IntegrityConstraintViolation, errors.InsufficientPrivilege, errors.ForeignKeyViolation)):
        with psycopg.connect(env.dsn[role]) as conn, tenant_transaction(conn, fresh.tenant):
            conn.execute(f"UPDATE action_proposals SET {column} = %s WHERE tenant_id = %s AND id = %s",
                         (value, fresh.tenant, fresh.action))
    row = env.admin.execute("SELECT arguments ->> 'amount', hash_version FROM action_proposals WHERE id = %s", (fresh.action,)).fetchone()
    assert row == ("50000", 1)


def test_an_action_proposal_still_moves_through_its_lifecycle(env, fresh):
    with as_role(env, "rf_worker", fresh.tenant) as conn:
        conn.execute("UPDATE action_proposals SET status = 'AUTHORIZED', status_reason = 'APPROVED', revision = revision + 1, "
                     "updated_at = now() WHERE tenant_id = %s AND id = %s", (fresh.tenant, fresh.action))
    assert q(env.dsn["rf_worker"], "SELECT status FROM action_proposals WHERE id = %s", fresh.tenant, (fresh.action,)) == [("AUTHORIZED",)]

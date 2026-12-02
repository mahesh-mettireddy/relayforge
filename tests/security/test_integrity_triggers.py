"""Constraint, trigger and uniqueness rules of the production schema (DATA-GEN-04..06, DATA-T07, T24, T31..T38, T41, T47).

Each test uses a fresh synthetic tenant (fixture `fresh`) and rf_admin, so the rules are exercised without
depending on grants. Grants and isolation are covered by the other modules.
"""
import contextlib
import uuid
from datetime import UTC, datetime

import psycopg
import pytest
from dbseed import h, ins, u
from psycopg import errors


@contextlib.contextmanager
def adm(env):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        yield c


def new_run(c, s, status="EXECUTING", mode="live"):
    run, step = u(), u()
    terminal = status in ("COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED")
    ins(c, "runs", tenant_id=s.tenant, id=run, workflow_id=f"rf-run-{s.tenant}-{run}", contract_revision_id=s.contract_rev,
        mode=mode, status=status, goal="g", submission_operation="op", submission_key=f"k-{run}", request_hash=h(),
        requested_by=s.maker, terminal_at=datetime.now(UTC) if terminal else None)
    ins(c, "plan_revisions", tenant_id=s.tenant, id=u(), run_id=run, revision_no=1, goal_revision=1, plan={}, plan_hash=h(),
        created_by_kind="PLANNER")
    ins(c, "steps", tenant_id=s.tenant, id=step, run_id=run, plan_revision_no=1, step_no=1, kind="WRITE", state="ACTIVE")
    return run, step


def new_action(c, s, run, step, status="PROPOSED", effect="WRITE", cap=None, canonical_hash=None):
    action = u()
    ins(c, "action_proposals", tenant_id=s.tenant, id=action, run_id=run, plan_revision_no=1, step_id=step, proposal_id=u(),
        capability_id=cap or (s.write_cap if effect == "WRITE" else s.read_cap), effect_class=effect, status=status,
        resolution_basis="VERIFIED" if status in ("VERIFIED_SUCCESS", "VERIFIED_NO_EFFECT", "FAILED") else None,
        arguments={}, arguments_classification="INTERNAL", canonical_hash=canonical_hash or h(), hash_version=1, resource_key=f"r-{action}",
        desired_outcome="x", justification="y", risk_class="LOW", dependency_vector_hash=h(), idempotency_key=f"ik-{action}")
    return action


# ---------------------------------------------------------------- runs
def test_a_terminal_run_status_cannot_change(env, fresh):
    with adm(env) as c:
        run, _ = new_run(c, fresh, "COMPLETED")
        c.commit()
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE runs SET status = 'FAILED' WHERE tenant_id = %s AND id = %s", (fresh.tenant, run))


def test_terminal_status_and_terminal_at_must_agree(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):
            new_run(c, fresh, "EXECUTING")
            c.execute("UPDATE runs SET terminal_at = now() WHERE tenant_id = %s AND status = 'EXECUTING'", (fresh.tenant,))


def test_applied_command_seq_must_stay_below_the_next_sequence(env, fresh):
    with adm(env) as c:
        run, _ = new_run(c, fresh)
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE runs SET applied_command_seq = command_seq_next WHERE id = %s", (run,))


@pytest.mark.parametrize("bad", [
    {"status": "BOGUS"}, {"mode": "prod"}, {"goal": ""}, {"goal": "x" * 4001}, {"control_revision": 0}, {"replan_count": -1},
])
def test_run_column_checks(env, fresh, bad):
    with adm(env) as c:
        run, _ = new_run(c, fresh)
        col, val = next(iter(bad.items()))
        with pytest.raises(errors.CheckViolation):
            c.execute(f"UPDATE runs SET {col} = %s WHERE id = %s", (val, run))


def test_a_run_cannot_become_terminal_while_an_effect_is_unresolved(env, fresh):
    for status in ("DISPATCHING", "OUTCOME_UNKNOWN"):
        with adm(env) as c:
            run, step = new_run(c, fresh)
            new_action(c, fresh, run, step, status)
            c.commit()
            c.execute("UPDATE runs SET status = 'COMPLETED', terminal_at = now() WHERE id = %s", (run,))
            with pytest.raises(errors.CheckViolation):
                c.commit()


def test_a_run_cannot_become_terminal_with_a_claimed_intent_but_may_with_an_unclaimed_one(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "INTENT_RECORDED")
        c.execute("SELECT 1")
        row = c.execute("SELECT canonical_hash FROM action_proposals WHERE id = %s", (action,)).fetchone()
        ins(c, "action_intents", tenant_id=fresh.tenant, id=u(), action_id=action, canonical_hash=row[0], hash_version=1,
            idempotency_key=f"ik-{action}", audit_event_id=u(), dispatch_state="RECORDED")
        c.commit()
        c.execute("UPDATE runs SET status = 'FAILED', terminal_at = now() WHERE id = %s", (run,))
        c.commit()  # recorded but not claimed: terminal allowed
        run2, step2 = new_run(c, fresh)
        action2 = new_action(c, fresh, run2, step2, "INTENT_RECORDED")
        row2 = c.execute("SELECT canonical_hash FROM action_proposals WHERE id = %s", (action2,)).fetchone()
        ins(c, "action_intents", tenant_id=fresh.tenant, id=u(), action_id=action2, canonical_hash=row2[0], hash_version=1,
            idempotency_key=f"ik-{action2}", audit_event_id=u(), dispatch_state="CLAIMED", claim_generation=1, claim_epoch=1,
            claim_deadline_at=datetime(2999, 1, 1, tzinfo=UTC))
        c.commit()
        c.execute("UPDATE runs SET status = 'FAILED', terminal_at = now() WHERE id = %s", (run2,))
        with pytest.raises(errors.CheckViolation):
            c.commit()


def test_a_run_cannot_become_terminal_while_its_reservation_is_quarantined(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "FAILED")
        ins(c, "resource_reservations", tenant_id=fresh.tenant, id=u(), resource_key="quarantined", generation=2,
            state="QUARANTINED", holder_run_id=run, holder_action_id=action)
        c.commit()
        c.execute("UPDATE runs SET status = 'COMPLETED', terminal_at = now() WHERE id = %s", (run,))
        with pytest.raises(errors.CheckViolation):
            c.commit()


def test_a_run_may_become_terminal_when_all_effects_are_resolved(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        new_action(c, fresh, run, step, "VERIFIED_SUCCESS")
        c.commit()
        c.execute("UPDATE runs SET status = 'COMPLETED', terminal_at = now() WHERE id = %s", (run,))
        c.commit()


# ---------------------------------------------------------------- actions
def test_shadow_and_dry_run_runs_cannot_hold_a_write_past_intent(env, fresh):
    for mode in ("shadow", "dry_run"):
        with adm(env) as c:
            run, step = new_run(c, fresh, mode=mode)
            new_action(c, fresh, run, step, "VALIDATED", effect="WRITE")  # allowed before intent
            new_action(c, fresh, run, step, "INTENT_RECORDED", effect="WRITE")
            with pytest.raises(errors.CheckViolation):
                c.commit()
    with adm(env) as c:  # a READ in a shadow run and a WRITE in a live run are fine
        run, step = new_run(c, fresh, mode="shadow")
        new_action(c, fresh, run, step, "VERIFIED_SUCCESS", effect="READ")
        live, live_step = new_run(c, fresh, mode="live")
        new_action(c, fresh, live, live_step, "INTENT_RECORDED", effect="WRITE")
        c.commit()


def test_intent_hash_must_equal_the_proposal_hash(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "INTENT_RECORDED")
        with pytest.raises(errors.CheckViolation):
            ins(c, "action_intents", tenant_id=fresh.tenant, id=u(), action_id=action, canonical_hash=h(), hash_version=1,
                idempotency_key=f"ik-{action}", audit_event_id=u(), dispatch_state="RECORDED")


def test_claimed_intent_requires_all_claim_fields_and_a_second_intent_is_rejected(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "INTENT_RECORDED")
        row = c.execute("SELECT canonical_hash FROM action_proposals WHERE id = %s", (action,)).fetchone()
        with pytest.raises(errors.CheckViolation):
            ins(c, "action_intents", tenant_id=fresh.tenant, id=u(), action_id=action, canonical_hash=row[0], hash_version=1,
                idempotency_key=f"ik-{action}", audit_event_id=u(), dispatch_state="CLAIMED")
    with adm(env) as c:
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "INTENT_RECORDED")
        row = c.execute("SELECT canonical_hash FROM action_proposals WHERE id = %s", (action,)).fetchone()
        args = dict(tenant_id=fresh.tenant, action_id=action, canonical_hash=row[0], hash_version=1, audit_event_id=u(),
                    dispatch_state="RECORDED")
        ins(c, "action_intents", id=u(), idempotency_key=f"ik-{action}", **args)
        with pytest.raises(errors.UniqueViolation):  # one intent per logical action
            ins(c, "action_intents", id=u(), idempotency_key=f"ik2-{action}", **args)


def test_a_write_connector_cannot_verify_itself_and_attestation_carries_no_capability(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "FAILED")
        ins(c, "action_intents", tenant_id=fresh.tenant, id=u(), action_id=action,
            canonical_hash=c.execute("SELECT canonical_hash FROM action_proposals WHERE id = %s", (action,)).fetchone()[0],
            hash_version=1, idempotency_key=f"ik-{action}", audit_event_id=u(), dispatch_state="RECORDED")
        attempt = u()
        ins(c, "action_attempts", tenant_id=fresh.tenant, id=attempt, action_id=action, attempt_no=1, state="UNKNOWN",
            claim_generation=1, started_at=datetime.now(UTC), worker_identity="w")
        base = dict(tenant_id=fresh.tenant, action_id=action, attempt_id=attempt, verification_state="VERIFIED_SUCCESS",
                    verified_at=datetime.now(UTC))
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):
                ins(c, "receipts", id=u(), verification_capability_id=fresh.write_cap, **base)
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):
                ins(c, "receipts", id=u(), verification_capability_id=fresh.read_cap, attested_by=fresh.checker,
                    attestation_reason="manual", **base)
        ins(c, "receipts", id=u(), verification_capability_id=fresh.read_cap, **base)  # an independent read capability


def test_write_capability_needs_a_distinct_read_verifier(env, fresh):
    with adm(env) as c:
        common = dict(tenant_id=fresh.tenant, connector_revision_id=fresh.connector_rev, capability_version=1, descriptor={},
                      descriptor_hash=h(), risk_class="LOW", idempotency_support="KEY", reconcile_support="NONE",
                      external_fencing="NONE")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):  # WRITE without verifier
                ins(c, "capabilities", id=u(), capability_key="w1", effect_class="WRITE", credential_class="WRITE", **common)
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):  # READ with a WRITE credential
                ins(c, "capabilities", id=u(), capability_key="r1", effect_class="READ", credential_class="WRITE", **common)
        with c.transaction(force_rollback=True):
            cid = u()
            with pytest.raises(errors.CheckViolation):  # names itself
                ins(c, "capabilities", id=cid, capability_key="self", effect_class="WRITE", credential_class="WRITE",
                    verification_capability_id=cid, **common)


def test_resource_reservation_state_rules(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "PROPOSED")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):  # HELD needs holder and lease
                ins(c, "resource_reservations", tenant_id=fresh.tenant, id=u(), resource_key="k1", generation=1, state="HELD")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):  # RELEASED needs a basis
                ins(c, "resource_reservations", tenant_id=fresh.tenant, id=u(), resource_key="k2", generation=1, state="RELEASED")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):
                ins(c, "resource_reservations", tenant_id=fresh.tenant, id=u(), resource_key="k3", generation=0, state="QUARANTINED")
        ins(c, "resource_reservations", tenant_id=fresh.tenant, id=u(), resource_key="k4", generation=1, state="HELD",
            holder_run_id=run, holder_action_id=action,
            lease_expires_at=datetime(2999, 1, 1, tzinfo=UTC))
        with pytest.raises(errors.UniqueViolation):  # one reservation per resource key
            ins(c, "resource_reservations", tenant_id=fresh.tenant, id=u(), resource_key="k4", generation=1, state="QUARANTINED")


# ---------------------------------------------------------------- approvals
def test_self_approval_is_rejected_and_an_approval_is_consumed_for_one_action_only(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):
            ins(c, "approval_decisions", tenant_id=fresh.tenant, id=u(), approval_id=fresh.approval, decision="APPROVE",
                actor_kind="HUMAN", actor_principal_id=fresh.maker, maker_principal_id=fresh.maker,
                expected_approval_revision=1, bound_action_hash=h())
    with adm(env) as c:
        bound = c.execute("SELECT action_hash FROM approvals WHERE id = %s", (fresh.approval,)).fetchone()[0]
        ins(c, "approval_decisions", tenant_id=fresh.tenant, id=u(), approval_id=fresh.approval, decision="APPROVE",
            actor_kind="HUMAN", actor_principal_id=fresh.checker, maker_principal_id=fresh.maker,
            expected_approval_revision=1, bound_action_hash=bound)
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):  # SYSTEM decisions carry no principal, HUMAN ones must
            ins(c, "approval_decisions", tenant_id=fresh.tenant, id=u(), approval_id=fresh.approval, decision="EXPIRE",
                actor_kind="HUMAN", maker_principal_id=fresh.maker, expected_approval_revision=1, bound_action_hash=h())
    with adm(env) as c:  # PENDING to APPROVED is proven by the APPROVE decision row above, committed at the end
        c.execute("UPDATE approvals SET status = 'APPROVED', revision = revision + 1 WHERE id = %s", (fresh.approval,))
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):  # CONSUMED needs the consumed action id
            c.execute("UPDATE approvals SET status = 'CONSUMED' WHERE id = %s", (fresh.approval,))
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):  # consumed for a different logical action
            c.execute("UPDATE approvals SET status = 'CONSUMED', consumed_logical_action_id = %s WHERE id = %s", (u(), fresh.approval))
    with adm(env) as c:
        c.execute("UPDATE approvals SET status = 'CONSUMED', consumed_logical_action_id = action_id, consumed_at = now() WHERE id = %s",
                  (fresh.approval,))
        run, step = new_run(c, fresh)
        action = new_action(c, fresh, run, step, "AUTHORIZED")
        with pytest.raises(errors.UniqueViolation):  # a second approval for the same logical action cannot also consume it
            ins(c, "approvals", tenant_id=fresh.tenant, id=u(), action_id=fresh.action, run_id=fresh.run, status="CONSUMED",
                action_hash=h(), hash_version=1, bound_resources=[], dependency_vector={}, dependency_vector_hash=h(),
                revocation_epoch=1, maker_principal_id=fresh.maker, scope={}, expires_at="2999-01-01",
                consumed_logical_action_id=fresh.action)
        del action


def test_action_hash_columns_must_be_32_bytes(env, fresh):
    with adm(env) as c:
        run, step = new_run(c, fresh)
        with pytest.raises(errors.CheckViolation):  # the hash is also frozen after insert (V2-N02), so this is an INSERT
            new_action(c, fresh, run, step, canonical_hash=b"short")


# ---------------------------------------------------------------- reconciliation attestation (A2-18)
def _recon(c, s, action, run, who, resolution="CONFIRM_SUCCESS", no=2):
    ins(c, "reconciliations", tenant_id=s.tenant, id=u(), action_id=action, run_id=run, request_no=no, resolution=resolution,
        state="PERSISTED", reason="r", requested_by=who, request_hash=h())


def test_self_attestation_is_forbidden(env, fresh):
    with adm(env) as c:  # fresh.run was requested by fresh.maker, who is also the maker of the approval
        with pytest.raises(errors.CheckViolation, match="SELF_ATTESTATION_FORBIDDEN"):
            _recon(c, fresh, fresh.action, fresh.run, fresh.maker, "CONFIRM_SUCCESS", 2)
    with adm(env) as c:
        for resolution in ("CONFIRM_NO_EFFECT", "MARK_FAILED"):
            with c.transaction(force_rollback=True):
                with pytest.raises(errors.CheckViolation, match="SELF_ATTESTATION_FORBIDDEN"):
                    _recon(c, fresh, fresh.action, fresh.run, fresh.maker, resolution, 3)
        _recon(c, fresh, fresh.action, fresh.run, fresh.maker, "VERIFY_NOW", 4)  # no attestation, no restriction
        _recon(c, fresh, fresh.action, fresh.run, fresh.checker, "CONFIRM_SUCCESS", 5)  # a third person may attest
        c.commit()


def test_reconciliation_state_and_basis_rules(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):  # APPLIED needs a basis and a resolution time
            c.execute("UPDATE reconciliations SET state = 'APPLIED' WHERE tenant_id = %s", (fresh.tenant,))
    with adm(env) as c:
        c.execute("UPDATE reconciliations SET state = 'APPLIED', resolution_basis = 'VERIFIED', resolved_at = now() "
                  "WHERE tenant_id = %s", (fresh.tenant,))
        with pytest.raises(errors.CheckViolation):  # resolved requests never move again
            c.execute("UPDATE reconciliations SET state = 'DELIVERED', resolution_basis = NULL, resolved_at = NULL "
                      "WHERE tenant_id = %s", (fresh.tenant,))


def test_a_command_never_moves_backwards_and_resolved_commands_stay_resolved(env, fresh):
    with adm(env) as c:
        c.execute("UPDATE commands SET state = 'DELIVERED', delivered_at = now() WHERE tenant_id = %s", (fresh.tenant,))
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE commands SET state = 'PERSISTED' WHERE tenant_id = %s", (fresh.tenant,))
    with adm(env) as c:
        c.execute("UPDATE commands SET state = 'APPLIED', resolved_at = now() WHERE tenant_id = %s", (fresh.tenant,))
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE commands SET state = 'REJECTED', reject_reason_code = 'X' WHERE tenant_id = %s", (fresh.tenant,))
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):  # REJECTED needs a reason code, APPLIED a resolution time
            c.execute("UPDATE commands SET state = 'REJECTED' WHERE tenant_id = %s", (fresh.tenant,))


# ---------------------------------------------------------------- idempotency and admission
def test_idempotency_key_is_unique_per_tenant_actor_and_operation(env, fresh):
    base = dict(tenant_id=fresh.tenant, operation="POST /v1/runs", request_hash=h(), state="IN_PROGRESS",
                expires_at="2999-01-01")
    with adm(env) as c:
        ins(c, "idempotency_keys", id=u(), principal_id=fresh.maker, key="key-00000002", **base)
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.UniqueViolation):
                ins(c, "idempotency_keys", id=u(), principal_id=fresh.maker, key="key-00000002", **base)
        ins(c, "idempotency_keys", id=u(), principal_id=fresh.checker, key="key-00000002", **base)  # another actor
        ins(c, "idempotency_keys", id=u(), principal_id=fresh.maker, key="key-00000002", **{**base, "operation": "POST /v1/x"})
        for bad in ("short", "k" * 201):
            with c.transaction(force_rollback=True):
                with pytest.raises(errors.CheckViolation):
                    ins(c, "idempotency_keys", id=u(), principal_id=fresh.maker, key=bad, **base)
        c.commit()


def test_run_submission_key_and_workflow_id_are_unique_per_tenant_but_not_across_tenants(env, fresh):
    with adm(env) as c:
        run, _ = new_run(c, fresh)
        row = c.execute("SELECT workflow_id, submission_operation, submission_key FROM runs WHERE id = %s", (run,)).fetchone()
        common = dict(contract_revision_id=fresh.contract_rev, mode="live", status="QUEUED", goal="g", request_hash=h(),
                      requested_by=fresh.maker)
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.UniqueViolation):  # same submission key, same tenant, same operation
                ins(c, "runs", tenant_id=fresh.tenant, id=u(), workflow_id="other", submission_operation=row[1],
                    submission_key=row[2], **common)
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.UniqueViolation):
                ins(c, "runs", tenant_id=fresh.tenant, id=u(), workflow_id=row[0], submission_operation="op2",
                    submission_key="k", **common)
        ins(c, "runs", tenant_id=fresh.tenant, id=u(), workflow_id="wf-new", submission_operation="other-op",
            submission_key=row[2], **common)  # the unique key includes the operation
        # the same key in another tenant is a different admission
        ins(c, "runs", tenant_id=env.A.tenant, id=u(), workflow_id=row[0], submission_operation=row[1], submission_key=row[2],
            **{**common, "contract_revision_id": env.A.contract_rev, "requested_by": env.A.maker})
        c.commit()


# ---------------------------------------------------------------- outbox
def _outbox(c, s, **over):
    vals = dict(tenant_id=s.tenant, id=u(), kind="SIGNAL_COMMAND", workflow_id="wf", run_id=s.run, state="PENDING")
    vals.update(over)
    ins(c, "outbox", **vals)


def test_outbox_rules(env, fresh):
    with adm(env) as c:
        for bad in (
            dict(kind="NOT_A_KIND"),
            dict(state="CLAIMED"),  # CLAIMED needs a lease
            dict(state="DELIVERED"),  # DELIVERED needs a delivery time
            dict(lease_owner="r1", lease_expires_at="2999-01-01"),  # a lease only while CLAIMED
            dict(run_id=None),  # signals need a run
            dict(kind="START_VALIDATION", run_id=None),  # validation needs a subject
            dict(payload={"x": "y" * 3000}),  # bounded payload
        ):
            with c.transaction(force_rollback=True):
                with pytest.raises(errors.CheckViolation):
                    _outbox(c, fresh, **bad)
        _outbox(c, fresh, state="CLAIMED", lease_owner="r1", lease_expires_at="2999-01-01")
        _outbox(c, fresh, kind="START_VALIDATION", run_id=None, subject_type="CONNECTOR_REVISION", subject_id=fresh.connector_rev)
        c.commit()


def test_outbox_ordinal_is_generated_and_monotonic_and_cannot_be_supplied(env, fresh):
    with adm(env) as c:
        for _ in range(3):
            _outbox(c, fresh)
        ordinals = [r[0] for r in c.execute("SELECT ordinal FROM outbox WHERE tenant_id = %s ORDER BY created_at, ordinal",
                                            (fresh.tenant,))]
        assert ordinals == sorted(set(ordinals)) and len(ordinals) == 4
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.GeneratedAlways):
                _outbox(c, fresh, ordinal=1)


def test_reconcile_queue_has_one_row_per_subject(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.UniqueViolation):
            ins(c, "reconcile_queue", tenant_id=fresh.tenant, id=u(), subject_type="RUN_START", subject_id=fresh.run, due_at="2999-01-01")


# ---------------------------------------------------------------- budgets, usage states, bounds
def test_budget_overrun_is_recorded_not_rejected(env, fresh):
    with adm(env) as c:
        c.execute("UPDATE run_budgets SET consumed = 1500 WHERE tenant_id = %s", (fresh.tenant,))  # limit 1000
        row = c.execute("SELECT overrun, is_overrun FROM run_budgets WHERE tenant_id = %s", (fresh.tenant,)).fetchone()
        assert (float(row[0]), row[1]) == (500.0, True)
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE run_budgets SET reserved = -1 WHERE tenant_id = %s", (fresh.tenant,))
    with adm(env) as c:
        with pytest.raises(errors.GeneratedAlways):
            c.execute("UPDATE run_budgets SET overrun = 0 WHERE tenant_id = %s", (fresh.tenant,))
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):  # COST needs a currency, other kinds must not carry one
            ins(c, "run_budgets", tenant_id=fresh.tenant, run_id=fresh.run, kind="COST", limit_value=5)


def test_unknown_usage_is_null_with_state_unknown_never_zero(env, fresh):
    base = dict(tenant_id=fresh.tenant, run_id=fresh.run, model_profile_id=fresh.profile, envelope_hash=h(),
                dependency_vector_hash=h(), outcome="PROPOSAL", reserved_tokens=1, started_at="2026-01-01T00:00:00Z")
    with adm(env) as c:
        for bad in (
            dict(input_tokens=0, input_tokens_state="UNKNOWN", output_tokens_state="UNKNOWN", cost_state="UNKNOWN"),
            dict(input_tokens=None, input_tokens_state="ACTUAL", output_tokens_state="UNKNOWN", cost_state="UNKNOWN"),
            dict(input_tokens_state="UNKNOWN", output_tokens_state="UNKNOWN", cost_state="UNKNOWN", cost_amount=1, cost_currency="USD"),
            dict(input_tokens_state="UNKNOWN", output_tokens_state="UNKNOWN", cost_state="ACTUAL", cost_amount=1),
        ):
            with c.transaction(force_rollback=True):
                with pytest.raises(errors.CheckViolation):
                    ins(c, "model_calls", id=u(), **base, **bad)
        ins(c, "model_calls", id=u(), **base, input_tokens_state="UNKNOWN", output_tokens_state="UNKNOWN", cost_state="UNKNOWN")


def test_money_currency_and_state_enums_are_checked(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):
            ins(c, "model_profiles", tenant_id=fresh.tenant, id=u(), name="m2", version_no=1, fingerprint=h(), author=fresh.maker,
                lifecycle="DRAFT", provider="p", model_id="m", capabilities={}, context_limit_tokens=1, max_output_tokens=1,
                tokenizer_strategy="t", cost_state="UNKNOWN", allowed_destination_class="internal", secret_ref={},
                cost_currency="usd")
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE tenants SET slug = 'Bad Slug' WHERE id = %s", (fresh.tenant,))
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):
            ins(c, "artifacts", tenant_id=fresh.tenant, id=u(), kind="REPORT", content_type="text/csv", byte_size=1,
                checksum_sha256=h(), sensitivity="SECRET", storage_ref="x", retention_class="r", state="ACTIVE")


def test_secret_references_never_hold_secret_values(env, fresh):
    with adm(env) as c:
        for field, value in (("read_secret_ref", {"provider": "env", "password": "hunter2"}),
                             ("write_secret_ref", {"provider": "env", "token": "abc"})):
            with c.transaction(force_rollback=True):
                with pytest.raises(errors.CheckViolation):
                    vals = dict(tenant_id=fresh.tenant, id=u(), connector_id=fresh.connector, revision_no=2,
                                lifecycle_state="REGISTERED", manifest={}, manifest_hash=h(), config_hash=h(),
                                adapter_fingerprint="fp", read_secret_ref={"provider": "env", "ref": "R"}, network_scopes=[],
                                trust_state="VERIFIED", created_by=fresh.maker)
                    vals[field] = value
                    ins(c, "connector_revisions", **vals)


def test_run_event_payload_and_trace_id_are_bounded(env, fresh):
    with adm(env) as c:
        for bad in (dict(data={"x": "y" * 9000}), dict(trace_id="not-hex"), dict(sequence=0)):
            with c.transaction(force_rollback=True):
                with pytest.raises(errors.CheckViolation):
                    vals = dict(tenant_id=fresh.tenant, run_id=fresh.run, sequence=50, event_id=u(), type="t", control_revision=1)
                    vals.update(bad)
                    ins(c, "run_events", **vals)


# ---------------------------------------------------------------- artifacts
def test_blob_size_must_match_the_artifact_metadata_and_content_type_is_allowlisted(env, fresh):
    with adm(env) as c:
        aid = u()
        ins(c, "artifacts", tenant_id=fresh.tenant, id=aid, kind="REPORT", content_type="text/csv", byte_size=5,
            checksum_sha256=h(), sensitivity="INTERNAL", storage_ref=f"pg:{aid}", retention_class="ret:artifact", state="ACTIVE")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):
                ins(c, "artifact_blobs", tenant_id=fresh.tenant, artifact_id=aid, content=b"123456")
        ins(c, "artifact_blobs", tenant_id=fresh.tenant, artifact_id=aid, content=b"12345")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):
                ins(c, "artifacts", tenant_id=fresh.tenant, id=u(), kind="REPORT", content_type="application/x-msdownload",
                    byte_size=1, checksum_sha256=h(), sensitivity="INTERNAL", storage_ref="x", retention_class="r", state="ACTIVE")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.CheckViolation):
                ins(c, "artifacts", tenant_id=fresh.tenant, id=u(), kind="REPORT", content_type="text/csv", byte_size=1,
                    checksum_sha256=b"short", sensitivity="INTERNAL", storage_ref="x", retention_class="r", state="ACTIVE")


# ---------------------------------------------------------------- activation, evaluation, entities
def test_one_active_activation_per_manifest_hash(env, fresh):
    with adm(env) as c:
        row = c.execute("SELECT manifest_hash FROM activations WHERE id = %s", (fresh.activation,)).fetchone()
        args = dict(tenant_id=fresh.tenant, contract_revision_id=fresh.contract_rev, scope={}, scope_hash=h(), manifest={},
                    manifest_hash=row[0], hash_version=1, version_vector={}, version_vector_hash=h(), revocation_epoch=1,
                    eval_run_id=fresh.eval_run, approver_principal_id=fresh.checker, expires_at="2999-01-01")
        with c.transaction(force_rollback=True):
            with pytest.raises(errors.UniqueViolation):
                ins(c, "activations", id=u(), status="ACTIVE", **args)
        ins(c, "activations", id=u(), status="EXPIRED", **args)  # history rows with the same manifest are fine
        with pytest.raises(errors.CheckViolation):  # REVOKED needs a revocation time
            ins(c, "activations", id=u(), status="REVOKED", **{**args, "manifest_hash": h()})


def test_shadow_and_replay_eval_runs_cannot_record_writes(env, fresh):
    with adm(env) as c:
        base = dict(tenant_id=fresh.tenant, dataset_id=fresh.dataset, contract_revision_id=fresh.contract_rev, state="QUEUED",
                    dataset_hash=h(), grader_hash=h(), config_hash=h(), environment={}, requested_by=fresh.maker)
        for kind, extra in (("SHADOW", dict(write_count=1)), ("REPLAY", dict(replay_marker=False)),
                            ("OFFLINE", dict(replay_marker=True))):
            with c.transaction(force_rollback=True):
                with pytest.raises(errors.CheckViolation):
                    ins(c, "eval_runs", id=u(), kind=kind, **base, **extra)
        ins(c, "eval_runs", id=u(), kind="REPLAY", replay_marker=True, **base)


def test_eval_case_split_names_follow_the_data_model(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):
            ins(c, "eval_cases", tenant_id=fresh.tenant, id=u(), dataset_id=fresh.dataset, case_key="x", split="TRAIN",
                input_ref=fresh.artifact, expected={}, assertions={})


def test_entity_revisions_accept_only_verified_values(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.CheckViolation):
            ins(c, "entity_revisions", tenant_id=fresh.tenant, entity_id=fresh.entity, revision_no=2, value={}, value_hash=h(),
                provenance={}, verification_state="UNVERIFIED", lifecycle="CURRENT")


def test_contract_revision_is_editable_while_draft_and_frozen_once_published(env, fresh):
    with adm(env) as c:
        rev = u()
        ins(c, "contract_revisions", tenant_id=fresh.tenant, id=rev, contract_id=fresh.contract, revision_no=2, state="DRAFT",
            input_schema={}, output_schema={}, business_assertions={}, budgets={}, default_mode="shadow", approval_policy={},
            evaluation_requirements={}, step_graph={}, prompt_version_id=fresh.prompt, model_profile_id=fresh.profile,
            policy_version_id=fresh.policy, privacy_version_id=fresh.privacy)
        c.execute("UPDATE contract_revisions SET budgets = '{\"tokens\": 5}', revision = revision + 1 WHERE id = %s", (rev,))
        with pytest.raises(errors.CheckViolation):  # PUBLISHED needs a publication time and a content hash
            c.execute("UPDATE contract_revisions SET state = 'PUBLISHED' WHERE id = %s", (rev,))
    # fresh.contract_rev was seeded as PUBLISHED, so every change is rejected
    for stmt in ("UPDATE contract_revisions SET budgets = '{}' WHERE id = %s", "UPDATE contract_revisions SET revision = revision + 1 WHERE id = %s",
                 "DELETE FROM contract_revisions WHERE id = %s"):
        with adm(env) as c:
            with pytest.raises(errors.IntegrityError):
                c.execute(stmt, (fresh.contract_rev,))


def test_composite_keys_forbid_references_to_another_tenants_parent(env, fresh):
    with adm(env) as c:
        with pytest.raises(errors.ForeignKeyViolation):  # a step of tenant "fresh" under a plan of tenant A
            ins(c, "steps", tenant_id=fresh.tenant, id=u(), run_id=env.A.run, plan_revision_no=1, step_no=9, kind="READ",
                state="PENDING")
    with adm(env) as c:
        with pytest.raises(errors.ForeignKeyViolation):
            ins(c, "memberships", tenant_id=fresh.tenant, id=u(), principal_id=env.A.maker, role_key="x", status="ACTIVE",
                granted_by=fresh.checker)
    with adm(env) as c:
        with pytest.raises(errors.ForeignKeyViolation):
            ins(c, "contract_revision_capabilities", tenant_id=fresh.tenant, contract_revision_id=fresh.contract_rev,
                capability_id=env.A.write_cap)
    assert uuid.UUID(str(fresh.tenant)) != env.A.tenant

"""Activation on the production schema as the real roles (TASK-37, T17, T09, T23).

An activation binds the exact workflow revision, capability, connector, model, prompt, policy, privacy and
holdout evaluation evidence through a complete dependency vector. Material changes, expiry and revocation make
`require_active_activation` refuse at once (synchronous version check) and the stores invalidate the dependents.
Synthetic data only.
"""

import functools
import threading
import time
import uuid

import psycopg
import pytest
from evaldb import (
    SPLIT_DEV,
    SPLIT_HOLDOUT,
    activation_stores,
    connector,
    ctx_of,
    declared_thresholds,
    in_future,
    prepare_world,
    register,
    run_eval,
)

from relayforge.application.activation import (
    ActivatorNotAuthorized,
    EvidenceNotEligible,
    IncompleteDependencyVector,
)
from relayforge.domain.activation import ActivationStatus
from relayforge.domain.errors import (
    ActivationRequired,
    ActivationStale,
    RevisionConflict,
    StateConflict,
)
from relayforge.infrastructure.activation import PublishRequest, require_active_activation
from relayforge.infrastructure.db.tenant_context import tenant_transaction

pytestmark = pytest.mark.requires_db


class World:
    def __init__(self, env, tenant):  # type: ignore[no-untyped-def]
        self.env, self.t = env, prepare_world(env, tenant)
        self.api, self.worker = activation_stores(env)
        self.ds = register(env, tenant)
        self.run_id, _ = run_eval(env, tenant, self.ds, thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,))
        self.ctx = ctx_of(tenant, tenant.checker)  # the activator: not the evaluation author (tenant.maker)

    @functools.cached_property
    def dev_run(self):  # type: ignore[no-untyped-def]
        return run_eval(self.env, self.t, self.ds, thresholds=declared_thresholds(), splits=(SPLIT_DEV,))[0]

    @functools.cached_property
    def blocked_run(self):  # type: ignore[no-untyped-def]
        """No external measurements: the verdict is INCONCLUSIVE (EVAL-35)."""
        return run_eval(self.env, self.t, self.ds, thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,),
                        external={})[0]

    def publish(self, run=None, ctx=None, expires=None):  # type: ignore[no-untyped-def]
        return self.api.publish(ctx or self.ctx, PublishRequest(self.t.contract_rev, run or self.run_id,
                                                                 expires or in_future()))

    def admin(self, sql, params=()):  # type: ignore[no-untyped-def]
        with psycopg.connect(self.env.dsn["rf_admin"]) as c:
            rows = c.execute(sql, params)
            out = rows.fetchall() if rows.description else None
            c.commit()
            return out

    def require(self, mode="live", role="rf_worker", now=None):  # type: ignore[no-untyped-def]
        with connector(self.env, role)() as conn, tenant_transaction(conn, self.t.tenant):
            return require_active_activation(conn, self.t.tenant, self.t.contract_rev, mode, now=now)

    def status(self, act_id):  # type: ignore[no-untyped-def]
        return self.admin("SELECT status, stale_reason FROM activations WHERE id = %s", (act_id,))[0]


@pytest.fixture()
def world(env, fresh):  # type: ignore[no-untyped-def]
    return World(env, fresh)


def test_publish_binds_every_required_revision_and_evidence(world):  # type: ignore[no-untyped-def]
    pub = world.publish()
    row = world.admin("SELECT manifest, manifest_hash, version_vector, status, approver_principal_id, eval_run_id, "
                      "scope FROM activations WHERE id = %s", (pub.activation_id,))[0]
    manifest, _, vector, status, approver, eval_run, scope = row
    assert status == "ACTIVE" and approver == world.t.checker and eval_run == world.run_id
    assert bytes(row[1]) == pub.manifest_hash
    assert {e["dep_type"] for e in vector["entries"]} == {
        "CONTRACT", "CAPABILITY", "CONNECTOR", "MODEL_PROFILE", "PROMPT", "POLICY", "PRIVACY"}
    assert manifest["workflow_revision"]["id"] == str(world.t.contract_rev)
    assert manifest["capabilities"][0]["id"] == str(world.t.write_cap)
    assert manifest["connectors"][0]["config_hash"] and manifest["thresholds"]["hash"] and manifest["dataset"]["content_hash"]
    assert scope["capability_ids"] == [str(world.t.write_cap)]
    caps = world.admin("SELECT capability_id FROM activation_capabilities WHERE activation_id = %s", (pub.activation_id,))
    assert [c[0] for c in caps] == [world.t.write_cap]
    assert world.admin("SELECT state, current_revision_no FROM dependency_versions WHERE dep_type = 'ACTIVATION' "
                       "AND dep_id = %s", (pub.activation_id,)) == [("CURRENT", 1)]
    got = world.require()
    assert got is not None and got.activation_id == pub.activation_id and got.manifest_hash == pub.manifest_hash
    assert world.require(mode="shadow") is None and world.require(mode="dry_run") is None  # no activation needed
    assert world.admin("SELECT count(*) FROM audit_events WHERE event_type = 'activation.published' AND tenant_id = %s",
                       (world.t.tenant,))[0][0] == 1


def test_live_mode_without_an_activation_is_refused(world):  # type: ignore[no-untyped-def]
    with connector(world.env, "rf_worker")() as conn, tenant_transaction(conn, world.t.tenant):
        with pytest.raises(ActivationRequired):  # a contract revision that no activation names
            require_active_activation(conn, world.t.tenant, uuid.uuid4(), "live")
    with pytest.raises(ActivationStale):  # the seeded activation row is REVOKED, which is not effective
        world.require()


@pytest.mark.parametrize("which,reason", [
    ("dev_run", "NO_HOLDOUT_EVIDENCE"),          # a development run never feeds an activation
    ("blocked_run", "VERDICT_INCONCLUSIVE"),  # unmeasured gates, so no pass
])
def test_evidence_that_is_not_a_passing_holdout_run_is_rejected(world, which, reason):  # type: ignore[no-untyped-def]
    with pytest.raises(EvidenceNotEligible) as err:
        world.publish(run=getattr(world, which))
    assert reason in err.value.reasons
    assert world.admin("SELECT count(*) FROM activations WHERE tenant_id = %s AND id <> %s",
                       (world.t.tenant, world.t.activation))[0][0] == 0


def test_the_evaluation_author_cannot_activate_their_own_evidence(world):  # type: ignore[no-untyped-def]
    world.admin("INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, status, granted_by) "
                "VALUES (%s, gen_random_uuid(), %s, 'activation:publish', 'contract', 'ACTIVE', %s)",
                (world.t.tenant, world.t.maker, world.t.checker))
    with pytest.raises(EvidenceNotEligible) as err:
        world.publish(ctx=ctx_of(world.t, world.t.maker))
    assert "ACTIVATOR_IS_EVALUATION_AUTHOR" in err.value.reasons


def test_an_activator_without_the_permission_is_refused(world):  # type: ignore[no-untyped-def]
    with pytest.raises(ActivatorNotAuthorized):
        world.publish(ctx=ctx_of(world.t, world.t.requester))  # a SERVICE principal holding no grant
    world.admin("UPDATE grants SET status = 'REVOKED', revoked_at = now() WHERE tenant_id = %s AND principal_id = %s",
                (world.t.tenant, world.t.checker))
    with pytest.raises(ActivatorNotAuthorized):
        world.publish()


@pytest.mark.parametrize("dep_type,dep_attr", [
    ("CONTRACT", "contract"), ("CONNECTOR", "connector"), ("CAPABILITY", "write_cap"), ("MODEL_PROFILE", "profile"),
    ("PROMPT", "prompt"), ("PRIVACY", "privacy"),
])
def test_a_missing_dependency_version_makes_the_vector_incomplete_and_nothing_is_stored(world, dep_type, dep_attr):  # type: ignore[no-untyped-def]
    world.admin("DELETE FROM dependency_versions WHERE tenant_id = %s AND dep_type = %s", (world.t.tenant, dep_type))
    with pytest.raises(IncompleteDependencyVector) as err:
        world.publish()
    assert any(p.startswith(dep_type) for p in err.value.problems)
    assert world.admin("SELECT count(*) FROM activations WHERE tenant_id = %s AND id <> %s",
                       (world.t.tenant, world.t.activation))[0][0] == 0


def test_a_past_expiry_and_a_duplicate_manifest_are_refused(world):  # type: ignore[no-untyped-def]
    with pytest.raises(StateConflict):
        world.publish(expires=in_future(-1))
    pub = world.publish()
    with pytest.raises(StateConflict):  # same manifest while one is ACTIVE
        world.publish(expires=world.admin("SELECT expires_at FROM activations WHERE id = %s", (pub.activation_id,))[0][0])


MATERIAL = [
    ("CONNECTOR", "connector", 2, None),
    ("CAPABILITY", "write_cap", 2, None),
    ("MODEL_PROFILE", "profile", 2, None),
    ("PROMPT", "prompt", 2, None),
    ("POLICY", "policy", 2, None),
    ("PRIVACY", "privacy", 2, None),
    ("CONTRACT", "contract", 2, None),
]


@pytest.mark.parametrize("dep_type,attr,rev,rid", MATERIAL)
def test_a_material_change_invalidates_activation_approvals_and_signals_runs(world, dep_type, attr, rev, rid):  # type: ignore[no-untyped-def]
    pub = world.publish()
    before = world.admin("SELECT status FROM approvals WHERE id = %s", (world.t.approval,))[0][0]
    assert before == "PENDING"
    stale = world.api.record_dependency_change(ctx_of(world.t, world.t.checker), dep_type, getattr(world.t, attr),
                                               new_revision_no=rev)
    assert stale == [pub.activation_id]
    status, reason = world.status(pub.activation_id)
    assert status == "STALE" and dep_type in reason  # the stale reason names the changed dependency
    with pytest.raises(ActivationStale):
        world.require()  # refused at the next admission or claim
    assert world.admin("SELECT status, reason_code FROM approvals WHERE id = %s", (world.t.approval,))[0] == (
        "REVOKED", "DEPENDENCY_CHANGED")
    assert world.admin("SELECT count(*) FROM approval_decisions WHERE approval_id = %s AND decision = 'INVALIDATE'",
                       (world.t.approval,))[0][0] == 1
    assert world.admin("SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'SIGNAL_INVALIDATION' AND run_id = %s",
                       (world.t.tenant, world.t.run))[0][0] >= 1
    assert world.admin("SELECT state FROM dependency_versions WHERE dep_type = 'ACTIVATION' AND dep_id = %s",
                       (pub.activation_id,))[0][0] == "REVOKED"
    assert world.admin("SELECT count(*) FROM tenant_events WHERE tenant_id = %s AND subject_id = %s",
                       (world.t.tenant, pub.activation_id))[0][0] == 2  # published, then changed
    # A stale activation is never revived (STM-X-09): a new publication is a new row.
    with pytest.raises((IncompleteDependencyVector, StateConflict)):
        world.publish()  # fails closed: the bound dependency is no longer current, so no new activation is made


def test_a_dependency_changed_behind_the_stores_back_is_refused_synchronously_then_swept(world):  # type: ignore[no-untyped-def]
    pub = world.publish()
    world.admin("INSERT INTO context_envelopes (tenant_id, id, run_id, plan_revision_no, envelope_hash, dependency_vector, "
                "dependency_vector_hash, composition, token_budget, estimated_input_tokens, input_tokens) "
                "VALUES (%s, gen_random_uuid(), %s, 1, sha256(gen_random_uuid()::text::bytea), %s::jsonb, sha256(gen_random_uuid()::text::bytea), '{}', 100, 10, 10)",
                (world.t.tenant, world.t.run,
                 '{"entries":[{"dep_type":"POLICY","dep_id":"' + str(world.t.policy) + '","revision_no":1}],"revocation_epoch":1}'))
    # A publisher bumps only dependency_versions. No store call, no sweep yet.
    world.admin("UPDATE dependency_versions SET current_revision_no = 2 WHERE tenant_id = %s AND dep_type = 'POLICY'",
                (world.t.tenant,))
    world.admin("INSERT INTO invalidation_log (tenant_id, id, dep_type, dep_id, new_revision_no, cause_type) "
                "VALUES (%s, gen_random_uuid(), 'POLICY', %s, 2, 'TEST')", (world.t.tenant, world.t.policy))
    assert world.status(pub.activation_id)[0] == "ACTIVE"  # the stored status lags
    with pytest.raises(ActivationStale, match="policy_version|POLICY"):
        world.require()  # the effective status does not (INV-15)
    res = world.worker.sweep(ctx_of(world.t))
    assert res.stale == 1 and res.envelopes_invalidated >= 1
    assert world.status(pub.activation_id)[0] == "STALE"
    assert world.admin("SELECT count(*) FROM context_envelopes WHERE tenant_id = %s AND invalidated_at IS NOT NULL "
                       "AND invalidation_reason LIKE 'changed: POLICY%%'", (world.t.tenant,))[0][0] == 1
    assert world.admin("SELECT count(*) FROM invalidation_log WHERE tenant_id = %s AND processed_at IS NULL",
                       (world.t.tenant,))[0][0] == 0


def test_a_revoked_connector_revision_makes_the_activation_stale(world):  # type: ignore[no-untyped-def]
    pub = world.publish()
    world.admin("UPDATE connector_revisions SET lifecycle_state = 'REVOKED', revoked_at = now(), revoked_by = %s, "
                "revoke_reason = 'test' WHERE tenant_id = %s", (world.t.checker, world.t.tenant))
    with pytest.raises(ActivationStale, match="revoked"):
        world.require()
    assert world.worker.sweep(ctx_of(world.t)).stale == 1
    assert world.status(pub.activation_id)[0] == "STALE"


def test_expiry_blocks_at_once_and_the_sweep_records_it_without_an_epoch_bump(world):  # type: ignore[no-untyped-def]
    pub = world.publish(expires=in_future(1))
    later = in_future(2)
    with pytest.raises(ActivationStale, match="EXPIRED"):
        world.require(now=later)
    epoch_before = world.admin("SELECT revocation_epoch FROM tenants WHERE id = %s", (world.t.tenant,))[0][0]
    _, worker = activation_stores(world.env, clock=lambda: later)
    assert worker.sweep(ctx_of(world.t)).expired == 1
    assert world.status(pub.activation_id)[0] == "EXPIRED"
    assert world.admin("SELECT revocation_epoch FROM tenants WHERE id = %s", (world.t.tenant,))[0][0] == epoch_before
    assert world.admin("SELECT status FROM approvals WHERE id = %s", (world.t.approval,))[0][0] == "REVOKED"


def test_explicit_revocation_bumps_the_epoch_and_invalidates_dependents(world):  # type: ignore[no-untyped-def]
    pub = world.publish()
    epoch = world.admin("SELECT revocation_epoch FROM tenants WHERE id = %s", (world.t.tenant,))[0][0]
    with pytest.raises(RevisionConflict):
        world.api.revoke(world.ctx, pub.activation_id, 99, "wrong revision")
    out = world.api.revoke(world.ctx, pub.activation_id, 1, "policy owner withdrew the activation")
    assert out.status == "REVOKED"
    row = world.admin("SELECT status, revoked_by, revoked_at, revoke_reason, revision FROM activations WHERE id = %s",
                      (pub.activation_id,))[0]
    assert row[0] == "REVOKED" and row[1] == world.t.checker and row[2] is not None and row[4] == 2
    assert world.admin("SELECT revocation_epoch FROM tenants WHERE id = %s", (world.t.tenant,))[0][0] == epoch + 1
    assert world.admin("SELECT revocation_epoch, state FROM dependency_versions WHERE dep_type = 'ACTIVATION' AND dep_id = %s",
                       (pub.activation_id,))[0] == (2, "REVOKED")
    assert world.admin("SELECT status FROM approvals WHERE id = %s", (world.t.approval,))[0][0] == "REVOKED"
    with pytest.raises(ActivationStale):
        world.require()
    with pytest.raises(StateConflict):
        world.api.revoke(world.ctx, pub.activation_id, 2, "again")  # REVOKED is terminal


def test_revocation_needs_a_reason_and_the_revoke_permission(world):  # type: ignore[no-untyped-def]
    pub = world.publish()
    with pytest.raises(ActivatorNotAuthorized):
        world.api.revoke(world.ctx, pub.activation_id, 1, "  ")
    with pytest.raises(ActivatorNotAuthorized):
        world.api.revoke(ctx_of(world.t, world.t.requester), pub.activation_id, 1, "no grant")
    assert world.status(pub.activation_id)[0] == "ACTIVE"


def test_the_worker_role_cannot_publish_or_revoke(world):  # type: ignore[no-untyped-def]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        world.worker.publish(world.ctx, PublishRequest(world.t.contract_rev, world.run_id, in_future()))


def test_revocation_before_the_claim_blocks_it_and_after_the_claim_waits_for_it(world):  # type: ignore[no-untyped-def]
    """EVAL-25. The claim transaction holds a share lock on the activation, so a revoke waits for the claim to commit.
    A revoke committed first makes the claim refuse."""
    pub = world.publish()
    done: list[object] = []
    with connector(world.env, "rf_worker")() as claim, tenant_transaction(claim, world.t.tenant):
        assert require_active_activation(claim, world.t.tenant, world.t.contract_rev, "live") is not None

        def revoke() -> None:
            done.append(world.api.revoke(world.ctx, pub.activation_id, 1, "revoked during a claim"))

        th = threading.Thread(target=revoke)
        th.start()
        time.sleep(0.8)
        assert th.is_alive() and not done  # the revoke waits for the claim transaction
    th.join(10)
    assert done and world.status(pub.activation_id)[0] == "REVOKED"
    with pytest.raises(ActivationStale):  # a claim that starts after the revoke is refused
        world.require()


def test_enforcement_fails_closed_when_the_transaction_is_not_scoped_to_the_tenant(world):  # type: ignore[no-untyped-def]
    world.publish()
    with connector(world.env, "rf_worker")() as conn, conn.transaction():
        with pytest.raises(ActivationStale):
            require_active_activation(conn, world.t.tenant, world.t.contract_rev, "live")


def test_another_tenants_activation_never_satisfies_this_tenant(env, fresh, world):  # type: ignore[no-untyped-def]
    world.publish()
    from dbseed import seed_tenant  # noqa: PLC0415

    with psycopg.connect(env.dsn["rf_admin"]) as c:
        other = seed_tenant(c, "z")
        c.commit()
    with connector(env, "rf_worker")() as conn, tenant_transaction(conn, other.tenant):
        with pytest.raises(ActivationStale):  # its own seeded activation is not effective, and ours does not count
            require_active_activation(conn, other.tenant, other.contract_rev, "live")
        with pytest.raises(ActivationRequired):  # even asking for the other tenant's contract revision id
            require_active_activation(conn, other.tenant, world.t.contract_rev, "live")


def test_effective_status_reports_the_domain_status(world):  # type: ignore[no-untyped-def]
    pub = world.publish()
    assert world.api.effective_status(world.ctx, pub.activation_id) == (ActivationStatus.ACTIVE, [])
    world.admin("UPDATE dependency_versions SET current_revision_no = 3 WHERE tenant_id = %s AND dep_type = 'PROMPT'",
                (world.t.tenant,))
    status, changed = world.api.effective_status(world.ctx, pub.activation_id)
    assert status is ActivationStatus.STALE and changed


def test_a_holdout_result_older_than_the_declaration_is_refused(world):  # type: ignore[no-untyped-def]
    """B3-02: any holdout result of the dataset that predates the declaration voids the evidence."""
    done = world.admin("UPDATE eval_results SET created_at = '2019-06-01T00:00:00Z' WHERE tenant_id = %s AND id = "
                       "(SELECT id FROM eval_results WHERE tenant_id = %s AND eval_run_id = %s LIMIT 1) RETURNING id",
                       (world.t.tenant, world.t.tenant, world.run_id))
    assert len(done) == 1
    with pytest.raises(EvidenceNotEligible) as err:
        world.publish()
    assert "HOLDOUT_RUN_BEFORE_DECLARATION" in err.value.reasons


def test_a_dataset_without_a_recorded_independent_review_cannot_back_an_activation(env, fresh):  # type: ignore[no-untyped-def]
    """B3-08, EVAL-04: the committed dataset records no reviewer, so activation stays blocked."""
    t = prepare_world(env, fresh)
    api, _ = activation_stores(env)
    ds = register(env, t, reviewed=False)
    run_id, report = run_eval(env, t, ds, thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,), reviewed=False)
    assert report["decision_inputs"]["verdict"] == "PASS"  # every measured and attested gate passes
    with pytest.raises(EvidenceNotEligible) as err:
        api.publish(ctx_of(t, t.checker), PublishRequest(t.contract_rev, run_id, in_future()))
    assert err.value.reasons == ("NO_INDEPENDENT_REVIEWER",)

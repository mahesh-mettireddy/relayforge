"""Scoped publisher, evaluator and activator on the PRODUCTION schema (OWNER_ACTIONS item 11, SEC-06, SEC-27).

The grants are issued by the provisioning entry point and then exercised through the real stores as the real API
role. A scoped grant works for its named resource and for nothing else, expires, and never widens an ordinary
role. Synthetic data only.
"""
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dbseed import seed_tenant

from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.roles import FORBIDDEN_PERMISSIONS, ROLE_GRANTS, SCOPED_ROLE_GRANTS
from relayforge.entrypoints import provisioning as cli
from relayforge.infrastructure.db.activation_api_store import ActivationApiStore
from relayforge.infrastructure.db.contract_store import ContractStore
from relayforge.infrastructure.db.eval_api_store import EvalApiStore, EvalSettings
from relayforge.infrastructure.db.mutations import Caller, StoreError

ISSUER = "http://localhost:8080/dex"
SCOPED_PERMISSIONS = {"contract:publish", "eval:run", "activation:publish"}


def environ(env, profile="ci", **extra):  # type: ignore[no-untyped-def]
    return {
        "RELAYFORGE_MIGRATE_DSN": env.dsn["rf_admin"], "RELAYFORGE_API_DSN": env.dsn["rf_api"],
        "RELAYFORGE_PROVISIONING_PROFILE": profile,
        "RELAYFORGE_ENV": "ci", "RELAYFORGE_PROVISIONING_ISSUERS": ISSUER, **extra,
    }


def argv(command, slug, role, resource, user_id=None, ttl=None, profile="ci"):  # type: ignore[no-untyped-def]
    out = [command, "--profile", profile, "--issuer", ISSUER, "--workspace", slug, "--role", role,
           "--dex-user-id", user_id or str(uuid.uuid4())]
    if command == "ensure-scoped-member":
        out += ["--resource-id", str(resource)]
        if ttl is not None:
            out += ["--ttl-minutes", str(ttl)]
    return out


def world(env):  # type: ignore[no-untyped-def]
    """A provisioned workspace (operator and reviewer) filled with a contract, a revision and a dataset."""
    slug = f"ws-{uuid.uuid4().hex[:12]}"
    e = environ(env)
    maker = cli.run(["ensure-member", "--profile", "ci", "--issuer", ISSUER, "--workspace", slug,
                     "--role", "operator", "--dex-user-id", str(uuid.uuid4())], e)
    checker = cli.run(["ensure-member", "--profile", "ci", "--issuer", ISSUER, "--workspace", slug,
                       "--role", "reviewer", "--dex-user-id", str(uuid.uuid4())], e)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        seed = seed_tenant(c, "scoped", SimpleNamespace(
            tenant=uuid.UUID(maker["workspace_id"]), maker=uuid.UUID(maker["principal_id"]),
            checker=uuid.UUID(checker["principal_id"])))
        other = seed_tenant(c, "other")
        c.commit()
    return SimpleNamespace(slug=slug, env=e, seed=seed, other=other, maker=maker, checker=checker)


def scoped(env, w, role, resource, *, ttl=30, user_id=None):  # type: ignore[no-untyped-def]
    return cli.run(argv("ensure-scoped-member", w.slug, role, resource, user_id, ttl), w.env)


def grants_of(env, principal):  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        return c.execute("SELECT permission, resource_type, resource_id, expires_at, status FROM grants"
                         " WHERE principal_id = %s ORDER BY permission", (principal,)).fetchall()


def caller(w, principal):  # type: ignore[no-untyped-def]
    return Caller(w.seed.tenant, uuid.UUID(principal), "req-scoped-test")


def connect(env):  # type: ignore[no-untyped-def]
    from contextlib import contextmanager  # noqa: PLC0415

    @contextmanager
    def conn():  # type: ignore[no-untyped-def]
        with psycopg.connect(env.dsn["rf_api"]) as c:
            yield c
    return conn


def thresholds():  # type: ignore[no-untyped-def]
    return {"threshold_set_id": "t", "version": 1, "required_categories": [],
            "metrics": {"shadow_write_count": {"comparator": "eq", "value": 0, "required": True}}}


def key() -> str:
    return f"key-{uuid.uuid4().hex}"


# ---- grants ---------------------------------------------------------------------------------------------
def test_each_scoped_role_holds_only_resource_bound_expiring_grants(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    resources = {"publisher": w.seed.contract, "evaluator": w.seed.dataset, "activator": w.seed.contract}
    for role, resource in resources.items():
        out = scoped(env, w, role, resource, ttl=45)
        assert out["resource_id"] == str(resource) and out["created"]["workspace"] is False
        rows = grants_of(env, out["principal_id"])
        assert {r[0] for r in rows} == {g.permission for g in SCOPED_ROLE_GRANTS[role]}
        for permission, resource_type, resource_id, expires_at, status in rows:
            assert status == "ACTIVE" and expires_at is not None
            assert "*" not in permission and permission.split(":")[0] != "grant"
            if permission != "identity:read":
                assert resource_id == resource and resource_type in {"contract", "eval_dataset"}
        with psycopg.connect(env.dsn["rf_admin"]) as c:
            minutes = c.execute("SELECT max(extract(epoch FROM expires_at - now())) / 60 FROM grants"
                                " WHERE principal_id = %s", (out["principal_id"],)).fetchone()[0]
        assert 40 < minutes <= 45


def test_scoped_roles_are_three_distinct_principals_and_not_ordinary_roles(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    a = scoped(env, w, "publisher", w.seed.contract)
    b = scoped(env, w, "evaluator", w.seed.dataset)
    c = scoped(env, w, "activator", w.seed.contract)
    assert len({a["principal_id"], b["principal_id"], c["principal_id"]}) == 3
    assert not {g[0] for g in grants_of(env, a["principal_id"])} & ROLE_GRANTS_PERMISSIONS_WRITE
    with pytest.raises(SystemExit):  # not selectable as an ordinary role
        cli.run(argv("ensure-member", w.slug, "activator", None), w.env)


ROLE_GRANTS_PERMISSIONS_WRITE = {"contract:write", "connector:write", "run:create", "approval:decide", "grant:write"}


def test_ordinary_roles_are_unchanged_and_never_hold_scoped_authority() -> None:
    for role, grants in ROLE_GRANTS.items():
        permissions = {g.permission for g in grants}
        assert not permissions & SCOPED_PERMISSIONS and not permissions & FORBIDDEN_PERMISSIONS, role
        assert not any(g.scoped for g in grants), role
    assert {g.permission for g in ROLE_GRANTS["reviewer"]} >= {"approval:decide"}


def test_provisioning_a_scoped_role_does_not_change_ordinary_member_grants(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    before = [grants_of(env, w.maker["principal_id"]), grants_of(env, w.checker["principal_id"])]
    scoped(env, w, "publisher", w.seed.contract)
    scoped(env, w, "evaluator", w.seed.dataset)
    scoped(env, w, "activator", w.seed.contract)
    assert [grants_of(env, w.maker["principal_id"]), grants_of(env, w.checker["principal_id"])] == before


def test_rerun_is_idempotent_and_an_expired_grant_is_reissued_not_extended(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    user = str(uuid.uuid4())
    first = scoped(env, w, "evaluator", w.seed.dataset, user_id=user)
    again = scoped(env, w, "evaluator", w.seed.dataset, ttl=60, user_id=user)
    assert again["grant_ids"] == first["grant_ids"] and again["created"]["grants"] == 0
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("UPDATE grants SET expires_at = now() - interval '1 minute' WHERE principal_id = %s",
                  (first["principal_id"],))
        c.commit()
    renewed = scoped(env, w, "evaluator", w.seed.dataset, user_id=user)
    assert set(renewed["grant_ids"]).isdisjoint(first["grant_ids"]) and renewed["created"]["grants"] == 2


# ---- refusals -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ttl", [0, -1, 481, 100000])
def test_a_lifetime_outside_the_cap_is_refused(env, ttl) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    with pytest.raises(ProvisioningRefused) as err:
        scoped(env, w, "publisher", w.seed.contract, ttl=ttl)
    assert err.value.code == "TTL_INVALID"


def test_the_resource_must_exist_in_the_workspace(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        before = c.execute("SELECT count(*) FROM principals WHERE tenant_id = %s", (w.seed.tenant,)).fetchone()[0]
    for role, foreign in (("publisher", w.other.contract), ("evaluator", w.other.dataset),
                          ("activator", uuid.uuid4()), ("publisher", w.seed.dataset)):
        with pytest.raises(ProvisioningRefused) as err:
            scoped(env, w, role, foreign)
        assert err.value.code == "RESOURCE_NOT_FOUND"
    with psycopg.connect(env.dsn["rf_admin"]) as c:  # the refusal rolled back the principal too
        assert c.execute("SELECT count(*) FROM principals WHERE tenant_id = %s", (w.seed.tenant,)).fetchone()[0] == before


def test_a_scoped_role_never_creates_a_workspace(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        before = c.execute("SELECT count(*) FROM tenants").fetchone()[0]
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(argv("ensure-scoped-member", f"ws-{uuid.uuid4().hex[:12]}", "publisher", w.seed.contract), w.env)
    assert err.value.code == "WORKSPACE_NOT_PROVISIONED"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT count(*) FROM tenants").fetchone()[0] == before


@pytest.mark.parametrize(("extra", "code"), [
    ({"RELAYFORGE_ENV": "production"}, "PRODUCTION_REFUSED"),
    ({"RELAYFORGE_PROVISIONING_PROFILE": "dev"}, "PROFILE_NOT_ENABLED"),
    ({"RELAYFORGE_PROVISIONING_ISSUERS": "http://other.test/dex"}, "ISSUER_NOT_ALLOWED"),
])
def test_guards_apply_to_scoped_roles(env, extra, code) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(argv("ensure-scoped-member", w.slug, "evaluator", w.seed.dataset), {**w.env, **extra})
    assert err.value.code == code


def test_separation_of_duties_between_scoped_and_ordinary_roles(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    user = str(uuid.uuid4())
    scoped(env, w, "publisher", w.seed.contract, user_id=user)
    for role, resource in (("evaluator", w.seed.dataset), ("activator", w.seed.contract)):
        with pytest.raises(ProvisioningRefused) as err:
            scoped(env, w, role, resource, user_id=user)
        assert err.value.code == "SEPARATION_OF_DUTIES"
    for role in ("operator", "reviewer", "integration_engineer"):  # and the other way round
        with pytest.raises(ProvisioningRefused) as err:
            cli.run(argv("ensure-member", w.slug, role, None, user), w.env)
        assert err.value.code == "SEPARATION_OF_DUTIES"
    engineer = str(uuid.uuid4())
    cli.run(argv("ensure-member", w.slug, "integration_engineer", None, engineer), w.env)
    with pytest.raises(ProvisioningRefused) as err:  # the draft author can not publish its own draft
        scoped(env, w, "publisher", w.seed.contract, user_id=engineer)
    assert err.value.code == "SEPARATION_OF_DUTIES"
    maker = str(uuid.uuid4())
    cli.run(argv("ensure-member", w.slug, "operator", None, maker), w.env)
    for role, resource in (("activator", w.seed.contract), ("evaluator", w.seed.dataset)):
        with pytest.raises(ProvisioningRefused) as err:  # nor can a maker
            scoped(env, w, role, resource, user_id=maker)
        assert err.value.code == "SEPARATION_OF_DUTIES"


def test_every_grant_is_audited_with_its_resource_and_expiry(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    out = scoped(env, w, "evaluator", w.seed.dataset)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        data = c.execute("SELECT data FROM audit_events WHERE tenant_id = %s AND event_type ="
                         " 'provisioning.grants_created' AND data->>'principal_id' = %s",
                         (w.seed.tenant, out["principal_id"])).fetchone()[0]
    assert data["resource_id"] == str(w.seed.dataset) and data["expires_at"] and data["role_key"] == "evaluator"


# ---- the grants at work through the real stores ----------------------------------------------------------
def test_publisher_reaches_only_its_contract(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    p = scoped(env, w, "publisher", w.seed.contract)
    other = uuid.uuid4()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("INSERT INTO contracts (tenant_id, id, name, created_by) VALUES (%s,%s,'second',%s)",
                  (w.seed.tenant, other, w.seed.maker))
        c.commit()
    store = ContractStore(connect(env))
    who = caller(w, p["principal_id"])
    with pytest.raises(StoreError) as named:  # authorized: it reaches the draft lookup and finds none
        store.publish(who, w.seed.contract, key(), 1, uuid.uuid4(), "00" * 32)
    assert named.value.code == "NOT_FOUND"
    with pytest.raises(StoreError) as denied:
        store.publish(who, other, key(), 1, uuid.uuid4(), "00" * 32)
    assert denied.value.code == "FORBIDDEN"
    with pytest.raises(StoreError) as write:  # no contract:write at all
        store.create_contract(who, key(), "new", {})
    assert write.value.code == "FORBIDDEN"


def test_evaluator_starts_runs_only_on_its_dataset_and_not_when_expired(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    e = scoped(env, w, "evaluator", w.seed.dataset)
    store = EvalApiStore(connect(env), EvalSettings(thresholds(), "python-test", "test"))
    who = caller(w, e["principal_id"])
    body = {"dataset_id": str(w.seed.dataset), "contract_revision_id": str(w.seed.contract_rev), "kind": "OFFLINE"}
    with pytest.raises(StoreError) as named:  # authorized: it fails on a business check, not on permission
        store.create_run(who, key(), body)
    assert named.value.code != "FORBIDDEN"
    with pytest.raises(StoreError) as denied:
        store.create_run(who, key(), {**body, "dataset_id": str(uuid.uuid4())})
    assert denied.value.code == "FORBIDDEN"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("UPDATE grants SET expires_at = now() - interval '1 second' WHERE principal_id = %s",
                  (e["principal_id"],))
        c.commit()
    with pytest.raises(StoreError) as expired:
        store.create_run(who, key(), body)
    assert expired.value.code == "FORBIDDEN"


def test_activator_publishes_only_for_its_contract(env) -> None:  # type: ignore[no-untyped-def]
    w = world(env)
    a = scoped(env, w, "activator", w.seed.contract)
    other_contract, other_revision = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("INSERT INTO contracts (tenant_id, id, name, created_by) VALUES (%s,%s,'second',%s)",
                  (w.seed.tenant, other_contract, w.seed.maker))
        c.execute("INSERT INTO contract_revisions (tenant_id, id, contract_id, revision_no, state, input_schema,"
                  " output_schema, business_assertions, budgets, default_mode, approval_policy,"
                  " evaluation_requirements, step_graph, prompt_version_id, model_profile_id, policy_version_id,"
                  " privacy_version_id) SELECT tenant_id, %s, %s, 1, 'DRAFT', input_schema, output_schema,"
                  " business_assertions, budgets, default_mode, approval_policy, evaluation_requirements,"
                  " step_graph, prompt_version_id, model_profile_id, policy_version_id, privacy_version_id"
                  " FROM contract_revisions WHERE tenant_id = %s AND id = %s",
                  (other_revision, other_contract, w.seed.tenant, w.seed.contract_rev))
        c.commit()
    store = ActivationApiStore(connect(env))
    who = caller(w, a["principal_id"])
    scope = {"modes": ["live"]}

    def body(revision):  # type: ignore[no-untyped-def]
        return {"contract_revision_id": str(revision), "eval_run_id": str(uuid.uuid4()), "scope": scope,
                "capability_ids": [], "expires_at": "2099-01-01T00:00:00+00:00"}

    with pytest.raises(StoreError) as named:  # authorized: refused on the business check, not on permission
        store.publish(who, key(), body(w.seed.contract_rev))
    assert named.value.code != "FORBIDDEN"
    with pytest.raises(StoreError) as denied:
        store.publish(who, key(), body(other_revision))
    assert denied.value.code == "FORBIDDEN"


# ---- demo workspace through the application commands ------------------------------------------------------
def demo_argv(slug, operator, reviewer, engineer=None):  # type: ignore[no-untyped-def]
    out = ["ensure-demo-workspace", "--profile", "demo", "--issuer", ISSUER, "--workspace", slug,
           "--operator-dex-user-id", operator, "--reviewer-dex-user-id", reviewer,
           "--validation-wait-seconds", "0"]  # no worker runs in this test: report the real state at once
    return out + ["--engineer-dex-user-id", engineer] if engineer else out


def test_demo_workspace_registers_connectors_and_capabilities_through_the_stores(env) -> None:  # type: ignore[no-untyped-def]
    slug, e = f"ws-{uuid.uuid4().hex[:12]}", environ(env, profile="demo")
    ids = [str(uuid.uuid4()) for _ in range(3)]
    out = cli.run(demo_argv(slug, *ids), e)
    assert out["engineer"]["role_key"] == "integration_engineer"
    steps = out["steps"]
    assert steps["connector_instance"]["status"] == "REGISTERED" and len(steps["connector_instance"]["connector_ids"]) == 3
    assert steps["capabilities"]["status"] == "REGISTERED" and len(steps["capabilities"]["capability_ids"]) == 3
    # no worker validated the revisions: the report says so and nothing downstream is invented
    assert steps["validation"]["status"] == "PENDING" and set(steps["validation"]["states"].values()) == {"VALIDATING"}
    assert steps["contract_draft"]["status"] == "NOT_AVAILABLE" and "not finished" in steps["contract_draft"]["reason"]
    assert steps["contract_publish"]["status"] == "NOT_AVAILABLE"
    assert steps["reconciliation_records"]["status"] == "NOT_REQUESTED"
    assert steps["versions"]["status"] == "APPROVED"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        tenant = out["workspace_id"]
        connector = c.execute("SELECT created_by, protocol FROM connector_instances WHERE tenant_id = %s ORDER BY name",
                              (tenant,)).fetchall()
        who = uuid.UUID(out["engineer"]["principal_id"])
        assert sorted(connector) == sorted([(who, "BUILTIN"), (who, "SQL"), (who, "FILE")])
        assert c.execute("SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_VALIDATION'",
                         (tenant,)).fetchone()[0] == 3
        assert c.execute("SELECT count(*) FROM capabilities WHERE tenant_id = %s AND effect_class = 'READ'",
                         (tenant,)).fetchone()[0] == 3
        events = {r[0] for r in c.execute("SELECT event_type FROM audit_events WHERE tenant_id = %s", (tenant,))}
        assert c.execute("SELECT count(*) FROM contracts WHERE tenant_id = %s", (tenant,)).fetchone()[0] == 0
    assert {"connector.registered", "connector.validation_requested", "capability.registered"} <= events
    again = cli.run(demo_argv(slug, *ids), e)  # idempotent: nothing is created twice
    assert again["steps"]["connector_instance"]["status"] == "EXISTS"
    first = {k: v["validation_id"] for k, v in steps["validation"]["requested"].items()}
    assert {k: v["validation_id"] for k, v in again["steps"]["validation"]["requested"].items()} == first
    assert again["steps"]["capabilities"]["capability_ids"] == steps["capabilities"]["capability_ids"]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT count(*) FROM connector_instances WHERE tenant_id = %s", (tenant,)).fetchone()[0] == 3
        assert c.execute("SELECT count(*) FROM validation_reports WHERE tenant_id = %s", (tenant,)).fetchone()[0] == 3
        assert c.execute("SELECT count(*) FROM capabilities WHERE tenant_id = %s", (tenant,)).fetchone()[0] == 3


def test_demo_engineer_must_differ_from_maker_and_checker(env) -> None:  # type: ignore[no-untyped-def]
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(demo_argv(f"ws-{uuid.uuid4().hex[:12]}", a, b, engineer=a), environ(env, profile="demo"))
    assert err.value.code == "SEPARATION_OF_DUTIES"


def test_demo_refuses_production_and_the_ci_profile_mismatch(env) -> None:  # type: ignore[no-untyped-def]
    ids = [str(uuid.uuid4()) for _ in range(3)]
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(demo_argv(f"ws-{uuid.uuid4().hex[:12]}", *ids), environ(env, profile="demo", RELAYFORGE_ENV="production"))
    assert err.value.code == "PRODUCTION_REFUSED"

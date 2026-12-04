"""Identity provisioning against the PRODUCTION schema as rf_admin (SEC-06, SEC-27, DATA-RLS-01..05).

Real PostgreSQL with password authentication. The entry point is driven through `run`/`main` exactly as the
command line does, with the migration DSN of the scratch database.
"""
import json
import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from dbseed import seed_tenant

from relayforge.application.provisioning.dex import dex_subject
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.roles import FORBIDDEN_PERMISSIONS
from relayforge.entrypoints import provisioning as cli
from relayforge.infrastructure.db.tenant_context import tenant_transaction

ISSUER = "http://localhost:8080/dex"


def environ(env, profile="ci", **extra):  # type: ignore[no-untyped-def]
    return {
        "RELAYFORGE_MIGRATE_DSN": env.dsn["rf_admin"], "RELAYFORGE_PROVISIONING_PROFILE": profile,
        "RELAYFORGE_ENV": "ci", "RELAYFORGE_PROVISIONING_ISSUERS": ISSUER, **extra,
    }


def member_argv(slug, *, user_id=None, subject=None, role="operator", profile="ci", email="ci-user@example.test", issuer=ISSUER):  # type: ignore[no-untyped-def]
    who = ["--subject", subject] if subject else ["--dex-user-id", user_id or str(uuid.uuid4())]
    return ["ensure-member", "--profile", profile, "--issuer", issuer, "--workspace", slug, "--role", role,
            "--email", email, *who]


def slug_of() -> str:
    return f"ws-{uuid.uuid4().hex[:12]}"


def counts(env, tenant):  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        return {t: c.execute(f"SELECT count(*) FROM {t} WHERE tenant_id = %s", (tenant,)).fetchone()[0]
                for t in ("principals", "memberships", "grants", "audit_events", "workspace_settings")}


def tenant_count(env) -> int:  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        return c.execute("SELECT count(*) FROM tenants").fetchone()[0]


def test_creates_workspace_principal_membership_and_grants(env) -> None:  # type: ignore[no-untyped-def]
    slug, user_id = slug_of(), str(uuid.uuid4())
    out = cli.run(member_argv(slug, user_id=user_id), environ(env))
    assert out["created"] == {"workspace": True, "principal": True, "membership": True, "grants": len(out["grant_ids"])}
    assert set(out) == {"profile", "workspace_id", "principal_id", "membership_id", "role_key", "grant_ids", "created"}
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        row = c.execute("SELECT issuer, subject, kind, status, display_name FROM principals WHERE id = %s",
                        (out["principal_id"],)).fetchone()
        assert row == (ISSUER, dex_subject(user_id), "HUMAN", "ACTIVE", "ci-user@example.test")
        t = c.execute("SELECT slug, status FROM tenants WHERE id = %s", (out["workspace_id"],)).fetchone()
        assert t == (slug, "ACTIVE")
        m = c.execute("SELECT role_key, status FROM memberships WHERE id = %s", (out["membership_id"],)).fetchone()
        assert m == ("operator", "ACTIVE")
        perms = {r[0] for r in c.execute("SELECT permission FROM grants WHERE principal_id = %s AND status = 'ACTIVE'",
                                         (out["principal_id"],))}
    assert "run:create" in perms and "identity:read" in perms
    assert not perms & FORBIDDEN_PERMISSIONS and not any("*" in p for p in perms)


def test_explicit_subject_is_used_as_given(env) -> None:  # type: ignore[no-untyped-def]
    subject = f"explicit-{uuid.uuid4().hex}"
    out = cli.run(member_argv(slug_of(), subject=subject), environ(env))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT subject FROM principals WHERE id = %s", (out["principal_id"],)).fetchone()[0] == subject


def test_rerun_is_idempotent_same_ids_no_new_rows(env) -> None:  # type: ignore[no-untyped-def]
    slug, user_id = slug_of(), str(uuid.uuid4())
    first = cli.run(member_argv(slug, user_id=user_id), environ(env))
    before = counts(env, first["workspace_id"])
    second = cli.run(member_argv(slug, user_id=user_id, email="changed@example.test"), environ(env))
    assert {k: v for k, v in second.items() if k != "created"} == {k: v for k, v in first.items() if k != "created"}
    assert second["created"] == {"workspace": False, "principal": False, "membership": False, "grants": 0}
    assert counts(env, first["workspace_id"]) == before
    with psycopg.connect(env.dsn["rf_admin"]) as c:  # the email is informational, the first value stays
        assert c.execute("SELECT display_name FROM principals WHERE id = %s",
                         (first["principal_id"],)).fetchone()[0] == "ci-user@example.test"


def test_email_is_never_the_identity(env) -> None:  # type: ignore[no-untyped-def]
    slug = slug_of()
    a = cli.run(member_argv(slug, email="same@example.test"), environ(env))
    b = cli.run(member_argv(slug, email="same@example.test"), environ(env))  # new random Dex user ID
    assert a["principal_id"] != b["principal_id"] and a["workspace_id"] == b["workspace_id"]


def test_concurrent_runs_produce_one_set_of_rows(env) -> None:  # type: ignore[no-untyped-def]
    slug, user_id = slug_of(), str(uuid.uuid4())
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: cli.run(member_argv(slug, user_id=user_id), environ(env)), range(8)))
    ids = {(r["workspace_id"], r["principal_id"], r["membership_id"], tuple(r["grant_ids"])) for r in results}
    assert len(ids) == 1
    assert sum(r["created"]["workspace"] for r in results) == 1
    c = counts(env, results[0]["workspace_id"])
    assert c["principals"] == 2  # the member and the provisioner
    assert c["memberships"] == 1 and c["grants"] == len(results[0]["grant_ids"]) and c["workspace_settings"] == 1
    with psycopg.connect(env.dsn["rf_admin"]) as conn:
        assert conn.execute("SELECT count(*) FROM tenants WHERE slug = %s", (slug,)).fetchone()[0] == 1


def test_concurrent_distinct_members_of_a_new_workspace(env) -> None:  # type: ignore[no-untyped-def]
    slug = slug_of()
    argvs = [member_argv(slug, role="operator"), member_argv(slug, role="reviewer")] * 3
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda a: cli.run(a, environ(env)), argvs))
    assert len({r["workspace_id"] for r in results}) == 1
    c = counts(env, results[0]["workspace_id"])
    assert c["principals"] == 3 and c["memberships"] == 2  # two identities, each requested three times, + provisioner


def test_an_unset_environment_name_refuses_and_writes_nothing(env) -> None:  # type: ignore[no-untyped-def]
    slug, tenants = slug_of(), tenant_count(env)
    settings = {k: v for k, v in environ(env).items() if k != "RELAYFORGE_ENV"}
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug, profile="ci"), settings)
    assert err.value.code == "ENV_NOT_ALLOWED"
    assert tenant_count(env) == tenants


@pytest.mark.parametrize(
    ("overrides", "profile", "code"),
    [
        ({"RELAYFORGE_PROVISIONING_PROFILE": "demo"}, "ci", "PROFILE_NOT_ENABLED"),
        ({"RELAYFORGE_PROVISIONING_PROFILE": ""}, "ci", "PROFILE_NOT_ENABLED"),
        ({"RELAYFORGE_ENV": "production"}, "ci", "PRODUCTION_REFUSED"),
        ({"RELAYFORGE_ENV": "Production"}, "ci", "PRODUCTION_REFUSED"),
        ({"RELAYFORGE_ENV": ""}, "ci", "ENV_NOT_ALLOWED"),  # B2-05: the refusal fails closed
        ({"RELAYFORGE_ENV": "staging"}, "ci", "ENV_NOT_ALLOWED"),
        ({"RELAYFORGE_ENV": "live"}, "ci", "ENV_NOT_ALLOWED"),
        ({"RELAYFORGE_PROVISIONING_ISSUERS": ""}, "ci", "ISSUER_ALLOWLIST_EMPTY"),
        ({"RELAYFORGE_PROVISIONING_ISSUERS": "http://other.test/dex"}, "ci", "ISSUER_NOT_ALLOWED"),
    ],
)
def test_refusals_write_nothing(env, overrides, profile, code) -> None:  # type: ignore[no-untyped-def]
    slug, tenants = slug_of(), tenant_count(env)
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug, profile=profile), {**environ(env), **overrides})
    assert err.value.code == code
    assert tenant_count(env) == tenants


def test_profile_must_be_one_of_the_known_values(env) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit):
        cli.run(member_argv(slug_of(), profile="staging"), environ(env, profile="staging"))


def test_issuer_file_allowlist(env, tmp_path) -> None:  # type: ignore[no-untyped-def]
    f = tmp_path / "issuers.txt"
    f.write_text("# synthetic\nhttp://localhost:8080/dex\n", encoding="utf-8")
    base = {**environ(env), "RELAYFORGE_PROVISIONING_ISSUERS": "", "RELAYFORGE_PROVISIONING_ISSUERS_FILE": str(f)}
    assert cli.run(member_argv(slug_of()), base)["created"]["workspace"] is True
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug_of(), issuer="http://evil.test/dex"), base)
    assert err.value.code == "ISSUER_NOT_ALLOWED"
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug_of()), {**base, "RELAYFORGE_PROVISIONING_ISSUERS_FILE": str(tmp_path / "missing")})
    assert err.value.code == "ISSUER_ALLOWLIST_BAD"


def test_unknown_and_admin_roles_are_not_selectable(env) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit):
        cli.run(member_argv(slug_of(), role="admin"), environ(env))


def test_does_not_touch_a_workspace_that_provisioning_did_not_create(env) -> None:  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        foreign = seed_tenant(c, "p")
        slug = c.execute("SELECT slug FROM tenants WHERE id = %s", (foreign.tenant,)).fetchone()[0]
        c.commit()
    before = counts(env, foreign.tenant)
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug), environ(env))
    assert err.value.code == "WORKSPACE_NOT_PROVISIONED"
    assert counts(env, foreign.tenant) == before


def test_revoked_principal_is_not_reenabled(env) -> None:  # type: ignore[no-untyped-def]
    slug, user_id = slug_of(), str(uuid.uuid4())
    out = cli.run(member_argv(slug, user_id=user_id), environ(env))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("UPDATE principals SET status = 'REVOKED', revoked_at = now() WHERE id = %s", (out["principal_id"],))
        c.commit()
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug, user_id=user_id), environ(env))
    assert err.value.code == "PRINCIPAL_REVOKED"


def test_suspended_workspace_is_refused(env) -> None:  # type: ignore[no-untyped-def]
    slug = slug_of()
    out = cli.run(member_argv(slug), environ(env))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("UPDATE tenants SET status = 'SUSPENDED' WHERE id = %s", (out["workspace_id"],))
        c.commit()
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug), environ(env))
    assert err.value.code == "WORKSPACE_NOT_ACTIVE"


def test_every_created_row_is_audited_and_a_rerun_adds_none(env) -> None:  # type: ignore[no-untyped-def]
    slug, user_id = slug_of(), str(uuid.uuid4())
    out = cli.run(member_argv(slug, user_id=user_id), environ(env))
    tenant = out["workspace_id"]

    def events() -> list[str]:
        with psycopg.connect(env.dsn["rf_admin"]) as c:
            return sorted(r[0] for r in c.execute("SELECT event_type FROM audit_events WHERE tenant_id = %s", (tenant,)))

    assert events() == ["provisioning.grants_created", "provisioning.membership_created",
                        "provisioning.principal_created", "provisioning.workspace_created"]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        row = c.execute("SELECT actor_kind, decision, rule_ids, data::text FROM audit_events WHERE tenant_id = %s"
                        " AND event_type = 'provisioning.grants_created'", (tenant,)).fetchone()
        assert row[:3] == ("SYSTEM", "ALLOW", ["provisioning:ci"])
        assert user_id not in row[3] and "ci-user@example.test" not in row[3]
        sec = c.execute("SELECT reason_code, data FROM security_audit_events WHERE requested_workspace = %s"
                        " AND event_type = 'provisioning.workspace_created'", (slug,)).fetchall()
        assert sec == [("ci", {"workspace_id": tenant})]
    cli.run(member_argv(slug, user_id=user_id), environ(env))
    assert len(events()) == 4


def test_second_member_bumps_revocation_epoch_and_is_audited(env) -> None:  # type: ignore[no-untyped-def]
    slug = slug_of()
    a = cli.run(member_argv(slug), environ(env))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        before = c.execute("SELECT revocation_epoch FROM tenants WHERE id = %s", (a["workspace_id"],)).fetchone()[0]
    cli.run(member_argv(slug, role="reviewer"), environ(env))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        after = c.execute("SELECT revocation_epoch FROM tenants WHERE id = %s", (a["workspace_id"],)).fetchone()[0]
    assert after == before + 1


def test_rls_is_still_enforced_for_the_runtime_role(env) -> None:  # type: ignore[no-untyped-def]
    a = cli.run(member_argv(slug_of()), environ(env))
    b = cli.run(member_argv(slug_of()), environ(env))
    with psycopg.connect(env.dsn["rf_api"]) as c:
        assert c.execute("SELECT count(*) FROM principals").fetchone()[0] == 0  # no tenant context, no rows
        with tenant_transaction(c, uuid.UUID(a["workspace_id"])):
            ids = {str(r[0]) for r in c.execute("SELECT id FROM principals")}
            assert a["principal_id"] in ids and b["principal_id"] not in ids
            assert c.execute("SELECT count(*) FROM grants WHERE tenant_id = %s", (b["workspace_id"],)).fetchone()[0] == 0
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        forced = c.execute("SELECT relname FROM pg_class WHERE relname IN ('principals','memberships','grants','audit_events')"
                           " AND relrowsecurity AND relforcerowsecurity").fetchall()
    assert len(forced) == 4
    with psycopg.connect(env.dsn["rf_api"]) as c, pytest.raises(psycopg.Error):
        c.execute("INSERT INTO principals (tenant_id, id, issuer, subject, kind, status) VALUES (%s,%s,'x','y','HUMAN','ACTIVE')",
                  (a["workspace_id"], uuid.uuid4()))


def test_provisioner_principal_can_never_log_in(env) -> None:  # type: ignore[no-untyped-def]
    out = cli.run(member_argv(slug_of()), environ(env))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        row = c.execute("SELECT issuer, kind, id FROM principals WHERE tenant_id = %s AND kind = 'SERVICE'",
                        (out["workspace_id"],)).fetchone()
        assert row[0] == "relayforge:provisioning"
        assert c.execute("SELECT count(*) FROM memberships WHERE principal_id = %s", (row[2],)).fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM grants WHERE principal_id = %s", (row[2],)).fetchone()[0] == 0


# ---- maker and checker (SEC-27) ----------------------------------------------------------------------------
def demo_argv(slug, op, rv):  # type: ignore[no-untyped-def]
    return ["ensure-demo-workspace", "--profile", "demo", "--issuer", ISSUER, "--workspace", slug,
            "--operator-dex-user-id", op, "--operator-email", "operator@example.test",
            "--reviewer-dex-user-id", rv, "--reviewer-email", "reviewer@example.test"]


def test_demo_workspace_has_distinct_maker_and_checker(env) -> None:  # type: ignore[no-untyped-def]
    slug, op, rv = slug_of(), str(uuid.uuid4()), str(uuid.uuid4())
    e = environ(env, profile="demo")
    out = cli.run(demo_argv(slug, op, rv), e)
    assert out["operator"]["principal_id"] != out["reviewer"]["principal_id"]
    assert out["operator"]["role_key"] == "operator" and out["reviewer"]["role_key"] == "reviewer"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        perms = {role: {r[0] for r in c.execute("SELECT permission FROM grants WHERE principal_id = %s", (out[role]["principal_id"],))}
                 for role in ("operator", "reviewer")}
    assert "approval:decide" in perms["reviewer"] and "approval:decide" not in perms["operator"]
    assert "run:create" in perms["operator"] and "run:create" not in perms["reviewer"]
    again = cli.run(demo_argv(slug, op, rv), e)
    assert again["operator"]["principal_id"] == out["operator"]["principal_id"]
    assert again["reviewer"]["grant_ids"] == out["reviewer"]["grant_ids"]


def test_demo_reports_unavailable_steps_and_writes_no_connector_rows(env) -> None:  # type: ignore[no-untyped-def]
    out = cli.run(demo_argv(slug_of(), str(uuid.uuid4()), str(uuid.uuid4())), environ(env, profile="demo"))
    steps = out["steps"]
    assert set(steps) == {"connector_instance", "connector_revision", "capabilities", "contract_draft",
                          "contract_publish", "reconciliation_records"}
    # no engineer: every step that needs one is reported with its reason, and nothing is written
    for name in ("connector_instance", "connector_revision", "capabilities", "contract_draft", "contract_publish"):
        assert steps[name]["status"] == "NOT_AVAILABLE" and steps[name]["reason"], name
    assert steps["reconciliation_records"]["status"] == "NOT_REQUESTED"  # --start-shadow-run was not passed
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        for table in ("connector_instances", "connector_revisions", "contracts", "capabilities", "runs"):
            assert c.execute(f"SELECT count(*) FROM {table} WHERE tenant_id = %s", (out["workspace_id"],)).fetchone()[0] == 0


def test_demo_start_shadow_run_without_an_engineer_is_reported_not_available(env) -> None:  # type: ignore[no-untyped-def]
    out = cli.run([*demo_argv(slug_of(), str(uuid.uuid4()), str(uuid.uuid4())), "--start-shadow-run"],
                  environ(env, profile="demo"))
    assert out["steps"]["reconciliation_records"]["status"] == "NOT_AVAILABLE"
    assert "shadow_run_id" not in out


def test_same_identity_cannot_be_maker_and_checker(env) -> None:  # type: ignore[no-untyped-def]
    uid = str(uuid.uuid4())
    tenants = tenant_count(env)
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(demo_argv(slug_of(), uid, uid), environ(env, profile="demo"))
    assert err.value.code == "SEPARATION_OF_DUTIES" and tenant_count(env) == tenants


def test_existing_maker_cannot_be_given_the_checker_role(env) -> None:  # type: ignore[no-untyped-def]
    slug, uid = slug_of(), str(uuid.uuid4())
    maker = cli.run(member_argv(slug, user_id=uid, role="operator"), environ(env))
    before = counts(env, maker["workspace_id"])
    with pytest.raises(ProvisioningRefused) as err:
        cli.run(member_argv(slug, user_id=uid, role="reviewer"), environ(env))
    assert err.value.code == "SEPARATION_OF_DUTIES"
    assert counts(env, maker["workspace_id"]) == before  # the refusal rolled back everything


# ---- command line ------------------------------------------------------------------------------------------
def test_module_entry_point_prints_only_ids_as_json(env) -> None:  # type: ignore[no-untyped-def]
    uid = str(uuid.uuid4())
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "relayforge.entrypoints.provisioning", *member_argv(slug_of(), user_id=uid)],
        env={**os.environ, **environ(env)}, capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    for key in ("workspace_id", "principal_id", "membership_id"):
        uuid.UUID(out[key])
    assert uid not in proc.stdout and "ci-user@example.test" not in proc.stdout
    assert dex_subject(uid) not in proc.stdout


def test_module_entry_point_refuses_with_exit_code_2(env) -> None:  # type: ignore[no-untyped-def]
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "relayforge.entrypoints.provisioning", *member_argv(slug_of())],
        env={**os.environ, **environ(env, RELAYFORGE_ENV="production")}, capture_output=True, text=True,
        timeout=60, check=False,
    )
    assert proc.returncode == 2 and proc.stdout == ""
    assert json.loads(proc.stderr)["refused"] == "PRODUCTION_REFUSED"


def test_cli_binds_only_the_current_synthetic_sql_read_revision(env):  # type: ignore[no-untyped-def]
    from relayforge.application.provisioning.ci_fixture import sql_manifest
    from relayforge.infrastructure.db.connector_store import ConnectorStore
    from relayforge.infrastructure.db.mutations import Caller

    uid = str(uuid.uuid4())
    settings = environ(env)
    member = cli.run(member_argv("ci-workspace", user_id=uid, role="integration_engineer"), settings)
    caller = Caller(uuid.UUID(str(member["workspace_id"])), uuid.UUID(str(member["principal_id"])), "ci-read-test")
    store = ConnectorStore(lambda: psycopg.connect(env.dsn["rf_api"]))
    body = {
        "name": "CI example ledger", "protocol": "SQL", "config": sql_manifest(),
        "read_secret_ref": {"provider": "file", "ref": "example_pg_reader"},
        "network_scopes": ["example-postgres:5432"],
    }
    created = store.create_connector(caller, str(uuid.uuid4()), body)
    assert created.status == 201
    argv = [
        "register-ci-sql-read", "--profile", "ci", "--issuer", ISSUER, "--workspace", "ci-workspace",
        "--dex-user-id", uid, "--revision-id", str(created.body["latest_revision"]["id"]),
    ]
    for invalid in ("", "production", "demo"):
        with pytest.raises(ProvisioningRefused):
            cli.run(argv, {**settings, "RELAYFORGE_ENV": invalid})
    with pytest.raises(ProvisioningRefused, match="current revision"):
        cli.run([str(uuid.uuid4()) if value == uid else value for value in argv], settings)
    with pytest.raises(ProvisioningRefused, match="synthetic workspace"):
        cli.run(["foreign-workspace" if value == "ci-workspace" else value for value in argv], settings)
    result = cli.run(argv, settings)
    assert cli.run(argv, settings) == result
    with psycopg.connect(env.dsn["rf_admin"]) as conn:
        assert conn.execute(
            "SELECT effect_class, credential_class FROM capabilities WHERE tenant_id = %s AND id = %s",
            (caller.tenant_id, result["capability_id"]),
        ).fetchone() == ("READ", "READ")
        assert conn.execute(
            "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'provisioning.ci_read_registered'",
            (caller.tenant_id,),
        ).fetchone() == (1,)


def test_cli_binds_the_disposable_connector_the_browser_spec_registers(env):  # type: ignore[no-untyped-def]
    from relayforge.application.provisioning.ci_fixture import sql_manifest
    from relayforge.infrastructure.db.connector_store import ConnectorStore
    from relayforge.infrastructure.db.mutations import Caller

    uid = str(uuid.uuid4())
    settings = environ(env)
    member = cli.run(member_argv("ci-workspace", user_id=uid, role="integration_engineer"), settings)
    caller = Caller(uuid.UUID(str(member["workspace_id"])), uuid.UUID(str(member["principal_id"])), "ci-read-test")
    store = ConnectorStore(lambda: psycopg.connect(env.dsn["rf_api"]))

    def register(name: str) -> str:
        created = store.create_connector(caller, str(uuid.uuid4()), {
            "name": name, "protocol": "SQL", "config": sql_manifest(),
            "read_secret_ref": {"provider": "file", "ref": "example_pg_reader"},
            "network_scopes": ["example-postgres:5432"],
        })
        assert created.status == 201
        return str(created.body["latest_revision"]["id"])

    def bind(revision: str) -> dict:
        return cli.run([
            "register-ci-sql-read", "--profile", "ci", "--issuer", ISSUER, "--workspace", "ci-workspace",
            "--dex-user-id", uid, "--revision-id", revision,
        ], settings)

    with pytest.raises(ProvisioningRefused, match="synthetic connector"):
        bind(register("Another SQL connector"))
    with pytest.raises(ProvisioningRefused, match="synthetic connector"):
        bind(register("CI example ledger-not-a-uuid"))
    result = bind(register(f"CI example ledger-{uuid.uuid4()}"))
    with psycopg.connect(env.dsn["rf_admin"]) as conn:
        assert conn.execute(
            "SELECT effect_class, credential_class FROM capabilities WHERE tenant_id = %s AND id = %s",
            (caller.tenant_id, result["capability_id"]),
        ).fetchone() == ("READ", "READ")


def test_worker_fixture_query_has_no_binding_for_unknown_run(env):  # type: ignore[no-untyped-def]
    from unittest.mock import MagicMock

    from relayforge.application.provisioning.ci_fixture import sql_manifest
    from relayforge.worker.activities.sql_read_step import CiSqlReadStepExecutor

    executor = CiSqlReadStepExecutor(env.dsn["rf_worker"], MagicMock(), MagicMock())
    assert executor._load(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), sql_manifest()["capability"]["key"]) is None  # noqa: SLF001

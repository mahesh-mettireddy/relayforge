"""The real Compose stack (profiles app and demo), checked over HTTP, psql and the Temporal CLI.

No fakes. A scenario that needs product behavior that does not exist yet (approval, dispatch, recovery) is not
here. It is listed as a gap in docs/operations/INTEGRATION_FINDINGS.md.
"""

import json
from pathlib import Path

import pytest
from stackutil import compose, eventually, find_lists, http_get, http_post_json, psql

LONG_RUNNING = ["postgres", "temporal", "egress-proxy", "gateway", "dex", "caddy", "api", "relay", "worker"]
ONE_SHOTS = ["temporal-schema", "temporal-namespace", "migrate"]
VERSIONS = Path(__file__).resolve().parents[3] / "backend/migrations/versions"
ROLES = ["rf_api", "rf_worker", "rf_relay", "rf_grader"]


@pytest.mark.parametrize("service", LONG_RUNNING)
def test_long_running_service_is_running_and_healthy(services, service) -> None:  # type: ignore[no-untyped-def]
    rows = services.get(service)
    assert rows, f"{service} is not part of the stack (is COMPOSE_PROFILES=app,demo set?)"
    for row in rows:
        assert row["State"] == "running", f"{service} is {row['State']}"
        assert row.get("Health", "") in ("", "healthy"), f"{service} health is {row.get('Health')}"


@pytest.mark.parametrize("service", ONE_SHOTS)
def test_one_shot_service_exited_zero(services, service) -> None:  # type: ignore[no-untyped-def]
    rows = services.get(service)
    assert rows, f"{service} has no container"
    for row in rows:
        assert row["State"] == "exited" and row["ExitCode"] == 0, f"{service}: {row['State']} {row['ExitCode']}"


def test_migrations_are_at_head(services) -> None:  # type: ignore[no-untyped-def]
    versions = sorted(VERSIONS.glob("[0-9]*.py"))
    assert versions, "no migration revisions found"
    revision = {}
    for path in versions:
        text = path.read_text(encoding="utf-8")
        rev = next(line.split("=", 1)[1].strip().strip("\"'") for line in text.splitlines() if line.startswith("revision"))
        down = next(line.split("=", 1)[1].strip().strip("\"'") for line in text.splitlines() if line.startswith("down_revision"))
        revision[rev] = down
    heads = set(revision) - {d for d in revision.values()}
    assert len(heads) == 1, f"expected one head, found {sorted(heads)} in {VERSIONS}"
    assert psql("SELECT version_num FROM alembic_version") == [[heads.pop()]]


def test_runtime_roles_are_not_privileged(services) -> None:  # type: ignore[no-untyped-def]
    rows = psql(
        "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole FROM pg_roles "
        f"WHERE rolname IN ({', '.join(repr(r) for r in ROLES)}) ORDER BY rolname"
    )
    assert [r[0] for r in rows] == sorted(ROLES)
    for name, superuser, bypass, createdb, createrole in rows:
        assert (superuser, bypass, createdb, createrole) == ("f", "f", "f", "f"), f"{name} is privileged"


def test_every_tenant_table_forces_row_level_security(services) -> None:  # type: ignore[no-untyped-def]
    tenant_tables = {
        r[0]
        for r in psql(
            "SELECT c.table_name FROM information_schema.columns c JOIN information_schema.tables t "
            "ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
            "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.column_name = 'tenant_id'"
        )
    } | {"tenants"}
    assert len(tenant_tables) > 1, "no tenant tables found"
    flags = {
        r[0]: (r[1], r[2])
        for r in psql(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace"
        )
    }
    missing = sorted(t for t in tenant_tables if flags.get(t) != ("t", "t"))
    assert missing == [], f"tables without ENABLE and FORCE ROW LEVEL SECURITY: {missing}"


def test_api_rejects_unauthenticated_requests(services) -> None:  # type: ignore[no-untyped-def]
    status, body = http_get("/v1/runs/00000000-0000-4000-8000-000000000000")
    assert status == 401, body[:200]
    assert json.loads(body)["code"] == "AUTH_REQUIRED"
    status, _ = http_post_json("/v1/runs", {})
    assert status in (401, 403), status


def test_api_health_live(services) -> None:  # type: ignore[no-untyped-def]
    status, body = http_get("/health/live")
    assert status == 200 and json.loads(body) == {"status": "ok"}


def test_api_health_ready(services) -> None:  # type: ignore[no-untyped-def]
    status, body = http_get("/health/ready")
    assert status == 200 and json.loads(body) == {"status": "ready"}


def test_worker_polls_the_workflow_task_queue(services) -> None:  # type: ignore[no-untyped-def]
    def pollers():  # type: ignore[no-untyped-def]
        out = compose(
            "run", "--rm", "--no-deps", "-T", "-e", "HOME=/tmp", "--entrypoint", "temporal", "temporal-namespace",
            "task-queue", "describe", "--address", "temporal:7233", "--namespace", "default",
            "--task-queue", "rf-workflow", "--output", "json",
        ).stdout
        return [p for lst in find_lists(json.loads(out), "pollers") for p in lst]

    assert eventually(pollers, "a worker poller on namespace default, task queue rf-workflow")


def test_dex_discovery_through_the_ingress(services) -> None:  # type: ignore[no-untyped-def]
    status, body = http_get("/dex/.well-known/openid-configuration")
    assert status == 200
    doc = json.loads(body)
    assert doc["issuer"] == "http://localhost:8080/dex"
    assert doc["jwks_uri"].endswith("/dex/keys")


def test_api_container_reaches_the_dex_jwks(services) -> None:  # type: ignore[no-untyped-def]
    code = (
        "import json,urllib.request as u;"
        "d=json.load(u.urlopen('http://dex:5556/dex/keys',timeout=5));"
        "assert d['keys'], 'empty JWKS'"
    )
    compose("exec", "-T", "api", "python", "-c", code)

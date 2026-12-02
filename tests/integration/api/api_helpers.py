"""Helpers of the API integration suite: contract schema checks, seeding and committed assertions as rf_admin."""

import json
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
from jsonschema import Draft202012Validator, FormatChecker
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests" / "security"))  # dbseed
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))  # identity_keys

from dbseed import ins, seed_tenant  # noqa: E402
from identity_keys import ISSUER  # noqa: E402

ORIGIN = "https://app.test"
CONTRACT = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
PERMS = ("run:create", "run:read", "run:steer", "run:cancel", "run:revoke_capability", "run:adjust_budget")

def schema_check(name: str, instance: Any) -> None:
    """Validates a body against a named schema of the committed OpenAPI contract."""
    root = {"components": CONTRACT["components"], "$ref": f"#/components/schemas/{name}"}
    Draft202012Validator(root, format_checker=FormatChecker()).validate(instance)


def idem() -> dict[str, str]:
    return {"Idempotency-Key": f"key-{uuid.uuid4().hex}"}


def make_world(env, keys, perms: tuple[str, ...] = PERMS, label: str = "w"):  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        s = seed_tenant(c, label)
        pid, subject = uuid.uuid4(), f"sub-{uuid.uuid4().hex}"
        ins(c, "principals", tenant_id=s.tenant, id=pid, issuer=ISSUER, subject=subject, kind="HUMAN", status="ACTIVE")
        ins(c, "memberships", tenant_id=s.tenant, id=uuid.uuid4(), principal_id=pid, role_key="operator", status="ACTIVE",
            granted_by=s.checker)
        for perm in perms:
            ins(c, "grants", tenant_id=s.tenant, id=uuid.uuid4(), principal_id=pid, permission=perm,
                resource_type="workspace", status="ACTIVE", granted_by=s.checker)
        c.commit()
    token = keys.token(sub=subject)
    return SimpleNamespace(
        tenant=s.tenant, principal=pid, subject=subject, seed=s, contract_revision=s.contract_rev, run=s.run,
        headers={"Authorization": f"Bearer {token}"}, token=token, keys=keys, env=env,
    )


def admin(env, query: str, params: Any = None) -> list[tuple[Any, ...]]:  # type: ignore[no-untyped-def]
    """rf_admin (BYPASSRLS) read or write for assertions and for simulating the worker. Committed."""
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        cur = c.execute(query, params)
        rows = cur.fetchall() if cur.description else []
        c.commit()
        return rows


def add_revision(env, w, **overrides: Any) -> uuid.UUID:  # type: ignore[no-untyped-def]
    """A second PUBLISHED contract revision of the world's contract, with no activation."""
    s = w.seed
    rev = uuid.uuid4()
    values: dict[str, Any] = dict(
        tenant_id=s.tenant, id=rev, contract_id=s.contract, revision_no=2, state="PUBLISHED", input_schema={},
        output_schema={}, business_assertions={}, budgets={}, default_mode="live", approval_policy={},
        evaluation_requirements={}, step_graph={}, prompt_version_id=s.prompt, model_profile_id=s.profile,
        policy_version_id=s.policy, privacy_version_id=s.privacy, content_hash=b"h" * 32, published_by=s.maker,
    )
    values.update(overrides)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant),))
        cols = list(values)
        c.execute(
            f"INSERT INTO contract_revisions ({', '.join(cols)}, published_at) VALUES ({', '.join(['%s'] * len(cols))}, now())",
            [Jsonb(v) if isinstance(v, dict) else v for v in values.values()],
        )
        c.commit()
    return rev


def run_body(w, **overrides: Any) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    body: dict[str, Any] = {
        "contract_revision": str(w.contract_revision), "mode": "shadow", "goal": "reconcile the synthetic ledger",
        "inputs": {"period": "2025-01"},
    }
    body.update(overrides)
    return body


def create_run(http: httpx.Client, w, **overrides: Any) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    r = http.post("/v1/runs", json=run_body(w, **overrides), headers={**w.headers, **idem()})
    assert r.status_code == 202, r.text
    return r.json()  # type: ignore[no-any-return]


def err(response, status: int, code: str) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """Asserts a typed ErrorEnvelope with the status and code, returns the body."""
    assert response.status_code == status, response.text
    body = response.json()
    schema_check("ErrorEnvelope", body)
    assert body["code"] == code, body
    return body  # type: ignore[no-any-return]


def provision_member(env, user_id: str, slug: str, role: str = "operator") -> dict[str, Any]:  # type: ignore[no-untyped-def]
    """A Dex-shaped identity provisioned through the supported #38 entry point, as rf_admin."""
    from relayforge.entrypoints import provisioning as cli

    environ = {
        "RELAYFORGE_MIGRATE_DSN": env.dsn["rf_admin"], "RELAYFORGE_PROVISIONING_PROFILE": "ci",
        "RELAYFORGE_ENV": "ci", "RELAYFORGE_PROVISIONING_ISSUERS": ISSUER,
    }
    return cli.run(["ensure-member", "--profile", "ci", "--issuer", ISSUER, "--workspace", slug, "--role", role,
                    "--email", "ci-user@example.test", "--dex-user-id", user_id], environ)


def session_cookie(env, tenant, principal) -> tuple[dict[str, str], str]:  # type: ignore[no-untyped-def]
    """A real server-side session for a principal. Returns (Cookie header, CSRF token)."""
    from relayforge.api.auth.router import SESSION_COOKIE
    from relayforge.infrastructure.identity.sessions import SessionService, Workspace

    sessions = SessionService(lambda: psycopg.connect(env.dsn["rf_api"]), idle_seconds=600, absolute_seconds=3600)
    issued = sessions.create(Workspace(uuid.UUID(str(tenant)), uuid.UUID(str(principal)), "slug", "Name"))
    return {"Cookie": f"{SESSION_COOKIE}={issued.cookie_value}"}, issued.csrf_token


def cookies_from(response) -> dict[str, str]:  # type: ignore[no-untyped-def]
    """Name -> value of the Set-Cookie headers (the test server speaks http, so no cookie jar is used)."""
    out: dict[str, str] = {}
    for header in response.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        out[name] = rest.partition(";")[0]
    return out


def example(name: str, payload: Any) -> None:
    """Writes a real, schema-checked response to $RF_EXAMPLE_DIR when it is set (used to publish examples)."""
    import os

    target = os.environ.get("RF_EXAMPLE_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        (Path(target) / f"{name}.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

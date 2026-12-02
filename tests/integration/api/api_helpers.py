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

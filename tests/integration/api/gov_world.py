"""A workspace for the governance API tests: a maker and a checker provisioned through the #38 entry point as two
distinct principals, in a tenant that holds a complete synthetic contract, connector, capability and run, plus
one PENDING approval bound to a real action hash and dependency vector (the dispatch reliability scenario)."""
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import psycopg
from api_helpers import admin, provision_member
from dbseed import ins, seed_tenant
from identity_keys import ISSUER

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests" / "reliability" / "dispatch"))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

from dsp_support import make_scenario  # noqa: E402

from relayforge.application.provisioning.dex import dex_subject  # noqa: E402


def governance_world(env, keys, *, approval_status: str = "PENDING", extra: dict[str, tuple[str, ...]] | None = None):  # type: ignore[no-untyped-def]
    slug = f"gov-{uuid.uuid4().hex[:12]}"
    people = {}
    for name, role in (("maker", "operator"), ("checker", "reviewer")):
        uid = str(uuid.uuid4())
        out = provision_member(env, uid, slug, role)  # the #38 entry point creates the workspace on the first call
        people[name] = SimpleNamespace(
            id=uuid.UUID(out["principal_id"]), tenant=uuid.UUID(out["workspace_id"]),
            headers={"Authorization": f"Bearer {keys.token(sub=dex_subject(uid))}"},
        )
    assert people["maker"].tenant == people["checker"].tenant and people["maker"].id != people["checker"].id
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        seed = seed_tenant(c, "g", SimpleNamespace(tenant=people["maker"].tenant, maker=people["maker"].id,
                                                   checker=people["checker"].id))
        c.commit()
    seed.dsn = env.dsn
    for who, permissions in (extra or {}).items():
        with psycopg.connect(env.dsn["rf_admin"]) as c:
            for perm in permissions:
                ins(c, "grants", tenant_id=seed.tenant, id=uuid.uuid4(), principal_id=people[who].id,
                    permission=perm, resource_type=perm.split(":")[0], status="ACTIVE", granted_by=seed.checker)
            c.commit()
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as conn:
        scenario = make_scenario(conn, seed, approval_status=approval_status, checked=False)
    return SimpleNamespace(tenant=seed.tenant, seed=seed, maker=people["maker"], checker=people["checker"],
                           scenario=scenario, approval=scenario.approval, env=env)


def approval_row(env, approval_id):  # type: ignore[no-untyped-def]
    return admin(env, "SELECT status, revision FROM approvals WHERE id = %s", (approval_id,))[0]


__all__ = ["ISSUER", "approval_row", "governance_world"]

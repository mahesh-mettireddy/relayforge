"""CI identity provisioning end to end (docs/operations INTEGRATION_FINDINGS "CI identity provisioning").

A Dex-shaped identity is provisioned through the supported entry point as rf_admin, then the real application
from `create_app` (real uvicorn, real PostgreSQL, JWKS verified token) serves GET /v1/me for it, with a bearer
token and with a server-side session. This is the check scripts/ci/check_ci_identity.py makes against the stack.
"""
import uuid

import httpx
import psycopg
from identity_keys import ISSUER

from relayforge.api.auth.router import SESSION_COOKIE
from relayforge.application.provisioning.dex import dex_subject
from relayforge.entrypoints import provisioning as cli
from relayforge.infrastructure.identity.sessions import SessionService

ROLE_PERMISSIONS = {
    "operator": {"run:create", "run:read"},
    "reviewer": {"approval:decide", "run:read"},
}


def provision(env, user_id, slug, role="operator"):  # type: ignore[no-untyped-def]
    environ = {
        "RELAYFORGE_MIGRATE_DSN": env.dsn["rf_admin"], "RELAYFORGE_PROVISIONING_PROFILE": "ci",
        "RELAYFORGE_ENV": "ci", "RELAYFORGE_PROVISIONING_ISSUERS": ISSUER,
    }
    return cli.run(["ensure-member", "--profile", "ci", "--issuer", ISSUER, "--workspace", slug, "--role", role,
                    "--email", "ci-user@example.test", "--dex-user-id", user_id], environ)


def test_provisioned_dex_identity_gets_me_with_bearer_token(api, keys, env) -> None:  # type: ignore[no-untyped-def]
    user_id = str(uuid.uuid4())
    out = provision(env, user_id, f"e2e-{uuid.uuid4().hex[:10]}")
    token = keys.token(sub=dex_subject(user_id))  # the `sub` Dex would issue for this static user
    r = httpx.get(f"{api.base}/v1/me", headers={"Authorization": f"Bearer {token}"}, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["principal"]["id"] == out["principal_id"] and body["workspace_id"] == out["workspace_id"]
    assert body["roles"] == ["operator"]
    assert ROLE_PERMISSIONS["operator"] <= set(body["permissions"])
    assert "approval:decide" not in body["permissions"]


def test_raw_user_id_as_subject_does_not_match(api, keys, env) -> None:  # type: ignore[no-untyped-def]
    user_id = str(uuid.uuid4())
    provision(env, user_id, f"e2e-{uuid.uuid4().hex[:10]}")
    token = keys.token(sub=user_id)  # what a naive provisioner would have stored
    r = httpx.get(f"{api.base}/v1/me", headers={"Authorization": f"Bearer {token}"}, timeout=10)
    assert r.status_code == 403


def test_provisioned_identity_gets_me_with_a_session(api, env) -> None:  # type: ignore[no-untyped-def]
    user_id = str(uuid.uuid4())
    out = provision(env, user_id, f"e2e-{uuid.uuid4().hex[:10]}", role="reviewer")
    sessions = SessionService(lambda: psycopg.connect(env.dsn["rf_api"]), idle_seconds=600, absolute_seconds=3600)
    workspace = sessions.select_workspace(ISSUER, dex_subject(user_id), None)
    issued = sessions.create(workspace)
    r = httpx.get(f"{api.base}/v1/me", headers={"Cookie": f"{SESSION_COOKIE}={issued.cookie_value}"}, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["principal"]["id"] == out["principal_id"] and body["workspace_id"] == out["workspace_id"]
    assert body["roles"] == ["reviewer"]
    assert ROLE_PERMISSIONS["reviewer"] <= set(body["permissions"]) and body["permissions"]
    assert "run:create" not in body["permissions"]

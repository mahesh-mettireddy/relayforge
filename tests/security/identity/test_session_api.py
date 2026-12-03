"""T22 identity: OIDC callback, session cookies, CSRF, expiry, revocation and tenant resolution (SEC-01, SEC-03,
SEC-04, SEC-09, SEC-12, THR-18, THR-20).

Runs the real routers and the real SessionService against the PRODUCTION schema as role rf_api. ID tokens are signed
with a locally generated RSA key and verified through a JWKS document, exactly as for a real provider. The token
endpoint is the only seam: the test hands back a token it signed itself.
"""
import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import psycopg
import pytest
from dbseed import ins
from fastapi import FastAPI
from fastapi.testclient import TestClient
from identity_keys import AUDIENCE, ISSUER, KeySet, StaticSource

from relayforge.api.auth.errors import install_error_handlers
from relayforge.api.auth.router import (
    CSRF_COOKIE,
    CSRF_HEADER,
    LOGIN_COOKIE,
    SESSION_COOKIE,
    WORKSPACE_HEADER,
    Authenticator,
    build_router,
)
from relayforge.infrastructure.identity.config import IdentitySettings
from relayforge.infrastructure.identity.jwks import JwksTokenVerifier
from relayforge.infrastructure.identity.sessions import SessionService

ORIGIN = "https://app.test"
IDLE, ABSOLUTE = 600, 3600


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(scope="module")
def keys() -> KeySet:
    return KeySet("kid-1")


def make_user(env, *, roles=("operator",), slug=None):  # type: ignore[no-untyped-def]
    """Own tenant with one principal and memberships, written as rf_admin. Returns IDs and the OIDC subject."""
    tenant, pid = uuid.uuid4(), uuid.uuid4()
    subject = f"sub-{uuid.uuid4().hex}"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "tenants", id=tenant, slug=slug or f"t-{tenant.hex[:12]}", display_name="Identity test", status="ACTIVE")
        ins(c, "principals", tenant_id=tenant, id=pid, issuer=ISSUER, subject=subject, kind="HUMAN", status="ACTIVE")
        for role in roles:
            ins(c, "memberships", tenant_id=tenant, id=uuid.uuid4(), principal_id=pid, role_key=role,
                status="ACTIVE", granted_by=pid)
        c.commit()
    return SimpleNamespace(tenant=tenant, principal=pid, subject=subject, slug=f"t-{tenant.hex[:12]}")


def admin_exec(env, query, params):  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute(query, params)
        c.commit()


@pytest.fixture()
def clock() -> Clock:
    return Clock()


@pytest.fixture()
def stack(env, keys, clock, tmp_path):  # type: ignore[no-untyped-def]
    settings = IdentitySettings(
        issuer=ISSUER, audience=AUDIENCE, jwks_uri="unused", authorization_endpoint="https://app.test/dex/auth",
        token_endpoint="unused",  # noqa: S106
        redirect_uri=f"{ORIGIN}/auth/callback", client_secret=secrets.token_hex(8),
        signing_key=secrets.token_bytes(32), allowed_origins=frozenset({ORIGIN}),
        session_idle_seconds=IDLE, session_absolute_seconds=ABSOLUTE,
    )
    sessions = SessionService(lambda: psycopg.connect(env.dsn["rf_api"]), idle_seconds=IDLE,
                              absolute_seconds=ABSOLUTE, clock=clock)
    verifier = JwksTokenVerifier(issuer=ISSUER, audience=AUDIENCE, source=StaticSource(keys))
    holder = SimpleNamespace(next_token="")
    auth = Authenticator(settings, sessions, verifier, code_exchange=lambda s, code, v: holder.next_token)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(build_router(auth))
    client = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    return SimpleNamespace(client=client, sessions=sessions, holder=holder, settings=settings, env=env, keys=keys)


def login(stack, user, **claims):  # type: ignore[no-untyped-def]
    """Drives login and callback. Returns the callback response."""
    r = stack.client.get("/auth/login")
    assert r.status_code == 302
    q = parse_qs(urlsplit(r.headers["location"]).query)
    stack.holder.next_token = stack.keys.token(sub=user.subject, nonce=q["nonce"][0], **claims)
    return stack.client.get("/auth/callback", params={"code": "c", "state": q["state"][0]})


def csrf_headers(stack, origin=ORIGIN):  # type: ignore[no-untyped-def]
    h = {CSRF_HEADER: stack.client.cookies.get(CSRF_COOKIE)}
    if origin:
        h["Origin"] = origin
    return h


def set_cookie_header(response, name):  # type: ignore[no-untyped-def]
    return next(v for v in response.headers.get_list("set-cookie") if v.startswith(name + "="))


# ---- login and cookie attributes -------------------------------------------------------------------------------
def test_login_redirect_uses_state_nonce_and_pkce(stack) -> None:  # type: ignore[no-untyped-def]
    r = stack.client.get("/auth/login")
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["response_type"] == ["code"]
    assert q["state"][0] and q["nonce"][0] and q["scope"] == ["openid"]
    cookie = set_cookie_header(r, LOGIN_COOKIE).lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    assert r.headers["cache-control"] == "no-store"


def test_callback_sets_hardened_cookies_and_stores_hashes_only(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    r = login(stack, user)
    assert r.status_code == 303 and r.headers["location"] == "/"
    session = set_cookie_header(r, SESSION_COOKIE).lower()
    assert "httponly" in session and "secure" in session and "samesite=lax" in session and "max-age=3600" in session
    csrf = set_cookie_header(r, CSRF_COOKIE).lower()
    assert "secure" in csrf and "samesite=strict" in csrf and "httponly" not in csrf
    raw = stack.client.cookies.get(SESSION_COOKIE)
    token = raw.split(".", 1)[1]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        row = c.execute("SELECT token_hash, csrf_binding_hash FROM sessions WHERE tenant_id = %s", (user.tenant,)).fetchone()
    assert bytes(row[0]) == hashlib.sha256(token.encode()).digest()
    assert bytes(row[1]) == hashlib.sha256(stack.client.cookies.get(CSRF_COOKIE).encode()).digest()
    assert token.encode() not in bytes(row[0])


def test_me_resolves_tenant_from_identity_not_from_request(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env, roles=("operator", "reviewer"))
    login(stack, user)
    admin_exec(env, "INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, status, granted_by)"
                    " VALUES (%s,%s,%s,'run:read','run','ACTIVE',%s)", (user.tenant, uuid.uuid4(), user.principal, user.principal))
    body = stack.client.get("/v1/me", params={"tenant_id": str(uuid.uuid4())}).json()
    assert body["workspace_id"] == str(user.tenant) and body["roles"] == ["operator", "reviewer"]
    assert body["permissions"] == ["run:read"]


# ---- callback failures -----------------------------------------------------------------------------------------
def test_callback_rejects_state_mismatch_and_missing_login_cookie(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    stack.client.get("/auth/login")
    stack.holder.next_token = stack.keys.token(sub=user.subject)
    r = stack.client.get("/auth/callback", params={"code": "c", "state": "forged"})
    assert r.status_code == 401 and r.json()["code"] == "AUTH_INVALID"
    stack.client.cookies.delete(LOGIN_COOKIE)
    r = stack.client.get("/auth/callback", params={"code": "c", "state": "x"})
    assert r.status_code == 401 and SESSION_COOKIE not in stack.client.cookies


def test_callback_failure_is_logged_with_code_and_request_id_only(stack, env, caplog) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    stack.client.get("/auth/login")
    stack.holder.next_token = stack.keys.token(sub=user.subject, aud="other")
    with caplog.at_level("WARNING", logger="relayforge.api.auth.router"):
        r = stack.client.get("/auth/callback", params={"code": "secret-code-value", "state": "forged-state"})
    assert r.status_code == 401
    records = [x for x in caplog.records if x.name == "relayforge.api.auth.router"]
    assert len(records) == 1 and records[0].levelname == "WARNING"
    text = records[0].getMessage()
    assert text == f"login callback failed code=AUTH_INVALID request_id={r.json()['request_id']}"
    assert "secret-code-value" not in caplog.text and "forged-state" not in caplog.text
    assert user.subject not in caplog.text and stack.holder.next_token not in caplog.text


def test_callback_rejects_wrong_nonce_audience_issuer_and_expiry(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    for claims, code in (({"nonce": "replayed"}, "AUTH_INVALID"), ({"aud": "other"}, "AUTH_INVALID"),
                         ({"iss": "https://evil.test"}, "AUTH_INVALID")):
        r = stack.client.get("/auth/login")
        q = parse_qs(urlsplit(r.headers["location"]).query)
        merged = {"nonce": q["nonce"][0]} | claims
        stack.holder.next_token = stack.keys.token(sub=user.subject, **merged)
        r = stack.client.get("/auth/callback", params={"code": "c", "state": q["state"][0]})
        assert (r.status_code, r.json()["code"]) == (401, code)
    r = login(stack, user, exp=int(datetime.now(UTC).timestamp()) - 3600)
    assert (r.status_code, r.json()["code"]) == (401, "AUTH_EXPIRED")
    assert SESSION_COOKIE not in stack.client.cookies


def test_unknown_identity_is_denied_and_audited(stack, env) -> None:  # type: ignore[no-untyped-def]
    ghost = SimpleNamespace(subject=f"ghost-{uuid.uuid4().hex}")
    r = login(stack, ghost)
    assert (r.status_code, r.json()["code"]) == (403, "WORKSPACE_NOT_PERMITTED")
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        n = c.execute("SELECT count(*) FROM security_audit_events WHERE actor_subject = %s AND event_type = %s",
                      (ghost.subject, "WORKSPACE_NOT_PERMITTED")).fetchone()[0]
    assert n == 1


def test_workspace_choice_is_limited_to_memberships(stack, env) -> None:  # type: ignore[no-untyped-def]
    a = make_user(env)
    other = make_user(env)
    r = stack.client.get("/auth/login")
    q = parse_qs(urlsplit(r.headers["location"]).query)
    stack.holder.next_token = stack.keys.token(sub=a.subject, nonce=q["nonce"][0])
    r = stack.client.get("/auth/callback", params={"code": "c", "state": q["state"][0], "workspace": other.slug})
    assert (r.status_code, r.json()["code"]) == (403, "WORKSPACE_NOT_PERMITTED")


# ---- CSRF (THR-18) ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("variant", ["no_header", "wrong_token", "foreign_origin", "no_origin"])
def test_mutation_requires_csrf_token_and_same_origin(stack, env, variant) -> None:  # type: ignore[no-untyped-def]
    login(stack, make_user(env))
    headers = csrf_headers(stack)
    if variant == "no_header":
        headers.pop(CSRF_HEADER)
    elif variant == "wrong_token":
        headers[CSRF_HEADER] = secrets.token_urlsafe(32)
    elif variant == "foreign_origin":
        headers["Origin"] = "https://evil.test"
    else:
        headers.pop("Origin")
    r = stack.client.post("/auth/logout", headers=headers)
    assert (r.status_code, r.json()["code"]) == (403, "CSRF_FAILED")
    assert stack.client.get("/v1/me").status_code == 200  # the failed attempt did not log the user out


def test_referer_is_accepted_when_origin_is_absent(stack, env) -> None:  # type: ignore[no-untyped-def]
    login(stack, make_user(env))
    headers = csrf_headers(stack, origin=None) | {"Referer": f"{ORIGIN}/console/runs"}
    assert stack.client.post("/auth/logout", headers=headers).status_code == 204


def test_cross_origin_form_post_with_cookie_only_is_rejected(stack, env) -> None:  # type: ignore[no-untyped-def]
    login(stack, make_user(env))
    r = stack.client.post("/auth/logout", headers={"Origin": "https://evil.test",
                                                    "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 403 and r.json()["code"] == "CSRF_FAILED"


# ---- logout, revocation, expiry (THR-20) -----------------------------------------------------------------------
def test_copied_cookie_is_dead_after_logout(stack, env) -> None:  # type: ignore[no-untyped-def]
    login(stack, make_user(env))
    stolen = stack.client.cookies.get(SESSION_COOKIE)
    r = stack.client.post("/auth/logout", headers=csrf_headers(stack))
    assert r.status_code == 204
    assert 'max-age=0' in set_cookie_header(r, SESSION_COOKIE).lower()
    stack.client.cookies.clear()
    stack.client.cookies.set(SESSION_COOKIE, stolen)
    r = stack.client.get("/v1/me")
    assert (r.status_code, r.json()["code"]) == (401, "AUTH_INVALID")


def test_absolute_and_idle_expiry(stack, env, clock) -> None:  # type: ignore[no-untyped-def]
    login(stack, make_user(env))
    clock.now += timedelta(seconds=IDLE - 5)
    assert stack.client.get("/v1/me").status_code == 200  # activity extends the idle window
    clock.now += timedelta(seconds=IDLE - 5)
    assert stack.client.get("/v1/me").status_code == 200
    clock.now += timedelta(seconds=IDLE + 5)
    r = stack.client.get("/v1/me")
    assert (r.status_code, r.json()["code"]) == (401, "AUTH_EXPIRED")


def test_absolute_lifetime_is_not_extended_by_activity(stack, env, clock) -> None:  # type: ignore[no-untyped-def]
    login(stack, make_user(env))
    for _ in range(ABSOLUTE // (IDLE - 5)):
        clock.now += timedelta(seconds=IDLE - 5)
        if stack.client.get("/v1/me").status_code != 200:
            break
    clock.now += timedelta(seconds=60)
    assert stack.client.get("/v1/me").json()["code"] == "AUTH_EXPIRED"


def test_role_revocation_applies_immediately(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    login(stack, user)
    assert stack.client.get("/v1/me").status_code == 200
    admin_exec(env, "UPDATE memberships SET status='REVOKED', revoked_at=now(), revoked_by=principal_id"
                    " WHERE tenant_id = %s", (user.tenant,))
    r = stack.client.get("/v1/me")
    assert (r.status_code, r.json()["code"]) == (403, "WORKSPACE_NOT_PERMITTED")


def test_principal_revocation_and_tenant_suspension_end_sessions(stack, env) -> None:  # type: ignore[no-untyped-def]
    u1, u2 = make_user(env), make_user(env)
    login(stack, u1)
    c1 = stack.client.cookies.get(SESSION_COOKIE)
    stack.client.cookies.clear()
    login(stack, u2)
    c2 = stack.client.cookies.get(SESSION_COOKIE)
    admin_exec(env, "UPDATE principals SET status='REVOKED', revoked_at=now() WHERE tenant_id = %s", (u1.tenant,))
    admin_exec(env, "UPDATE tenants SET status='SUSPENDED' WHERE id = %s", (u2.tenant,))
    for cookie in (c1, c2):
        stack.client.cookies.clear()
        stack.client.cookies.set(SESSION_COOKIE, cookie)
        assert stack.client.get("/v1/me").status_code == 401


def test_revoke_all_sessions_of_a_principal(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    login(stack, user)
    assert stack.sessions.revoke_all(user.tenant, user.principal) == 1
    assert stack.client.get("/v1/me").status_code == 401


# ---- rotation, fixation, isolation -----------------------------------------------------------------------------
def test_rotation_replaces_cookie_and_csrf_token(stack, env) -> None:  # type: ignore[no-untyped-def]
    login(stack, make_user(env))
    old_session, old_csrf = stack.client.cookies.get(SESSION_COOKIE), stack.client.cookies.get(CSRF_COOKIE)
    assert stack.client.post("/auth/session/rotate", headers=csrf_headers(stack)).status_code == 204
    assert stack.client.cookies.get(SESSION_COOKIE) != old_session and stack.client.cookies.get(CSRF_COOKIE) != old_csrf
    assert stack.client.get("/v1/me").status_code == 200
    replay = TestClient(stack.client.app, base_url=ORIGIN)
    replay.cookies.set(SESSION_COOKIE, old_session)
    assert replay.get("/v1/me").status_code == 401


def test_login_revokes_the_previous_cookie_of_the_browser(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    login(stack, user)
    first = stack.client.cookies.get(SESSION_COOKIE)
    login(stack, user)
    assert stack.client.cookies.get(SESSION_COOKIE) != first
    other = TestClient(stack.client.app, base_url=ORIGIN)
    other.cookies.set(SESSION_COOKIE, first)
    assert other.get("/v1/me").status_code == 401


def test_cookie_cannot_be_replayed_against_another_tenant(stack, env) -> None:  # type: ignore[no-untyped-def]
    a, b = make_user(env), make_user(env)
    login(stack, a)
    token = stack.client.cookies.get(SESSION_COOKIE).split(".", 1)[1]
    stack.client.cookies.clear()
    stack.client.cookies.set(SESSION_COOKIE, f"{b.tenant}.{token}")
    assert stack.client.get("/v1/me").status_code == 401


@pytest.mark.parametrize("value", ["garbage", "not-a-uuid.token", f"{uuid.uuid4()}.{'x' * 43}", ""])
def test_malformed_or_unknown_cookies(stack, value) -> None:  # type: ignore[no-untyped-def]
    stack.client.cookies.set(SESSION_COOKIE, value)
    r = stack.client.get("/v1/me")
    assert r.status_code == 401 and r.json()["code"] in {"AUTH_REQUIRED", "AUTH_INVALID"}


def test_no_credentials_and_error_envelope(stack) -> None:  # type: ignore[no-untyped-def]
    r = stack.client.get("/v1/me")
    body = r.json()
    assert r.status_code == 401 and body["code"] == "AUTH_REQUIRED"
    assert {"code", "message", "request_id", "retryable"} <= body.keys() and body["retryable"] is False
    assert r.headers["cache-control"] == "no-store"


# ---- bearer ----------------------------------------------------------------------------------------------------
def test_bearer_authenticates_without_csrf_and_selects_workspace_among_memberships(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    auth = {"Authorization": f"Bearer {stack.keys.token(sub=user.subject)}"}
    assert stack.client.get("/v1/me", headers=auth).json()["workspace_id"] == str(user.tenant)
    assert stack.client.post("/auth/logout", headers=auth).status_code == 204  # exempt from CSRF, still authenticated
    r = stack.client.get("/v1/me", headers=auth | {WORKSPACE_HEADER: make_user(env).slug})
    assert (r.status_code, r.json()["code"]) == (403, "WORKSPACE_NOT_PERMITTED")


def test_bearer_with_several_workspaces_needs_an_explicit_permitted_one(stack, env) -> None:  # type: ignore[no-untyped-def]
    first = make_user(env)
    second_tenant, second_pid = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "tenants", id=second_tenant, slug=f"t-{second_tenant.hex[:12]}", display_name="Second", status="ACTIVE")
        ins(c, "principals", tenant_id=second_tenant, id=second_pid, issuer=ISSUER, subject=first.subject, kind="HUMAN",
            status="ACTIVE")
        ins(c, "memberships", tenant_id=second_tenant, id=uuid.uuid4(), principal_id=second_pid, role_key="reviewer",
            status="ACTIVE", granted_by=second_pid)
        c.commit()
    auth = {"Authorization": f"Bearer {stack.keys.token(sub=first.subject)}"}
    assert stack.client.get("/v1/me", headers=auth).status_code == 403  # ambiguous: no silent choice
    r = stack.client.get("/v1/me", headers=auth | {WORKSPACE_HEADER: f"t-{second_tenant.hex[:12]}"})
    assert r.json()["workspace_id"] == str(second_tenant) and r.json()["roles"] == ["reviewer"]


@pytest.mark.parametrize("variant", ["bad_signature", "expired", "wrong_scheme", "empty"])
def test_bearer_failures(stack, env, variant) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    header = {
        "bad_signature": f"Bearer {KeySet('kid-1').token(sub=user.subject)}",
        "expired": f"Bearer {stack.keys.token(sub=user.subject, exp=int(datetime.now(UTC).timestamp()) - 3600)}",
        "wrong_scheme": f"Basic {stack.keys.token(sub=user.subject)}",
        "empty": "Bearer ",
    }[variant]
    r = stack.client.get("/v1/me", headers={"Authorization": header})
    assert r.status_code == 401 and r.json()["code"] in {"AUTH_INVALID", "AUTH_EXPIRED"}


def test_bearer_in_url_is_never_accepted(stack, env) -> None:  # type: ignore[no-untyped-def]
    user = make_user(env)
    r = stack.client.get("/v1/me", params={"access_token": stack.keys.token(sub=user.subject)})
    assert (r.status_code, r.json()["code"]) == (401, "AUTH_REQUIRED")

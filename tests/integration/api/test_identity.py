"""API-004..API-007: identity, workspace listing, cookie-session workspace switch and logout (ADR-25).

Requirements: API-C-03/04 (tenant from identity, CSRF on cookie mutations), SEC-03/04, GAP-01, GAP-02.
Principals are provisioned through the #38 entry point, sessions are minted like the other API tests.
"""
import json
import uuid

from api_helpers import (
    ORIGIN,
    admin,
    cookies_from,
    err,
    example,
    make_world,
    provision_member,
    schema_check,
    session_cookie,
)
from identity_keys import ISSUER

from relayforge.api.auth.router import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from relayforge.application.provisioning.dex import dex_subject


def two_workspaces(env, role="operator"):  # type: ignore[no-untyped-def]
    user = str(uuid.uuid4())
    a = provision_member(env, user, f"ws-a-{uuid.uuid4().hex[:8]}", role)
    b = provision_member(env, user, f"ws-b-{uuid.uuid4().hex[:8]}", role)
    return user, a, b


def mutate(cookie, csrf, **extra):  # type: ignore[no-untyped-def]
    return {**cookie, CSRF_HEADER: csrf, "Origin": ORIGIN, **extra}


def test_me_returns_the_typed_principal_for_bearer_and_cookie(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    user = str(uuid.uuid4())
    slug_a, slug_b = f"ws-a-{uuid.uuid4().hex[:8]}", f"ws-b-{uuid.uuid4().hex[:8]}"
    a = provision_member(env, user, slug_a)
    provision_member(env, user, slug_b)
    token = {"Authorization": f"Bearer {keys.token(sub=dex_subject(user))}"}
    cookie, _ = session_cookie(env, a["workspace_id"], a["principal_id"])
    for headers in (cookie, {**token, "X-Workspace": slug_a}):
        r = http.get("/v1/me", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        schema_check("Me", body)
        example("api_004_me", body)
        assert body["principal"]["id"] == a["principal_id"] and body["principal"]["kind"] == "HUMAN"
        assert body["workspace_id"] == a["workspace_id"] and body["roles"] == ["operator"]
        assert r.headers["cache-control"] == "no-store"
    # two memberships and no workspace selection is ambiguous, so the bearer call is refused
    err(http.get("/v1/me", headers=token), 403, "WORKSPACE_NOT_PERMITTED")


def test_workspaces_lists_only_the_callers_memberships_and_paginates(http, env) -> None:  # type: ignore[no-untyped-def]
    _, a, b = two_workspaces(env)
    foreign = provision_member(env, str(uuid.uuid4()), f"ws-x-{uuid.uuid4().hex[:8]}")
    cookie, _ = session_cookie(env, a["workspace_id"], a["principal_id"])
    r = http.get("/v1/workspaces", headers=cookie)
    assert r.status_code == 200, r.text
    page = r.json()
    schema_check("Page_Workspace", page)
    example("api_005_workspaces", page)
    assert {w["id"] for w in page["items"]} == {a["workspace_id"], b["workspace_id"]}
    assert foreign["workspace_id"] not in json.dumps(page) and page["next_cursor"] is None
    first = http.get("/v1/workspaces", params={"limit": 1}, headers=cookie).json()
    assert len(first["items"]) == 1 and first["next_cursor"]
    second = http.get("/v1/workspaces", params={"limit": 1, "cursor": first["next_cursor"]}, headers=cookie).json()
    assert [w["id"] for w in first["items"] + second["items"]] and second["next_cursor"] is None
    assert {w["id"] for w in first["items"] + second["items"]} == {a["workspace_id"], b["workspace_id"]}
    err(http.get("/v1/workspaces", params={"cursor": "e30"}, headers=cookie), 400, "CURSOR_INVALID")
    err(http.get("/v1/workspaces"), 401, "AUTH_REQUIRED")


def test_switch_rotates_the_session_and_the_old_cookie_stops_working(http, env) -> None:  # type: ignore[no-untyped-def]
    _, a, b = two_workspaces(env)
    cookie, csrf = session_cookie(env, a["workspace_id"], a["principal_id"])
    body = {"workspace_id": b["workspace_id"]}
    err(http.post("/v1/session/workspace", json=body, headers=cookie), 403, "CSRF_FAILED")
    err(http.post("/v1/session/workspace", json=body, headers={**cookie, CSRF_HEADER: csrf}), 403, "CSRF_FAILED")
    r = http.post("/v1/session/workspace", json=body, headers=mutate(cookie, csrf))
    assert r.status_code == 200, r.text
    me = r.json()
    schema_check("Me", me)
    example("api_006_switch_workspace", me)
    assert me["workspace_id"] == b["workspace_id"] and me["principal"]["id"] == b["principal_id"]
    assert r.headers["cache-control"] == "no-store"
    fresh = cookies_from(r)
    assert fresh[SESSION_COOKIE] != cookie["Cookie"].split("=", 1)[1] and fresh[CSRF_COOKIE] != csrf
    # the previous session is revoked, the old CSRF token is useless, the new session works in the new workspace
    err(http.get("/v1/me", headers=cookie), 401, "AUTH_INVALID")
    new_cookie = {"Cookie": f"{SESSION_COOKIE}={fresh[SESSION_COOKIE]}"}
    now = http.get("/v1/me", headers=new_cookie).json()
    assert now["workspace_id"] == b["workspace_id"]
    err(http.post("/v1/session/workspace", json={"workspace_id": a["workspace_id"]},
                  headers=mutate(new_cookie, csrf)), 403, "CSRF_FAILED")
    back = http.post("/v1/session/workspace", json={"workspace_id": a["workspace_id"]},
                     headers=mutate(new_cookie, fresh[CSRF_COOKIE]))
    assert back.status_code == 200 and back.json()["workspace_id"] == a["workspace_id"]
    audit = admin(env, "SELECT actor_principal_id, decision FROM audit_events WHERE tenant_id = %s"
                  " AND event_type = 'session.workspace_switched'", (uuid.UUID(b["workspace_id"]),))
    assert audit == [(uuid.UUID(b["principal_id"]), "ALLOW")]
    live = admin(env, "SELECT count(*) FILTER (WHERE revoked_at IS NULL), count(*) FROM sessions"
                 " WHERE principal_id IN (%s, %s)", (uuid.UUID(a["principal_id"]), uuid.UUID(b["principal_id"])))
    assert live[0] == (1, 3)  # the minted session and two switches: three rows, only the last is live


def test_switch_to_the_current_workspace_also_rotates(http, env) -> None:  # type: ignore[no-untyped-def]
    _, a, _ = two_workspaces(env)
    cookie, csrf = session_cookie(env, a["workspace_id"], a["principal_id"])
    r = http.post("/v1/session/workspace", json={"workspace_id": a["workspace_id"]}, headers=mutate(cookie, csrf))
    assert r.status_code == 200 and r.json()["workspace_id"] == a["workspace_id"]
    err(http.get("/v1/me", headers=cookie), 401, "AUTH_INVALID")


def test_switch_to_a_foreign_or_missing_workspace_is_denied_audited_and_keeps_the_session(http, env) -> None:  # type: ignore[no-untyped-def]
    user, a, _ = two_workspaces(env)
    foreign = provision_member(env, str(uuid.uuid4()), f"ws-f-{uuid.uuid4().hex[:8]}")
    cookie, csrf = session_cookie(env, a["workspace_id"], a["principal_id"])
    before = admin(env, "SELECT count(*) FROM security_audit_events WHERE event_type = 'WORKSPACE_NOT_PERMITTED'"
                   " AND actor_subject = %s", (dex_subject(user),))[0][0]
    for target in (foreign["workspace_id"], str(uuid.uuid4())):
        body = err(http.post("/v1/session/workspace", json={"workspace_id": target}, headers=mutate(cookie, csrf)),
                   403, "WORKSPACE_NOT_PERMITTED")
        assert target not in json.dumps(body)
    after = admin(env, "SELECT count(*), max(reason_code) FROM security_audit_events WHERE event_type ="
                  " 'WORKSPACE_NOT_PERMITTED' AND actor_subject = %s AND actor_issuer = %s",
                  (dex_subject(user), ISSUER))[0]
    assert after[0] - before == 2 and after[1] == "SESSION_SWITCH"
    assert http.get("/v1/me", headers=cookie).status_code == 200  # the denied switch did not revoke the session
    err(http.post("/v1/session/workspace", json={"workspace_id": "not-a-uuid"}, headers=mutate(cookie, csrf)),
        422, "VALIDATION_FAILED")
    err(http.post("/v1/session/workspace", json={"workspace_id": a["workspace_id"], "tenant_id": "x"},
                  headers=mutate(cookie, csrf)), 422, "VALIDATION_FAILED")


def test_switch_is_denied_after_the_membership_is_revoked(http, env) -> None:  # type: ignore[no-untyped-def]
    _, a, b = two_workspaces(env)
    cookie, csrf = session_cookie(env, a["workspace_id"], a["principal_id"])
    admin(env, "UPDATE memberships SET status = 'REVOKED', revoked_at = now() WHERE tenant_id = %s"
          " AND principal_id = %s", (uuid.UUID(b["workspace_id"]), uuid.UUID(b["principal_id"])))
    err(http.post("/v1/session/workspace", json={"workspace_id": b["workspace_id"]}, headers=mutate(cookie, csrf)),
        403, "WORKSPACE_NOT_PERMITTED")
    ids = {w["id"] for w in http.get("/v1/workspaces", headers=cookie).json()["items"]}
    assert ids == {a["workspace_id"]}


def test_bearer_cannot_switch(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = make_world(env, keys)
    err(http.post("/v1/session/workspace", json={"workspace_id": str(w.tenant)}, headers=w.headers), 400, "BAD_REQUEST")


def test_logout_revokes_the_session_and_clears_both_cookies(http, env) -> None:  # type: ignore[no-untyped-def]
    _, a, _ = two_workspaces(env)
    cookie, csrf = session_cookie(env, a["workspace_id"], a["principal_id"])
    err(http.post("/auth/logout", headers=cookie), 403, "CSRF_FAILED")
    r = http.post("/auth/logout", headers=mutate(cookie, csrf))
    assert r.status_code == 204 and r.content == b""
    cleared = cookies_from(r)
    assert cleared[SESSION_COOKIE] in ('""', "") and cleared[CSRF_COOKIE] in ('""', "")
    err(http.get("/v1/me", headers=cookie), 401, "AUTH_INVALID")
    err(http.post("/auth/logout", headers=mutate(cookie, csrf)), 401, "AUTH_INVALID")

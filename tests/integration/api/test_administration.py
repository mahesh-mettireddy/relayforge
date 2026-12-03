"""API-110..112, API-115, API-116: memberships and workspace settings (DATA-T03, DATA-T06, SEC-11, SEC-27).

A membership grants nothing by itself. Creating or changing one bumps the revocation epoch and a revoked
member loses access on the next request. Settings change only with the revision the caller read.
"""

import uuid

import psycopg
from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie
from dbseed import ins
from identity_keys import ISSUER

from relayforge.api.auth.router import CSRF_HEADER

PERMS = ("membership:read", "membership:write", "workspace:read", "workspace:write", "run:read", "identity:read")


def world(env, keys, perms=PERMS):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="m")


def epoch(env, w):  # type: ignore[no-untyped-def]
    return admin(env, "SELECT revocation_epoch FROM tenants WHERE id = %s", (w.tenant,))[0][0]


def ref(subject=None, issuer=ISSUER):  # type: ignore[no-untyped-def]
    return {"issuer": issuer, "subject": subject or f"sub-{uuid.uuid4().hex}"}


def test_a_member_is_added_listed_and_holds_no_permission(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    page = http.get("/v1/memberships", headers=w.headers)
    assert page.status_code == 200, page.text
    schema_check("Page_Membership", page.json())
    assert str(w.principal) in [m["principal"]["id"] for m in page.json()["items"]]
    before = epoch(env, w)
    person = ref()
    key = idem()
    r = http.post("/v1/memberships", json={"principal_ref": person, "role_key": "auditor"}, headers={**w.headers, **key})
    assert r.status_code == 201, r.text
    member = r.json()
    schema_check("Membership", member)
    example("api_111_membership", member)
    assert member["role_key"] == "auditor" and member["status"] == "ACTIVE" and member["granted_by"] == str(w.principal)
    assert member["principal"]["kind"] == "HUMAN" and member["principal"]["display_name"] is None
    assert member["revoked_at"] is None and member["revision"] == 1 and r.headers["etag"] == '"1"'
    assert epoch(env, w) == before + 1
    replay = http.post("/v1/memberships", json={"principal_ref": person, "role_key": "auditor"}, headers={**w.headers, **key})
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true" and replay.json() == member
    assert epoch(env, w) == before + 1
    err(http.post("/v1/memberships", json={"principal_ref": person, "role_key": "operator"}, headers={**w.headers, **idem()}),
        409, "DUPLICATE_NAME")
    # a membership alone gives no access (SEC-11): the new member authenticates and is denied everything
    assert admin(env, "SELECT count(*) FROM grants WHERE tenant_id = %s AND principal_id = %s",
                 (w.tenant, member["principal"]["id"])) == [(0,)]
    bearer = {"Authorization": f"Bearer {keys.token(sub=person['subject'])}"}
    me = http.get("/v1/me", headers=bearer)
    assert me.status_code == 200 and me.json()["permissions"] == [] and me.json()["roles"] == ["auditor"]
    err(http.get("/v1/runs", headers=bearer), 403, "FORBIDDEN")
    assert admin(env, "SELECT data ->> 'created_principal' FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'membership.created'", (w.tenant,)) == [("true",)]
    only = http.get("/v1/memberships", params={"status": "ACTIVE", "limit": 1}, headers=w.headers).json()
    assert len(only["items"]) == 1 and only["next_cursor"]
    assert http.get("/v1/memberships", params={"status": "REVOKED"}, headers=w.headers).json()["items"] == []
    err(http.get("/v1/memberships", params={"status": "GONE"}, headers=w.headers), 422, "VALIDATION_FAILED")


def test_a_membership_request_is_validated(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)

    def post(**over):  # type: ignore[no-untyped-def]
        body = {"principal_ref": ref(), "role_key": "operator"}
        body.update(over)
        return http.post("/v1/memberships", json=body, headers={**w.headers, **idem()})

    err(post(role_key="superuser"), 422, "VALIDATION_FAILED")
    err(post(principal_ref=ref(issuer="https://evil.example")), 422, "VALIDATION_FAILED")
    err(post(principal_ref={"issuer": ISSUER}), 422, "VALIDATION_FAILED")
    err(post(role_key=""), 422, "VALIDATION_FAILED")
    err(post(tenant_id=str(w.tenant)), 422, "VALIDATION_FAILED")
    err(http.post("/v1/memberships", json={"principal_ref": ref(), "role_key": "operator"}, headers=w.headers), 400,
        "IDEMPOTENCY_KEY_REQUIRED")
    assert admin(env, "SELECT count(*) FROM memberships WHERE tenant_id = %s AND granted_by = %s",
                 (w.tenant, w.principal)) == [(0,)]  # no refused request wrote a row
    # a revoked principal cannot be given a membership
    revoked = ref()
    pid = uuid.uuid4()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "principals", tenant_id=w.tenant, id=pid, issuer=ISSUER, subject=revoked["subject"], kind="HUMAN",
            status="REVOKED", revoked_at="2025-01-01T00:00:00+00:00")
        c.commit()
    err(post(principal_ref=revoked), 422, "VALIDATION_FAILED")


def test_a_membership_is_changed_with_its_revision(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    person = ref()
    member = http.post("/v1/memberships", json={"principal_ref": person, "role_key": "operator"},
                       headers={**w.headers, **idem()}).json()
    url = f"/v1/memberships/{member['id']}"
    body = {"role_key": "integration_engineer", "reason": "moved to integrations"}
    err(http.patch(url, json=body, headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.patch(url, json=body, headers={**w.headers, **idem(), "If-Match": '"9"'}), 412, "PRECONDITION_FAILED")
    err(http.patch(url, json={"reason": "nothing to change"}, headers={**w.headers, **idem(), "If-Match": '"1"'}), 422,
        "VALIDATION_FAILED")
    err(http.patch(url, json={"role_key": "auditor"}, headers={**w.headers, **idem(), "If-Match": '"1"'}), 422,
        "VALIDATION_FAILED")  # a reason is required
    err(http.patch(url, json={**body, "role_key": "superuser"}, headers={**w.headers, **idem(), "If-Match": '"1"'}), 422,
        "VALIDATION_FAILED")
    before = epoch(env, w)
    key = idem()
    r = http.patch(url, json=body, headers={**w.headers, **key, "If-Match": '"1"'})
    assert r.status_code == 200, r.text
    changed = r.json()
    schema_check("Membership", changed)
    assert changed["role_key"] == "integration_engineer" and changed["status"] == "ACTIVE" and changed["revision"] == 2
    assert r.headers["etag"] == '"2"' and epoch(env, w) == before + 1
    assert http.patch(url, json=body, headers={**w.headers, **key, "If-Match": '"1"'}).headers["idempotent-replayed"] == "true"
    # revoke: the member loses access on the next request and their sessions end
    bearer = {"Authorization": f"Bearer {keys.token(sub=person['subject'])}"}
    assert http.get("/v1/me", headers=bearer).status_code == 200
    gone = http.patch(url, json={"status": "REVOKED", "reason": "left the team"},
                      headers={**w.headers, **idem(), "If-Match": '"2"'})
    assert gone.status_code == 200, gone.text
    revoked = gone.json()
    schema_check("Membership", revoked)
    example("api_112_revoked_membership", revoked)
    assert revoked["status"] == "REVOKED" and revoked["revoked_by"] == str(w.principal) and revoked["revoked_at"]
    assert revoked["reason"] == "left the team" and revoked["revision"] == 3 and revoked["role_key"] == "integration_engineer"
    assert http.get("/v1/me", headers=bearer).status_code in (401, 403)
    err(http.patch(url, json={"role_key": "auditor", "reason": "again"},
                   headers={**w.headers, **idem(), "If-Match": '"3"'}), 422, "VALIDATION_FAILED")  # revoked is final
    assert admin(env, "SELECT data ->> 'reason', data ->> 'to_role' FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'membership.updated' ORDER BY occurred_at DESC LIMIT 1", (w.tenant,)) == [("left the team", "integration_engineer")]
    err(http.patch(f"/v1/memberships/{uuid.uuid4()}", json=body, headers={**w.headers, **idem(), "If-Match": '"1"'}), 404, "NOT_FOUND")
    # the same principal never holds both sides of the maker and checker pair (SEC-27)
    other = ref()
    first = http.post("/v1/memberships", json={"principal_ref": other, "role_key": "auditor"}, headers={**w.headers, **idem()}).json()
    admin(env, "INSERT INTO memberships (tenant_id, id, principal_id, role_key, status, granted_by) VALUES (%s,%s,%s,'operator',"
          "'ACTIVE',%s)", (w.tenant, uuid.uuid4(), first["principal"]["id"], w.principal))
    err(http.patch(f"/v1/memberships/{first['id']}", json={"role_key": "reviewer", "reason": "swap"},
                   headers={**w.headers, **idem(), "If-Match": '"1"'}), 422, "VALIDATION_FAILED")


def test_membership_access_is_default_deny_isolated_and_csrf_protected(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    reader = world(env, keys, perms=("membership:read",))
    err(http.post("/v1/memberships", json={"principal_ref": ref(), "role_key": "operator"},
                  headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    assert admin(env, "SELECT decision FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'membership.created.denied'", (reader.tenant,)) == [("DENY",)]
    err(http.get("/v1/memberships", headers=world(env, keys, perms=("run:read",)).headers), 403, "FORBIDDEN")
    member = http.post("/v1/memberships", json={"principal_ref": ref(), "role_key": "operator"},
                       headers={**w.headers, **idem()}).json()
    other = world(env, keys)
    err(http.patch(f"/v1/memberships/{member['id']}", json={"status": "REVOKED", "reason": "x"},
                   headers={**other.headers, **idem(), "If-Match": '"1"'}), 404, "NOT_FOUND")
    assert member["id"] not in str(http.get("/v1/memberships", headers=other.headers).json())
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    body = {"principal_ref": ref(), "role_key": "operator"}
    err(http.post("/v1/memberships", json=body, headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    assert http.post("/v1/memberships", json=body,
                     headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN}).status_code == 201


def test_settings_are_read_and_changed_with_their_revision(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    r = http.get("/v1/workspace-settings", headers=w.headers)
    assert r.status_code == 200, r.text
    first = r.json()
    schema_check("WorkspaceSettings", first)
    assert r.headers["etag"] == f'"{first["revision"]}"' and first["quotas"]["max_concurrent_runs"] == 5
    assert first["quotas"]["max_artifact_bytes_each"] is None and first["run_budget_ceilings"] == {}
    url = "/v1/workspace-settings"
    patch = {"quotas": {"max_runs_per_hour": 20, "max_concurrent_runs": None, "max_artifact_bytes_each": 1000,
                        "max_artifact_bytes_total": 50000},
             "run_budget_ceilings": {"TOKENS": "500000", "COST": "25.50"}, "retention_days": {"audit": 365, "artifact": 30}}
    err(http.patch(url, json=patch, headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.patch(url, json=patch, headers={**w.headers, **idem(), "If-Match": '"9"'}), 412, "PRECONDITION_FAILED")
    err(http.patch(url, json={}, headers={**w.headers, **idem(), "If-Match": '"1"'}), 422, "VALIDATION_FAILED")
    key = idem()
    ok = http.patch(url, json=patch, headers={**w.headers, **key, "If-Match": '"1"'})
    assert ok.status_code == 200, ok.text
    updated = ok.json()
    schema_check("WorkspaceSettings", updated)
    example("api_116_workspace_settings", updated)
    assert updated["quotas"] == {"max_concurrent_runs": None, "max_runs_per_hour": 20, "max_artifact_bytes_each": 1000,
                                 "max_artifact_bytes_total": 50000}  # null clears a quota, an omitted key is kept
    assert updated["run_budget_ceilings"] == {"COST": "25.5", "TOKENS": "500000"}
    assert updated["retention_days"] == {"artifact": 30, "audit": 365} and updated["updated_by"] == str(w.principal)
    assert updated["revision"] == 2 and ok.headers["etag"] == '"2"'
    replay = http.patch(url, json=patch, headers={**w.headers, **key, "If-Match": '"1"'})
    assert replay.headers["idempotent-replayed"] == "true" and replay.json() == updated
    assert http.get(url, headers=w.headers).json() == updated
    assert admin(env, "SELECT data ->> 'from_revision', data -> 'quota_fields' FROM audit_events WHERE tenant_id = %s"
                 " AND event_type = 'workspace_settings.updated'", (w.tenant,)) == [
        ("1", ["max_artifact_bytes_each", "max_artifact_bytes_total", "max_concurrent_runs", "max_runs_per_hour"])]
    # a partial update keeps everything else
    part = http.patch(url, json={"quotas": {"max_runs_per_hour": 7}}, headers={**w.headers, **idem(), "If-Match": '"2"'}).json()
    assert part["quotas"]["max_runs_per_hour"] == 7 and part["quotas"]["max_artifact_bytes_each"] == 1000
    assert part["retention_days"] == updated["retention_days"] and part["revision"] == 3
    # the settings are enforced where they apply: a 1000 byte artifact quota refuses a larger upload
    admin(env, "INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, status, granted_by)"
          " VALUES (%s,%s,%s,'artifact:write','workspace','ACTIVE',%s)", (w.tenant, uuid.uuid4(), w.principal, w.seed.checker))
    big = http.post("/v1/artifacts", content=b"x" * 2000, headers={**w.headers, **idem(), "Content-Type": "text/plain"})
    err(big, 413, "PAYLOAD_TOO_LARGE")


def test_settings_changes_are_bounded_and_authorized(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    url = "/v1/workspace-settings"

    def patch(body):  # type: ignore[no-untyped-def]
        return http.patch(url, json=body, headers={**w.headers, **idem(), "If-Match": '"1"'})

    for body in (
        {"retention_days": {"audit": 0}}, {"retention_days": {"audit": 3651}}, {"retention_days": {"forever": 30}},
        {"quotas": {"max_runs_per_hour": -1}}, {"quotas": {"unknown_quota": 1}}, {"run_budget_ceilings": {"TOKENS": "lots"}},
        {"run_budget_ceilings": {"GOLD": "1"}}, {"run_budget_ceilings": {"TOKENS": "-5"}}, {"tenant_id": str(w.tenant)},
        {"quotas": {"max_artifact_bytes_each": 9 * 1024 * 1024}},  # above the 8 MiB hard cap of one artifact
        {"quotas": {"max_artifact_bytes_each": 500, "max_artifact_bytes_total": 100}},
    ):
        err(patch(body), 422, "VALIDATION_FAILED")
    assert http.get(url, headers=w.headers).json()["revision"] == 1  # nothing was written by the refused requests
    reader = world(env, keys, perms=("workspace:read",))
    err(http.patch(url, json={"quotas": {"max_runs_per_hour": 1}}, headers={**reader.headers, **idem(), "If-Match": '"1"'}),
        403, "FORBIDDEN")
    assert admin(env, "SELECT decision FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'workspace_settings.updated.denied'", (reader.tenant,)) == [("DENY",)]
    err(http.get(url, headers=world(env, keys, perms=("run:read",)).headers), 403, "FORBIDDEN")
    err(http.get(url), 401, "AUTH_REQUIRED")
    other = world(env, keys)
    assert http.patch(url, json={"quotas": {"max_runs_per_hour": 99}}, headers={**other.headers, **idem(), "If-Match": '"1"'}
                      ).status_code == 200
    assert http.get(url, headers=w.headers).json()["quotas"]["max_runs_per_hour"] is None  # another workspace's change
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    err(http.patch(url, json={"quotas": {"max_runs_per_hour": 3}}, headers={**cookie, **idem(), "If-Match": '"1"'}), 403,
        "CSRF_FAILED")
    assert http.patch(url, json={"quotas": {"max_runs_per_hour": 3}},
                      headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN, "If-Match": '"1"'}).status_code == 200

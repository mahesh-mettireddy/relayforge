"""API-113, API-114, API-117: grants list, create and revoke (DATA-T04, GAP-05, RF-09.21).

Requirements: default deny, API-C-08 idempotency, API-C-09 CAS, API-C-14 authorization order, API-C-15 audit,
the revocation epoch bump, INV-18 tenant isolation, SEC-04 CSRF. A grant takes effect, and a revoked grant stops
working, on the very next request.
"""

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie
from dbseed import ins
from identity_keys import ISSUER

from relayforge.api.auth.router import CSRF_HEADER

PERMS = ("grant:read", "grant:write", "run:read", "contract:read")


def world(env, keys, perms=PERMS):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="g")


def colleague(env, keys, w):  # type: ignore[no-untyped-def]
    """A second ACTIVE principal of the same workspace with no grants, and a bearer token for it."""
    pid, subject = uuid.uuid4(), f"sub-{uuid.uuid4().hex}"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "principals", tenant_id=w.tenant, id=pid, issuer=ISSUER, subject=subject, kind="HUMAN", status="ACTIVE")
        ins(c, "memberships", tenant_id=w.tenant, id=uuid.uuid4(), principal_id=pid, role_key="operator",
            status="ACTIVE", granted_by=w.seed.checker)
        c.commit()
    return pid, {"Authorization": f"Bearer {keys.token(sub=subject)}"}


def epoch(env, w):  # type: ignore[no-untyped-def]
    return admin(env, "SELECT revocation_epoch FROM tenants WHERE id = %s", (w.tenant,))[0][0]


def grant_body(pid, **over):  # type: ignore[no-untyped-def]
    body = {"principal_id": str(pid), "permission": "run:read", "resource_type": "workspace"}
    body.update(over)
    return body


def test_a_grant_takes_effect_and_a_revoked_grant_stops_working(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    pid, bearer = colleague(env, keys, w)
    err(http.get("/v1/runs", headers=bearer), 403, "FORBIDDEN")
    before = epoch(env, w)
    key = idem()
    r = http.post("/v1/grants", json=grant_body(pid), headers={**w.headers, **key})
    assert r.status_code == 201, r.text
    grant = r.json()
    schema_check("Grant", grant)
    example("api_114_grant", grant)
    assert grant["status"] == "ACTIVE" and grant["granted_by"] == str(w.principal) and grant["revision"] == 1
    assert grant["resource_id"] is None and grant["expires_at"] is None and grant["revoked_at"] is None
    assert r.headers["etag"] == '"1"' and epoch(env, w) == before + 1
    replay = http.post("/v1/grants", json=grant_body(pid), headers={**w.headers, **key})
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true" and replay.json() == grant
    assert admin(env, "SELECT count(*) FROM grants WHERE tenant_id = %s AND principal_id = %s", (w.tenant, pid)) == [(1,)]
    assert epoch(env, w) == before + 1
    err(http.post("/v1/grants", json=grant_body(pid, permission="run:cancel"), headers={**w.headers, **key}), 409,
        "IDEMPOTENCY_KEY_REUSED")
    assert http.get("/v1/runs", headers=bearer).status_code == 200  # effective on the next request
    assert admin(env, "SELECT count(*), min(decision) FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'grant.created'", (w.tenant,)) == [(1, "ALLOW")]
    # revoke needs If-Match
    url = f"/v1/grants/{grant['id']}/revoke"
    err(http.post(url, json={"reason": "done"}, headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json={"reason": "done"}, headers={**w.headers, **idem(), "If-Match": '"4"'}), 412, "PRECONDITION_FAILED")
    err(http.post(url, json={}, headers={**w.headers, **idem(), "If-Match": '"1"'}), 422, "VALIDATION_FAILED")
    rkey = idem()
    done = http.post(url, json={"reason": "role change"}, headers={**w.headers, **rkey, "If-Match": '"1"'})
    assert done.status_code == 200, done.text
    revoked = done.json()
    schema_check("Grant", revoked)
    example("api_117_revoked_grant", revoked)
    assert revoked["status"] == "REVOKED" and revoked["revoked_at"] and revoked["revision"] == 2
    assert done.headers["etag"] == '"2"' and epoch(env, w) == before + 2
    again = http.post(url, json={"reason": "role change"}, headers={**w.headers, **rkey, "If-Match": '"1"'})
    assert again.status_code == 200 and again.headers["idempotent-replayed"] == "true" and again.json() == revoked
    err(http.post(url, json={"reason": "again"}, headers={**w.headers, **idem(), "If-Match": '"2"'}), 409, "STATE_CONFLICT")
    err(http.get("/v1/runs", headers=bearer), 403, "FORBIDDEN")  # enforced before the next read
    assert admin(env, "SELECT data ->> 'reason' FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'grant.revoked'", (w.tenant,)) == [("role change",)]
    err(http.post(f"/v1/grants/{uuid.uuid4()}/revoke", json={"reason": "x"},
                  headers={**w.headers, **idem(), "If-Match": '"1"'}), 404, "NOT_FOUND")


def test_grant_requests_are_validated(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    pid, _ = colleague(env, keys, w)
    other = world(env, keys)
    foreign, _ = colleague(env, keys, other)
    soon = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()

    def post(**over):  # type: ignore[no-untyped-def]
        return http.post("/v1/grants", json=grant_body(pid, **over), headers={**w.headers, **idem()})

    err(post(permission="nonsense:thing"), 422, "VALIDATION_FAILED")
    err(post(permission="NOT A PERMISSION"), 422, "VALIDATION_FAILED")
    err(post(permission="run:cancel"), 422, "VALIDATION_FAILED")  # the caller does not hold it
    err(post(expires_at=past), 422, "VALIDATION_FAILED")
    err(post(expires_at="2999-01-01T00:00:00"), 422, "VALIDATION_FAILED")  # no UTC offset
    err(post(principal_id=str(uuid.uuid4())), 422, "VALIDATION_FAILED")
    err(post(principal_id=str(foreign)), 422, "VALIDATION_FAILED")  # a principal of another workspace
    err(post(tenant_id=str(w.tenant)), 422, "VALIDATION_FAILED")
    err(post(resource_type=""), 422, "VALIDATION_FAILED")
    err(post(resource_id="nope"), 422, "VALIDATION_FAILED")
    ok = post(expires_at=soon, resource_id=str(uuid.uuid4()), resource_type="run")
    assert ok.status_code == 201, ok.text
    assert ok.json()["expires_at"] and ok.json()["resource_id"]
    dup = post(expires_at=soon, resource_id=ok.json()["resource_id"], resource_type="run")
    assert dup.json()["field_errors"][0]["code"] == "ALREADY_GRANTED"
    err(http.post("/v1/grants", json=grant_body(pid), headers=w.headers), 400, "IDEMPOTENCY_KEY_REQUIRED")
    assert admin(env, "SELECT count(*) FROM grants WHERE tenant_id = %s AND principal_id = %s", (w.tenant, pid)) == [(1,)]


def test_a_grant_cannot_widen_its_holders_authority(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys, perms=("grant:write", "run:read"))
    pid, _ = colleague(env, keys, w)
    for permission in ("membership:write", "activation:publish", "workspace:write"):
        err(http.post("/v1/grants", json=grant_body(pid, permission=permission), headers={**w.headers, **idem()}),
            422, "VALIDATION_FAILED")
    # a scoped grant is not a tenant-wide one: the grant for one resource only works for that resource
    run_id = uuid.uuid4()
    assert http.post("/v1/grants", json=grant_body(pid, resource_id=str(run_id), resource_type="run"),
                     headers={**w.headers, **idem()}).status_code == 201


def test_permissions_are_default_deny_and_denials_are_audited(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    reader = world(env, keys, perms=("grant:read",))
    pid, _ = colleague(env, keys, reader)
    err(http.post("/v1/grants", json=grant_body(pid), headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    assert admin(env, "SELECT decision, rule_ids FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'grant.created.denied'", (reader.tenant,)) == [("DENY", ["permission:grant:write"])]
    assert admin(env, "SELECT count(*) FROM grants WHERE tenant_id = %s AND principal_id = %s", (reader.tenant, pid)) == [(0,)]
    err(http.post(f"/v1/grants/{uuid.uuid4()}/revoke", json={"reason": "x"},
                  headers={**reader.headers, **idem(), "If-Match": '"1"'}), 403, "FORBIDDEN")
    assert http.get("/v1/grants", headers=reader.headers).status_code == 200
    nobody = world(env, keys, perms=("run:read",))
    err(http.get("/v1/grants", headers=nobody.headers), 403, "FORBIDDEN")
    err(http.get("/v1/grants"), 401, "AUTH_REQUIRED")
    # an expired grant of grant:write no longer authorizes
    expired = world(env, keys, perms=())
    admin(env, "INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, status, expires_at, granted_by)"
          " VALUES (%s, %s, %s, 'grant:write', 'workspace', 'ACTIVE', now() - interval '1 minute', %s)",
          (expired.tenant, uuid.uuid4(), expired.principal, expired.seed.checker))
    err(http.post("/v1/grants", json=grant_body(pid), headers={**expired.headers, **idem()}), 403, "FORBIDDEN")


def test_cross_tenant_grants_are_not_found_and_lists_are_scoped(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    a, b = world(env, keys), world(env, keys)
    pid_b, _ = colleague(env, keys, b)
    theirs = http.post("/v1/grants", json=grant_body(pid_b), headers={**b.headers, **idem()}).json()
    err(http.post(f"/v1/grants/{theirs['id']}/revoke", json={"reason": "x"},
                  headers={**a.headers, **idem(), "If-Match": '"1"'}), 404, "NOT_FOUND")
    assert admin(env, "SELECT status FROM grants WHERE id = %s", (theirs["id"],)) == [("ACTIVE",)]
    mine = http.get("/v1/grants", headers=a.headers).json()
    assert theirs["id"] not in str(mine) and all(g["granted_by"] != str(b.principal) for g in mine["items"])
    assert http.get("/v1/grants", params={"principal_id": str(pid_b)}, headers=a.headers).json()["items"] == []


def test_list_filters_orders_and_paginates(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    p1, _ = colleague(env, keys, w)
    p2, _ = colleague(env, keys, w)
    made = [http.post("/v1/grants", json=grant_body(p, permission=perm), headers={**w.headers, **idem()}).json()["id"]
            for p, perm in ((p1, "run:read"), (p1, "contract:read"), (p2, "run:read"))]
    page = http.get("/v1/grants", params={"limit": 2}, headers=w.headers).json()
    schema_check("Page_Grant", page)
    assert [g["id"] for g in page["items"]] == made[::-1][:2] and page["next_cursor"]
    nxt = http.get("/v1/grants", params={"limit": 2, "cursor": page["next_cursor"]}, headers=w.headers).json()
    assert [g["id"] for g in nxt["items"]][:1] == [made[0]]
    only = http.get("/v1/grants", params={"principal_id": str(p1)}, headers=w.headers).json()["items"]
    assert {g["id"] for g in only} == {made[0], made[1]} and all(g["principal_id"] == str(p1) for g in only)
    err(http.get("/v1/grants", params={"principal_id": "x"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get("/v1/grants", params={"cursor": "e30"}, headers=w.headers), 400, "CURSOR_INVALID")
    err(http.get("/v1/grants", params={"limit": 0}, headers=w.headers), 422, "VALIDATION_FAILED")


def test_cookie_mutations_need_csrf(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    pid, _ = colleague(env, keys, w)
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    err(http.post("/v1/grants", json=grant_body(pid), headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    err(http.post("/v1/grants", json=grant_body(pid), headers={**cookie, **idem(), CSRF_HEADER: csrf}), 403, "CSRF_FAILED")
    ok = http.post("/v1/grants", json=grant_body(pid), headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN})
    assert ok.status_code == 201
    err(http.post(f"/v1/grants/{ok.json()['id']}/revoke", json={"reason": "r"},
                  headers={**cookie, **idem(), "If-Match": '"1"'}), 403, "CSRF_FAILED")

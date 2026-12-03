"""API-090, API-091, API-092: audit query and export requests (DATA-T50, DATA-T53, RF-09.x).

The query is tenant isolated and returns sanitized fields only, and it is itself audited. An export request is
recorded and stays honest: no worker produces the file yet, so it never reads as READY on its own.
"""

import uuid
from datetime import UTC, datetime, timedelta

from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie
from psycopg.types.json import Jsonb

from relayforge.api.auth.router import CSRF_HEADER

PERMS = ("audit:read", "audit:export", "run:read")


def world(env, keys, perms=PERMS):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="u")


def add_event(env, w, event_type, *, at=None, run=None, data=None, decision="ALLOW"):  # type: ignore[no-untyped-def]
    eid = uuid.uuid4()
    admin(env, "INSERT INTO audit_events (tenant_id, id, occurred_at, run_id, event_type, actor_kind,"
          " actor_principal_id, decision, rule_ids, reason_code, request_id, data) VALUES"
          " (%s,%s,%s,%s,%s,'HUMAN',%s,%s,%s,'OK','req-1',%s)",
          (w.tenant, eid, at or datetime.now(UTC), run, event_type, w.principal, decision, ["permission:x:y"],
           Jsonb(data or {"count": 1})))
    return eid


def export_body(**over):  # type: ignore[no-untyped-def]
    now = datetime.now(UTC)
    body = {"filter": {"from": (now - timedelta(days=1)).isoformat(), "to": now.isoformat()}, "format": "ndjson"}
    body.update(over)
    return body


def test_the_audit_query_is_scoped_filtered_and_itself_audited(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    base = datetime.now(UTC) - timedelta(hours=3)
    ids = [add_event(env, w, "test.alpha", at=base + timedelta(minutes=i), run=w.seed.run if i < 2 else None,
                     data={"count": i, "token": "must-not-leave", "secret": "x"}) for i in range(4)]
    add_event(env, w, "test.beta", at=base, decision=None)
    r = http.get("/v1/audit", params={"event_type": "test.alpha"}, headers=w.headers)
    assert r.status_code == 200, r.text
    page = r.json()
    schema_check("Page_AuditEvent", page)
    example("api_090_audit_page", {**page, "items": page["items"][:2]})
    assert [e["id"] for e in page["items"]] == [str(i) for i in reversed(ids)]  # newest first
    assert "must-not-leave" not in r.text and all("token" not in e["data"] and "secret" not in e["data"] for e in page["items"])
    assert page["items"][0]["rule_ids"] == ["permission:x:y"] and page["items"][0]["reason_code"] == "OK"
    assert page["items"][0]["actor_kind"] == "HUMAN" and page["items"][0]["actor_principal_id"] == str(w.principal)
    assert "entry_hash" not in r.text and "prev_hash" not in r.text and "chain_seq" not in r.text
    assert len(http.get("/v1/audit", params={"run_id": str(w.seed.run), "event_type": "test.alpha"}, headers=w.headers).json()["items"]) == 2
    window = http.get("/v1/audit", params={"event_type": "test.alpha", "from": (base + timedelta(minutes=1)).isoformat(),
                                           "to": (base + timedelta(minutes=2)).isoformat()}, headers=w.headers).json()
    assert {e["id"] for e in window["items"]} == {str(ids[1]), str(ids[2])}
    nulls = http.get("/v1/audit", params={"event_type": "test.beta"}, headers=w.headers).json()["items"]
    assert nulls[0]["decision"] is None
    first = http.get("/v1/audit", params={"event_type": "test.alpha", "limit": 3}, headers=w.headers).json()
    assert len(first["items"]) == 3 and first["next_cursor"]
    rest = http.get("/v1/audit", params={"event_type": "test.alpha", "limit": 3, "cursor": first["next_cursor"]},
                    headers=w.headers).json()
    assert [e["id"] for e in rest["items"]] == [str(ids[0])] and rest["next_cursor"] is None
    # each query is itself an audit event that names the filters it used and holds no value
    queried = admin(env, "SELECT data::text FROM audit_events WHERE tenant_id = %s AND event_type = 'audit.queried'"
                    " ORDER BY occurred_at", (w.tenant,))
    assert len(queried) >= 5 and '"filters": ["event_type"]' in queried[0][0] and "test.alpha" not in queried[0][0]
    err(http.get("/v1/audit", params={"from": "yesterday"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get("/v1/audit", params={"run_id": "x"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get("/v1/audit", params={"cursor": "e30"}, headers=w.headers), 400, "CURSOR_INVALID")
    err(http.get("/v1/audit", params={"limit": 500}, headers=w.headers), 422, "VALIDATION_FAILED")


def test_audit_reads_are_default_deny_and_isolated(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    a, b = world(env, keys), world(env, keys)
    add_event(env, b, "test.only-b")
    err(http.get("/v1/audit", headers=world(env, keys, perms=("run:read",)).headers), 403, "FORBIDDEN")
    err(http.get("/v1/audit"), 401, "AUTH_REQUIRED")
    seen = http.get("/v1/audit", params={"event_type": "test.only-b"}, headers=a.headers).json()["items"]
    assert seen == []
    assert len(http.get("/v1/audit", params={"event_type": "test.only-b"}, headers=b.headers).json()["items"]) == 1
    assert "test.only-b" not in {e["event_type"] for e in http.get("/v1/audit", headers=a.headers).json()["items"]}


def test_an_export_request_is_recorded_and_stays_honest(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    key = idem()
    body = export_body(format="csv")
    body["filter"]["event_type"] = "test.alpha"
    r = http.post("/v1/audit/exports", json=body, headers={**w.headers, **key})
    assert r.status_code == 202, r.text
    export = r.json()
    schema_check("AuditExport", export)
    example("api_091_audit_export", export)
    assert export["state"] == "REQUESTED" and export["format"] == "csv" and export["artifact_id"] is None
    assert export["row_count"] is None and export["requested_by"] == str(w.principal) and export["revision"] == 1
    assert export["filter"]["event_type"] == "test.alpha" and export["links"] == {"self": {"href": f"/v1/audit/exports/{export['id']}"}}
    replay = http.post("/v1/audit/exports", json=body, headers={**w.headers, **key})
    assert replay.status_code == 202 and replay.headers["idempotent-replayed"] == "true" and replay.json() == export
    assert admin(env, "SELECT count(*) FROM audit_exports WHERE tenant_id = %s AND requested_by = %s",
                 (w.tenant, w.principal)) == [(1,)]
    assert admin(env, "SELECT decision FROM audit_events WHERE tenant_id = %s AND event_type = 'audit.export_requested'",
                 (w.tenant,)) == [("ALLOW",)]
    got = http.get(f"/v1/audit/exports/{export['id']}", headers=w.headers)
    assert got.status_code == 200 and got.json() == export
    # no worker produces the file: a request that was not produced in time reads as expired, never as pending forever
    admin(env, "UPDATE audit_exports SET expires_at = now() - interval '1 minute' WHERE id = %s", (export["id"],))
    assert http.get(f"/v1/audit/exports/{export['id']}", headers=w.headers).json()["state"] == "EXPIRED"
    # a finished export (written by the worker role) links its artifact
    art = uuid.uuid4()
    admin(env, "INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256, sensitivity,"
          " storage_ref, retention_class, state) VALUES (%s,%s,'EXPORT','application/x-ndjson',0,%s,'CONFIDENTIAL',"
          "'pg:x','ret:artifact','ACTIVE')", (w.tenant, art, b"\0" * 32))
    admin(env, "UPDATE audit_exports SET state = 'READY', artifact_id = %s, row_count = 7,"
          " expires_at = now() + interval '1 day' WHERE id = %s", (art, export["id"]))
    ready = http.get(f"/v1/audit/exports/{export['id']}", headers=w.headers).json()
    schema_check("AuditExport", ready)
    assert ready["state"] == "READY" and ready["row_count"] == 7 and ready["links"]["artifact"] == {"href": f"/v1/artifacts/{art}"}


def test_export_requests_are_validated_and_authorized(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    now = datetime.now(UTC)

    def post(body, **hdr):  # type: ignore[no-untyped-def]
        return http.post("/v1/audit/exports", json=body, headers={**w.headers, **idem(), **hdr})

    err(post(export_body(filter={"from": now.isoformat(), "to": (now - timedelta(days=1)).isoformat()})), 422, "VALIDATION_FAILED")
    err(post(export_body(filter={"from": "2025-01-01T00:00:00", "to": "2025-02-01T00:00:00"})), 422, "VALIDATION_FAILED")
    err(post(export_body(format="xlsx")), 422, "VALIDATION_FAILED")
    err(post(export_body(filter={"from": now.isoformat()})), 422, "VALIDATION_FAILED")
    bad = export_body()
    bad["filter"]["tenant_id"] = str(w.tenant)
    err(post(bad), 422, "VALIDATION_FAILED")
    err(http.post("/v1/audit/exports", json=export_body(), headers=w.headers), 400, "IDEMPOTENCY_KEY_REQUIRED")
    assert admin(env, "SELECT count(*) FROM audit_exports WHERE tenant_id = %s AND requested_by = %s",
                 (w.tenant, w.principal)) == [(0,)]
    reader = world(env, keys, perms=("audit:read",))
    err(http.post("/v1/audit/exports", json=export_body(), headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    assert admin(env, "SELECT decision FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'audit.export_requested.denied'", (reader.tenant,)) == [("DENY",)]
    err(http.get(f"/v1/audit/exports/{uuid.uuid4()}", headers=w.headers), 404, "NOT_FOUND")
    mine = post(export_body()).json()
    other = world(env, keys)
    err(http.get(f"/v1/audit/exports/{mine['id']}", headers=other.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/audit/exports/{mine['id']}", headers=reader.headers), 403, "FORBIDDEN")
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    err(http.post("/v1/audit/exports", json=export_body(), headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    assert http.post("/v1/audit/exports", json=export_body(),
                     headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN}).status_code == 202

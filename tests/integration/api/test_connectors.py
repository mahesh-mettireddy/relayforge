"""API-010..API-017: connectors, revisions, validation requests and capabilities (DATA-T08..T12, ADR-27).

Requirements: API-C-08 idempotency, API-C-09 CAS, API-C-10 asynchronous work (outbox START_VALIDATION consumed by
the ValidationWorkflow), API-C-14, API-C-15, API-C-16 (secret references only), INV-18, SEC-04.
"""

import dataclasses
import json
import uuid

from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie

from relayforge.api.auth.router import CSRF_HEADER
from relayforge.infrastructure.outbox.relay import START_KINDS, OutboxRelay, OutboxRow, RelayConfig
from relayforge.worker.workflows.validation import ValidationInput

PERMS = ("connector:read", "connector:write", "connector:validate", "connector:revoke", "capability:read")
SECRET_NAME = "ORDERS_RO_PASSWORD"  # noqa: S105 (a reference name, not a secret)


def world(env, keys, perms=PERMS):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="k")


def connector_body(name=None, **over):  # type: ignore[no-untyped-def]
    body = {
        "name": f"orders-{uuid.uuid4().hex[:8]}" if name is None else name,
        "protocol": "SQL",
        "config": {"endpoint": {"host": "db.internal", "port": 5432, "dbname": "orders", "user": "ro"}, "queries": []},
        "read_secret_ref": {"provider": "env", "ref": SECRET_NAME},
        "network_scopes": ["db.internal:5432"],
    }
    body.update(over)
    return body


def revision_body(base=1, **over):  # type: ignore[no-untyped-def]
    body = {k: v for k, v in connector_body().items() if k not in ("name", "protocol")}
    body["base_revision_no"] = base
    body.update(over)
    return body


def create(http, w, **over):  # type: ignore[no-untyped-def]
    r = http.post("/v1/connectors", json=connector_body(**over), headers={**w.headers, **idem()})
    assert r.status_code == 201, r.text
    return r


def set_state(env, revision_id, state):  # type: ignore[no-untyped-def]
    admin(env, "UPDATE connector_revisions SET lifecycle_state = %s, validated_at = CASE WHEN %s IN ('VALIDATED',"
          " 'SHADOW_READY') THEN now() ELSE validated_at END WHERE id = %s", (state, state, revision_id))


def test_create_registers_a_connector_with_secret_references_only(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    headers = {**w.headers, **idem()}
    body = connector_body(write_secret_ref={"provider": "env", "ref": "ORDERS_RW_PASSWORD", "version": "3"})
    r = http.post("/v1/connectors", json=body, headers=headers)
    assert r.status_code == 201, r.text
    connector = r.json()
    schema_check("Connector", connector)
    example("api_011_connector", connector)
    rev = connector["latest_revision"]
    assert connector["effective_state"] == "REGISTERED" and rev["lifecycle_state"] == "REGISTERED"
    assert connector["current_revision_id"] is None and rev["revision_no"] == 1 and connector["health"] is None
    assert rev["read_secret_ref"] == {"provider": "env", "ref": SECRET_NAME}
    assert rev["write_secret_ref"] == {"provider": "env", "ref": "ORDERS_RW_PASSWORD", "version": "3"}
    assert rev["config"] == body["config"] and rev["trust_state"] == "UNVERIFIED" and rev["created_by"] == str(w.principal)
    assert r.headers["etag"] == '"1"'
    again = http.post("/v1/connectors", json=body, headers=headers)
    assert again.status_code == 201 and again.headers["idempotent-replayed"] == "true" and again.json() == connector
    err(http.post("/v1/connectors", json=connector_body(name="other"), headers=headers), 409, "IDEMPOTENCY_KEY_REUSED")
    err(http.post("/v1/connectors", json=body, headers={**w.headers, **idem()}), 409, "DUPLICATE_NAME")
    err(http.post("/v1/connectors", json=body, headers=w.headers), 400, "IDEMPOTENCY_KEY_REQUIRED")
    assert admin(env, "SELECT count(*) FROM connector_instances WHERE tenant_id = %s AND name = %s",
                 (w.tenant, body["name"])) == [(1,)]
    assert admin(env, "SELECT count(*), min(decision) FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'connector.registered'", (w.tenant,)) == [(1, "ALLOW")]
    # no secret value is stored or returned anywhere
    stored = admin(env, "SELECT manifest::text, read_secret_ref::text FROM connector_revisions WHERE id = %s",
                   (rev["id"],))
    assert SECRET_NAME in stored[0][1] and "password" not in stored[0][0].lower()


def test_secret_values_and_unknown_fields_are_refused(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)

    def post(**over):  # type: ignore[no-untyped-def]
        return http.post("/v1/connectors", json=connector_body(**over), headers={**w.headers, **idem()})

    for bad in (
        {"read_secret_ref": {"provider": "env", "ref": "X", "value": "hunter2"}},
        {"read_secret_ref": {"provider": "env", "password": "hunter2"}},
        {"read_secret_ref": {"provider": "env"}},
        {"config": {"password": "hunter2"}},
        {"config": {"endpoint": {"host": "h", "api_key": "k"}}},
        {"config": {"token": "t"}},
        {"network_scopes": ["bad host!"]},
        {"network_scopes": ["a.example", "a.example"]},
        {"protocol": "FTP"},
        {"name": ""},
        {"tenant_id": str(w.tenant)},
    ):
        body = post(**bad)
        assert body.status_code == 422, (bad, body.text)
        assert "hunter2" not in body.text  # a rejected value is never echoed
    err(post(protocol="BUILTIN"), 422, "VALIDATION_FAILED")  # BUILTIN has no network scope and no credential
    ok = post(protocol="BUILTIN", read_secret_ref={"provider": "none"}, network_scopes=[], config={"family": "compute"})
    assert ok.status_code == 201, ok.text
    assert ok.json()["latest_revision"]["read_secret_ref"] == {"provider": "none"}
    big = {"blob": "x" * 70_000}
    assert post(config=big).status_code == 422
    assert admin(env, "SELECT count(*) FROM connector_instances WHERE tenant_id = %s AND id <> %s",
                 (w.tenant, w.seed.connector)) == [(1,)]


def test_permissions_default_deny_audit_and_csrf(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    reader = world(env, keys, perms=("connector:read",))
    err(http.post("/v1/connectors", json=connector_body(), headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    assert admin(env, "SELECT decision, rule_ids FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'connector.registered.denied'", (reader.tenant,)) == [("DENY", ["permission:connector:write"])]
    assert http.get("/v1/connectors", headers=reader.headers).status_code == 200
    err(http.get("/v1/capabilities", headers=reader.headers), 403, "FORBIDDEN")
    err(http.post(f"/v1/connectors/{reader.seed.connector}/validate", json={"revision_id": str(reader.seed.connector_rev)},
                  headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_VALIDATION'", (reader.tenant,)) == [(0,)]
    err(http.post(f"/v1/connectors/{reader.seed.connector}/revisions/{reader.seed.connector_rev}/revoke",
                  json={"reason": "r"}, headers={**reader.headers, **idem(), "If-Match": '"1"'}), 403, "FORBIDDEN")
    nobody = world(env, keys, perms=())
    err(http.get("/v1/connectors", headers=nobody.headers), 403, "FORBIDDEN")
    # CSRF on a cookie mutation
    w = world(env, keys)
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    err(http.post("/v1/connectors", json=connector_body(), headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    ok = http.post("/v1/connectors", json=connector_body(), headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN})
    assert ok.status_code == 201
    err(http.post(f"/v1/connectors/{w.seed.connector}/validate", json={"revision_id": str(w.seed.connector_rev)},
                  headers={**cookie, **idem()}), 403, "CSRF_FAILED")


def test_cross_tenant_connectors_are_not_found(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    a, b = world(env, keys), world(env, keys)
    theirs = create(http, b).json()
    base = f"/v1/connectors/{theirs['id']}"
    rev = theirs["latest_revision"]["id"]
    err(http.get(base, headers=a.headers), 404, "NOT_FOUND")
    h = {**a.headers, **idem(), "If-Match": '"1"'}
    err(http.post(f"{base}/revisions", json=revision_body(), headers=h), 404, "NOT_FOUND")
    err(http.post(f"{base}/validate", json={"revision_id": rev}, headers=h), 404, "NOT_FOUND")
    err(http.post(f"{base}/revisions/{rev}/revoke", json={"reason": "x"}, headers=h), 404, "NOT_FOUND")
    err(http.get(f"{base}/validations/{uuid.uuid4()}", headers=a.headers), 404, "NOT_FOUND")
    assert theirs["id"] not in json.dumps(http.get("/v1/connectors", headers=a.headers).json())
    assert theirs["id"] not in json.dumps(http.get("/v1/capabilities", headers=a.headers).json())
    # a revision of another connector of the same tenant is not reachable through this connector
    mine = create(http, a).json()
    err(http.post(f"/v1/connectors/{mine['id']}/validate", json={"revision_id": str(a.seed.connector_rev)},
                  headers={**a.headers, **idem()}), 404, "NOT_FOUND")
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id IN (%s, %s) AND kind = 'START_VALIDATION'", (a.tenant, b.tenant)) == [(0,)]


def test_new_revisions_need_if_match_and_the_latest_base(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    c = create(http, w).json()
    url = f"/v1/connectors/{c['id']}/revisions"
    err(http.post(url, json=revision_body(), headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json=revision_body(), headers={**w.headers, **idem(), "If-Match": '"7"'}), 412, "PRECONDITION_FAILED")
    err(http.post(url, json=revision_body(base=3), headers={**w.headers, **idem(), "If-Match": '"1"'}), 409, "REVISION_CONFLICT")
    key = idem()
    changed = revision_body(network_scopes=["db2.internal:5432"], config={"endpoint": {"host": "db2.internal"}})
    r = http.post(url, json=changed, headers={**w.headers, **key, "If-Match": '"1"'})
    assert r.status_code == 201, r.text
    rev = r.json()
    schema_check("ConnectorRevision", rev)
    assert rev["revision_no"] == 2 and rev["lifecycle_state"] == "REGISTERED" and rev["network_scopes"] == ["db2.internal:5432"]
    assert rev["config_hash"] != c["latest_revision"]["config_hash"]
    replay = http.post(url, json=changed, headers={**w.headers, **key, "If-Match": '"1"'})
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true" and replay.json() == rev
    detail = http.get(f"/v1/connectors/{c['id']}", headers=w.headers)
    schema_check("ConnectorDetail", detail.json())
    example("api_012_connector_detail", detail.json())
    assert detail.headers["etag"] == '"2"' and [x["revision_no"] for x in detail.json()["revisions"]] == [2, 1]
    assert detail.json()["latest_revision"]["id"] == rev["id"] and detail.json()["latest_validation"] is None
    # the first revision is untouched
    assert detail.json()["revisions"][1] == c["latest_revision"]
    err(http.post(url, json=revision_body(base=1), headers={**w.headers, **idem(), "If-Match": '"2"'}), 409, "REVISION_CONFLICT")
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'connector.revision_created'", (w.tenant,)) == [(1,)]


def test_validation_enqueues_one_outbox_row_and_reports_status(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    c = create(http, w).json()
    rev = c["latest_revision"]["id"]
    url = f"/v1/connectors/{c['id']}/validate"
    key = idem()
    r = http.post(url, json={"revision_id": rev}, headers={**w.headers, **key})
    assert r.status_code == 202, r.text
    accepted = r.json()
    schema_check("ValidationAccepted", accepted)
    example("api_014_validation_accepted", accepted)
    vid = accepted["validation_id"]
    assert accepted["status_link"] == f"/v1/connectors/{c['id']}/validations/{vid}"
    # the row the ValidationWorkflow's relay consumes: same shape as the START_VALIDATION row of the worker tests
    rows = admin(env, "SELECT kind, workflow_id, subject_type, subject_id, ref_id, state, payload FROM outbox"
                 " WHERE tenant_id = %s AND kind = 'START_VALIDATION'", (w.tenant,))
    assert rows == [("START_VALIDATION", f"val:{w.tenant}:{vid}", "CONNECTOR_REVISION", uuid.UUID(rev), uuid.UUID(vid),
                     "PENDING", {})]
    # the relay maps the row to the workflow input that ValidationWorkflow reads (TASK-23)
    relay = OutboxRelay(object(), RelayConfig(owner="api-test", task_queue="unused"))  # type: ignore[arg-type]
    row = OutboxRow(w.tenant, uuid.UUID(rows[0][1].split(":")[2]), rows[0][0], rows[0][1], None, rows[0][2], rows[0][3],
                    None, rows[0][4], {}, 1, 1)
    assert START_KINDS[row.kind] == "ValidationWorkflow"
    assert relay._send_args(row) == {"tenant_id": str(w.tenant), "subject_type": "CONNECTOR_REVISION",
                                     "subject_id": rev, "ref_id": vid}
    assert {f.name for f in dataclasses.fields(ValidationInput)} >= {"tenant_id", "subject_type", "subject_id", "ref_id"}
    assert admin(env, "SELECT lifecycle_state FROM connector_revisions WHERE id = %s", (rev,)) == [("VALIDATING",)]
    assert admin(env, "SELECT outcome, requested_by, workflow_id, config_hash = (SELECT config_hash FROM"
                 " connector_revisions WHERE id = %s) FROM validation_reports WHERE id = %s", (rev, vid)) == [
        ("PENDING", w.principal, f"val:{w.tenant}:{vid}", True)]
    replay = http.post(url, json={"revision_id": rev}, headers={**w.headers, **key})
    assert replay.status_code == 202 and replay.headers["idempotent-replayed"] == "true" and replay.json() == accepted
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_VALIDATION'", (w.tenant,)) == [(1,)]
    err(http.post(url, json={"revision_id": rev}, headers={**w.headers, **idem()}), 409, "STATE_CONFLICT")
    err(http.post(url, json={"revision_id": str(uuid.uuid4())}, headers={**w.headers, **idem()}), 404, "NOT_FOUND")
    err(http.post(url, json={}, headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")
    status = http.get(accepted["status_link"], headers=w.headers)
    assert status.status_code == 200, status.text
    report = status.json()
    schema_check("ValidationReport", report)
    assert report["outcome"] == "PENDING" and report["checks"] == [] and report["finished_at"] is None
    assert report["subject_id"] == rev and report["requested_by"] == str(w.principal)
    # the workflow completes the report (simulated as rf_admin): the status route reports it, immutable afterwards
    admin(env, "UPDATE validation_reports SET outcome = 'FAILED', finished_at = now(), checks = %s::jsonb,"
          " not_tested = %s::jsonb WHERE id = %s",
          (json.dumps([{"name": "authentication", "passed": False, "detail": "AUTH_REJECTED"},
                       {"name": "connectivity", "passed": True, "detail": ""}]), json.dumps(["receipt_verification"]), vid))
    done = http.get(accepted["status_link"], headers=w.headers).json()
    schema_check("ValidationReport", done)
    example("api_017_validation_report", done)
    assert done["outcome"] == "FAILED" and done["finished_at"] and done["not_tested"] == ["receipt_verification"]
    assert {(x["check_id"], x["outcome"], x["critical"]) for x in done["checks"]} == {
        ("authentication", "FAIL", True), ("connectivity", "PASS", False)}
    set_state(env, rev, "FAILED")  # the workflow also moves the revision, then it can be validated again
    assert http.post(url, json={"revision_id": rev}, headers={**w.headers, **idem()}).status_code == 202
    detail = http.get(f"/v1/connectors/{c['id']}", headers=w.headers).json()
    schema_check("ConnectorDetail", detail)
    assert detail["effective_state"] == "VALIDATING" and detail["latest_validation"]["outcome"] == "PENDING"
    assert admin(env, "SELECT count(*), min(decision) FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'connector.validation_requested'", (w.tenant,)) == [(2, "ALLOW")]


def test_validation_admission_is_limited(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    c = create(http, w).json()
    for _ in range(10):
        admin(env, "INSERT INTO validation_reports (tenant_id, id, subject_type, subject_id, config_hash, requested_by)"
              " VALUES (%s, %s, 'CONNECTOR_REVISION', %s, %s, %s)",
              (w.tenant, uuid.uuid4(), w.seed.connector_rev, b"h" * 32, w.principal))
    r = http.post(f"/v1/connectors/{c['id']}/validate", json={"revision_id": c["latest_revision"]["id"]},
                  headers={**w.headers, **idem()})
    body = err(r, 429, "QUOTA_EXCEEDED")
    assert body["retryable"] is True and r.headers["retry-after"]
    assert admin(env, "SELECT lifecycle_state FROM connector_revisions WHERE id = %s", (c["latest_revision"]["id"],)) == [("REGISTERED",)]


def test_revoking_a_revision_ends_its_activations_and_bumps_the_epoch(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    s = w.seed
    url = f"/v1/connectors/{s.connector}/revisions/{s.connector_rev}/revoke"
    h = {**w.headers, "If-Match": '"1"'}
    err(http.post(url, json={"reason": "leaked"}, headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json={"reason": "leaked"}, headers={**h, **idem()}), 409, "STATE_CONFLICT")  # still REGISTERED
    set_state(env, s.connector_rev, "SHADOW_READY")
    err(http.post(url, json={"reason": "leaked"}, headers={**w.headers, **idem(), "If-Match": '"5"'}), 412, "PRECONDITION_FAILED")
    err(http.post(url, json={}, headers={**h, **idem()}), 422, "VALIDATION_FAILED")
    epoch = admin(env, "SELECT revocation_epoch FROM tenants WHERE id = %s", (w.tenant,))[0][0]
    key = idem()
    r = http.post(url, json={"reason": "credential leaked"}, headers={**h, **key})
    assert r.status_code == 200, r.text
    rev = r.json()
    schema_check("ConnectorRevision", rev)
    example("api_016_revoked_revision", rev)
    assert rev["lifecycle_state"] == "REVOKED" and rev["revoked_at"] and rev["revoke_reason"] == "credential leaked"
    assert admin(env, "SELECT status, revoked_by, revoke_reason FROM activations WHERE id = %s", (s.activation,)) == [
        ("REVOKED", w.principal, "CONNECTOR_REVOKED")]
    assert admin(env, "SELECT revocation_epoch FROM tenants WHERE id = %s", (w.tenant,))[0][0] == epoch + 1
    replay = http.post(url, json={"reason": "credential leaked"}, headers={**h, **key})
    assert replay.status_code == 200 and replay.headers["idempotent-replayed"] == "true" and replay.json() == rev
    err(http.post(url, json={"reason": "again"}, headers={**w.headers, **idem(), "If-Match": '"2"'}), 409, "STATE_CONFLICT")
    detail = http.get(f"/v1/connectors/{s.connector}", headers=w.headers)
    assert detail.headers["etag"] == '"2"' and detail.json()["effective_state"] == "REVOKED"
    assert admin(env, "SELECT count(*), min(decision) FROM audit_events WHERE tenant_id = %s AND event_type = 'connector.revoked'",
                 (w.tenant,)) == [(1, "ALLOW")]
    # a revoked revision's capabilities leave the capability list
    assert http.get("/v1/capabilities", headers=w.headers).json()["items"] == []


def test_effective_state_is_active_only_with_an_effective_activation(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    s = w.seed
    set_state(env, s.connector_rev, "SHADOW_READY")
    detail = http.get(f"/v1/connectors/{s.connector}", headers=w.headers).json()
    assert detail["effective_state"] == "ACTIVE" and detail["latest_revision"]["lifecycle_state"] == "SHADOW_READY"
    assert detail["health"] == {"health_state": "healthy", "circuit_state": "CLOSED", "last_probe_at": None, "detail_code": None}
    admin(env, "UPDATE activations SET status = 'STALE' WHERE id = %s", (s.activation,))
    assert http.get(f"/v1/connectors/{s.connector}", headers=w.headers).json()["effective_state"] == "SHADOW_READY"


def test_connector_and_capability_lists_filter_and_paginate(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    ids = [create(http, w, protocol="REST" if i else "SQL").json()["id"] for i in range(3)]
    page = http.get("/v1/connectors", params={"limit": 2}, headers=w.headers).json()
    schema_check("Page_Connector", page)
    assert [c["id"] for c in page["items"]] == ids[::-1][:2] and page["next_cursor"]
    rest = http.get("/v1/connectors", params={"limit": 2, "cursor": page["next_cursor"]}, headers=w.headers).json()
    assert [c["id"] for c in rest["items"]] == [ids[0], str(w.seed.connector)] and rest["next_cursor"] is None
    rest_only = http.get("/v1/connectors", params={"protocol": "REST"}, headers=w.headers).json()["items"]
    assert {c["id"] for c in rest_only} == {ids[1], ids[2]}
    registered = http.get("/v1/connectors", params={"lifecycle_state": "REGISTERED"}, headers=w.headers).json()["items"]
    assert len(registered) == 4
    assert http.get("/v1/connectors", params={"lifecycle_state": "VALIDATED"}, headers=w.headers).json()["items"] == []
    err(http.get("/v1/connectors", params={"protocol": "FTP"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get("/v1/connectors", params={"cursor": "e30"}, headers=w.headers), 400, "CURSOR_INVALID")
    caps = http.get("/v1/capabilities", headers=w.headers)
    assert caps.status_code == 200, caps.text
    schema_check("Page_Capability", caps.json())
    example("api_015_capabilities", caps.json())
    by_key = {c["capability_key"]: c for c in caps.json()["items"]}
    assert set(by_key) == {"orders.read", "orders.update"}
    assert by_key["orders.read"]["effect_class"] == "READ" and by_key["orders.read"]["validation_state"] == "REGISTERED"
    assert by_key["orders.read"]["health_state"] == "healthy" and by_key["orders.read"]["connector_id"] == str(w.seed.connector)
    assert by_key["orders.read"]["data_classification"] == "RESTRICTED"  # an undeclared class is the most restrictive
    writes = http.get("/v1/capabilities", params={"effect_class": "WRITE"}, headers=w.headers).json()["items"]
    assert [c["capability_key"] for c in writes] == ["orders.update"] and writes[0]["verification_capability_id"]
    assert http.get("/v1/capabilities", params={"connector_id": str(uuid.uuid4())}, headers=w.headers).json()["items"] == []
    one = http.get("/v1/capabilities", params={"limit": 1}, headers=w.headers).json()
    assert len(one["items"]) == 1 and one["next_cursor"]
    err(http.get("/v1/capabilities", params={"effect_class": "DELETE"}, headers=w.headers), 422, "VALIDATION_FAILED")

"""API-020..API-028: contracts, drafts, revisions, diff and publication (DATA-T13..T15, ADR-24, ADR-26, ADR-27).

Requirements: API-C-08 idempotency, API-C-09 CAS (428 and 412), API-C-14 authorization order, API-C-15 audit,
INV-18 tenant isolation, SEC-04 CSRF.
"""

import copy
import uuid

from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie

from relayforge.api.auth.router import CSRF_HEADER

WRITE = ("contract:read", "contract:write", "contract:publish")


def world(env, keys, perms=WRITE):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="c")


def draft_body(w, **over):  # type: ignore[no-untyped-def]
    s = w.seed
    body = {
        "input_schema": {"type": "object", "properties": {"period": {"type": "string"}}},
        "output_schema": {"type": "object"},
        "business_assertions": {"totals": {"description": "totals match", "parameters": {"tolerance": 0.01}}},
        "budgets": {"TOKENS": 1000, "STEPS": 10},
        "default_mode": "shadow",
        "approval_policy": {},
        "evaluation_requirements": {},
        "step_graph": {},
        "capability_ids": [str(s.read_cap)],
        "prompt_version_id": str(s.prompt),
        "model_profile_id": str(s.profile),
        "policy_version_id": str(s.policy),
        "privacy_version_id": str(s.privacy),
    }
    body.update(over)
    return body


def validate_connector(env, w):  # type: ignore[no-untyped-def]
    admin(env, "UPDATE connector_revisions SET lifecycle_state = 'VALIDATED', validated_at = now() WHERE id = %s",
          (w.seed.connector_rev,))


def create(http, w, name=None, **over):  # type: ignore[no-untyped-def]
    body = {"name": name or f"contract-{uuid.uuid4().hex[:10]}", "draft": draft_body(w, **over)}
    r = http.post("/v1/contracts", json=body, headers={**w.headers, **idem()})
    assert r.status_code == 201, r.text
    return r.json()


def etag(r):  # type: ignore[no-untyped-def]
    return r.headers["etag"]


def test_create_returns_contract_with_a_draft_and_audits(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    headers = {**w.headers, **idem()}
    body = {"name": "ledger-reconciliation", "draft": draft_body(w)}
    r = http.post("/v1/contracts", json=body, headers=headers)
    assert r.status_code == 201, r.text
    contract = r.json()
    schema_check("Contract", contract)
    example("api_021_contract", contract)
    assert contract["draft_revision_id"] and contract["latest_published_revision_id"] is None
    assert contract["created_by"] == str(w.principal) and contract["revision"] == 1 and etag(r) == '"1"'
    # idempotent replay: same body, no second contract
    again = http.post("/v1/contracts", json=body, headers=headers)
    assert again.status_code == 201 and again.headers["idempotent-replayed"] == "true" and again.json() == contract
    err(http.post("/v1/contracts", json={**body, "name": "other"}, headers=headers), 409, "IDEMPOTENCY_KEY_REUSED")
    err(http.post("/v1/contracts", json=body, headers={**w.headers, **idem()}), 409, "DUPLICATE_NAME")
    err(http.post("/v1/contracts", json=body, headers=w.headers), 400, "IDEMPOTENCY_KEY_REQUIRED")
    assert admin(env, "SELECT count(*) FROM contracts WHERE tenant_id = %s AND name = 'ledger-reconciliation'",
                 (w.tenant,)) == [(1,)]
    assert admin(env, "SELECT count(*), min(decision) FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'contract.created' AND actor_principal_id = %s", (w.tenant, w.principal)) == [(1, "ALLOW")]
    rev = http.get(f"/v1/contracts/{contract['id']}/revisions/{contract['draft_revision_id']}", headers=w.headers)
    schema_check("ContractRevision", rev.json())
    assert rev.json()["state"] == "DRAFT" and rev.json()["revision_no"] == 1 and rev.json()["published_at"] is None
    assert rev.json()["validation"]["valid"] is False  # the capability's connector revision is not validated yet
    assert {i["code"] for i in rev.json()["validation"]["issues"]} == {"CAPABILITY_NOT_VALIDATED"}
    assert etag(rev) == '"1"'


def test_request_is_validated_against_the_contract(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)

    def post(**over):  # type: ignore[no-untyped-def]
        return http.post("/v1/contracts", json={"name": f"c-{uuid.uuid4().hex[:8]}", "draft": draft_body(w, **over)},
                         headers={**w.headers, **idem()})

    err(post(default_mode="turbo"), 422, "VALIDATION_FAILED")
    err(post(budgets={"TOKENS": -1}), 422, "VALIDATION_FAILED")
    err(post(budgets={"NOPE": 1}), 422, "VALIDATION_FAILED")
    err(post(input_schema={"token": "x"}), 422, "VALIDATION_FAILED")
    err(post(capability_ids=[str(w.seed.read_cap)] * 2), 422, "VALIDATION_FAILED")
    err(post(unknown_field=1), 422, "VALIDATION_FAILED")
    err(post(prompt_version_id=str(uuid.uuid4())), 422, "VALIDATION_FAILED")
    err(post(capability_ids=[str(uuid.uuid4())]), 422, "VALIDATION_FAILED")
    foreign = make_world(env, keys, label="f")
    err(post(prompt_version_id=str(foreign.seed.prompt)), 422, "VALIDATION_FAILED")  # another tenant's version
    err(http.post("/v1/contracts", json={"name": "x" * 121, "draft": draft_body(w)}, headers={**w.headers, **idem()}),
        422, "VALIDATION_FAILED")
    err(http.post("/v1/contracts", json={"name": "t", "tenant_id": str(w.tenant), "draft": draft_body(w)},
                  headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")
    assert admin(env, "SELECT count(*) FROM contracts WHERE tenant_id = %s AND id <> %s",
                 (w.tenant, w.seed.contract)) == [(0,)]


def test_permissions_default_deny_and_denials_are_audited(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    reader = world(env, keys, perms=("contract:read",))
    body = {"name": "denied", "draft": draft_body(reader)}
    err(http.post("/v1/contracts", json=body, headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    assert admin(env, "SELECT count(*) FROM contracts WHERE tenant_id = %s AND name = 'denied'",
                 (reader.tenant,)) == [(0,)]
    assert admin(env, "SELECT decision, rule_ids, reason_code FROM audit_events WHERE tenant_id = %s AND"
                 " event_type = 'contract.created.denied'", (reader.tenant,)) == [("DENY", ["permission:contract:write"], "FORBIDDEN")]
    nobody = world(env, keys, perms=())
    err(http.get("/v1/contracts", headers=nobody.headers), 403, "FORBIDDEN")
    err(http.get(f"/v1/contracts/{reader.seed.contract}", headers=nobody.headers), 403, "FORBIDDEN")
    err(http.get("/v1/contracts"), 401, "AUTH_REQUIRED")


def test_cross_tenant_contracts_are_not_found(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    a, b = world(env, keys), world(env, keys)
    theirs = create(http, b)
    base = f"/v1/contracts/{theirs['id']}"
    err(http.get(base, headers=a.headers), 404, "NOT_FOUND")
    err(http.get(f"{base}/revisions", headers=a.headers), 404, "NOT_FOUND")
    err(http.get(f"{base}/revisions/{theirs['draft_revision_id']}", headers=a.headers), 404, "NOT_FOUND")
    err(http.get(f"{base}/diff", params={"from": 1, "to": 1}, headers=a.headers), 404, "NOT_FOUND")
    h = {**a.headers, **idem(), "If-Match": '"1"'}
    err(http.put(f"{base}/draft", json=draft_body(a), headers=h), 404, "NOT_FOUND")
    err(http.post(f"{base}/draft", json={}, headers=h), 404, "NOT_FOUND")
    err(http.post(f"{base}/publish", json={"draft_revision_id": theirs["draft_revision_id"],
                                           "expected_content_hash": "0" * 64}, headers=h), 404, "NOT_FOUND")
    assert http.get("/v1/contracts", headers=a.headers).json()["items"][0]["id"] == str(a.seed.contract)
    # a revision of another contract of the same tenant is not reachable through this contract's path
    mine = create(http, a)
    err(http.get(f"/v1/contracts/{mine['id']}/revisions/{a.seed.contract_rev}", headers=a.headers), 404, "NOT_FOUND")


def test_draft_update_needs_if_match_and_detects_stale_writes(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    c = create(http, w)
    url = f"/v1/contracts/{c['id']}/draft"
    changed = draft_body(w, budgets={"TOKENS": 2000}, default_mode="dry_run")
    err(http.put(url, json=changed, headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.put(url, json=changed, headers={**w.headers, **idem(), "If-Match": "1"}), 400, "BAD_REQUEST")
    key = idem()
    r = http.put(url, json=changed, headers={**w.headers, **key, "If-Match": '"1"'})
    assert r.status_code == 200, r.text
    rev = r.json()
    schema_check("ContractRevision", rev)
    assert rev["budgets"] == {"TOKENS": 2000} and rev["default_mode"] == "dry_run" and rev["revision"] == 2
    assert etag(r) == '"2"'
    replay = http.put(url, json=changed, headers={**w.headers, **key, "If-Match": '"1"'})
    assert replay.status_code == 200 and replay.headers["idempotent-replayed"] == "true" and replay.json() == rev
    stale = err(http.put(url, json=changed, headers={**w.headers, **idem(), "If-Match": '"1"'}), 412, "PRECONDITION_FAILED")
    assert stale["details"] == {"current_revision": 2}
    assert http.get(f"/v1/contracts/{c['id']}/revisions/{rev['id']}", headers=w.headers).json()["revision"] == 2
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'contract.draft_updated'",
                 (w.tenant,)) == [(1,)]
    # a capability can be added but not removed (no DELETE grant yet, ADR-27)
    extra = w.seed.write_cap
    added = http.put(url, json=draft_body(w, budgets={"TOKENS": 2000}, capability_ids=[str(w.seed.read_cap), str(extra)]),
                     headers={**w.headers, **idem(), "If-Match": '"2"'})
    assert added.status_code == 200 and sorted(added.json()["capability_ids"]) == sorted([str(w.seed.read_cap), str(extra)])
    err(http.put(url, json=draft_body(w), headers={**w.headers, **idem(), "If-Match": '"3"'}), 501, "NOT_IMPLEMENTED")
    err(http.put(url, json=draft_body(w, prompt_version_id=str(uuid.uuid4())),
                 headers={**w.headers, **idem(), "If-Match": '"3"'}), 422, "VALIDATION_FAILED")


def test_publish_is_gated_by_hash_validation_permission_and_cas(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys, perms=(*WRITE, "run:create"))
    c = create(http, w)
    url = f"/v1/contracts/{c['id']}/publish"
    draft = http.get(f"/v1/contracts/{c['id']}/revisions/{c['draft_revision_id']}", headers=w.headers).json()
    req = {"draft_revision_id": c["draft_revision_id"], "expected_content_hash": draft["content_hash"]}
    h = {**w.headers, "If-Match": '"1"'}
    err(http.post(url, json=req, headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    unvalidated = err(http.post(url, json=req, headers={**h, **idem()}), 422, "VALIDATION_FAILED")
    assert unvalidated["field_errors"][0]["code"] == "CAPABILITY_NOT_VALIDATED"
    validate_connector(env, w)
    err(http.post(url, json={**req, "expected_content_hash": "0" * 64}, headers={**h, **idem()}), 409, "REVISION_CONFLICT")
    err(http.post(url, json=req, headers={**w.headers, **idem(), "If-Match": '"9"'}), 412, "PRECONDITION_FAILED")
    writer = world(env, keys, perms=("contract:read", "contract:write"))
    wc = create(http, writer)
    err(http.post(f"/v1/contracts/{wc['id']}/publish", json={"draft_revision_id": wc["draft_revision_id"],
                                                             "expected_content_hash": req["expected_content_hash"]},
                  headers={**writer.headers, **idem(), "If-Match": '"1"'}), 403, "FORBIDDEN")
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'contract.published.denied'", (writer.tenant,)) == [(1,)]
    key = idem()
    r = http.post(url, json=req, headers={**h, **key})
    assert r.status_code == 201, r.text
    published = r.json()
    schema_check("ContractRevision", published)
    example("api_026_published_revision", published)
    assert published["state"] == "PUBLISHED" and published["validation"] is None
    assert published["content_hash"] == draft["content_hash"] and published["published_by"] == str(w.principal)
    assert published["published_at"] and published["revision"] == 2 and etag(r) == '"2"'
    replay = http.post(url, json=req, headers={**h, **key})
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true" and replay.json() == published
    contract = http.get(f"/v1/contracts/{c['id']}", headers=w.headers).json()
    assert contract["latest_published_revision_id"] == c["draft_revision_id"] and contract["draft_revision_id"] is None
    assert contract["revision"] == 2
    # published is immutable and no draft remains
    err(http.put(f"/v1/contracts/{c['id']}/draft", json=draft_body(w), headers={**w.headers, **idem(), "If-Match": '"2"'}),
        409, "STATE_CONFLICT")
    err(http.post(url, json=req, headers={**w.headers, **idem(), "If-Match": '"2"'}), 409, "STATE_CONFLICT")
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'contract.published'",
                 (w.tenant,)) == [(1,)]
    # the published revision is runnable: a run can be admitted against it
    run = http.post("/v1/runs", json={"contract_revision": c["draft_revision_id"], "mode": "shadow", "goal": "g",
                                      "inputs": {}}, headers={**w.headers, **idem()})
    assert run.status_code == 202, run.text


def test_next_revision_from_published_and_diff(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    validate_connector(env, w)
    c = create(http, w)
    first = http.get(f"/v1/contracts/{c['id']}/revisions/{c['draft_revision_id']}", headers=w.headers).json()
    pub = http.post(f"/v1/contracts/{c['id']}/publish", headers={**w.headers, **idem(), "If-Match": '"1"'},
                    json={"draft_revision_id": c["draft_revision_id"], "expected_content_hash": first["content_hash"]})
    assert pub.status_code == 201, pub.text
    url = f"/v1/contracts/{c['id']}/draft"
    err(http.post(url, json={}, headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json={}, headers={**w.headers, **idem(), "If-Match": '"1"'}), 412, "PRECONDITION_FAILED")
    key = idem()
    r = http.post(url, json={}, headers={**w.headers, **key, "If-Match": '"2"'})
    assert r.status_code == 201, r.text
    nxt = r.json()
    schema_check("ContractRevision", nxt)
    example("api_028_new_draft", nxt)
    assert nxt["state"] == "DRAFT" and nxt["revision_no"] == 2 and nxt["content_hash"] == first["content_hash"]
    assert nxt["capability_ids"] == first["capability_ids"] and nxt["validation"]["valid"] is True
    assert http.post(url, json={}, headers={**w.headers, **key, "If-Match": '"2"'}).json() == nxt
    err(http.post(url, json={}, headers={**w.headers, **idem(), "If-Match": '"3"'}), 409, "STATE_CONFLICT")
    err(http.post(url, json={"base_revision_id": str(uuid.uuid4())}, headers={**w.headers, **idem(), "If-Match": '"3"'}),
        409, "STATE_CONFLICT")
    changed = draft_body(w, budgets={"TOKENS": 5, "STEPS": 10}, default_mode="dry_run")
    assert http.put(url, json=changed, headers={**w.headers, **idem(), "If-Match": '"1"'}).status_code == 200
    diff = http.get(f"/v1/contracts/{c['id']}/diff", params={"from": 1, "to": 2}, headers=w.headers)
    assert diff.status_code == 200, diff.text
    schema_check("ContractDiff", diff.json())
    example("api_025_diff", diff.json())
    assert {c_["path"]: (c_["before"], c_["after"]) for c_ in diff.json()["changes"]} == {
        "/budgets/TOKENS": (1000, 5), "/default_mode": ("shadow", "dry_run")}
    same = http.get(f"/v1/contracts/{c['id']}/diff", params={"from": 1, "to": 1}, headers=w.headers).json()
    assert same["changes"] == []
    err(http.get(f"/v1/contracts/{c['id']}/diff", params={"from": 1, "to": 9}, headers=w.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/contracts/{c['id']}/diff", params={"from": 0, "to": 1}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get(f"/v1/contracts/{c['id']}/diff", params={"from": 1}, headers=w.headers), 422, "VALIDATION_FAILED")


def test_invalid_step_graph_and_assertions_are_reported_and_block_publish(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    validate_connector(env, w)
    cap = str(w.seed.read_cap)
    steps = [{"step_key": "a", "title": "A", "capability_ids": [cap], "depends_on": ["b"]},
             {"step_key": "b", "title": "B", "capability_ids": [str(uuid.uuid4())], "depends_on": ["a", "zz"]}]
    c = create(http, w, step_graph={"steps": steps}, input_schema={"type": "nonsense"},
               business_assertions={"x": {"description": "d", "capability_key": "missing.key", "parameters": {}}})
    rev = http.get(f"/v1/contracts/{c['id']}/revisions/{c['draft_revision_id']}", headers=w.headers).json()
    codes = {i["code"] for i in rev["validation"]["issues"]}
    assert {"INVALID_SCHEMA", "STEP_CYCLE", "UNKNOWN_STEP", "STEP_CAPABILITY_NOT_IN_CONTRACT",
            "UNKNOWN_CAPABILITY_KEY"} <= codes
    assert rev["validation"]["valid"] is False
    err(http.post(f"/v1/contracts/{c['id']}/publish", headers={**w.headers, **idem(), "If-Match": '"1"'},
                  json={"draft_revision_id": c["draft_revision_id"], "expected_content_hash": rev["content_hash"]}),
        422, "VALIDATION_FAILED")


def test_lists_paginate_filter_and_order(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    validate_connector(env, w)
    names = [f"list-{i}-{uuid.uuid4().hex[:6]}" for i in range(3)]
    ids = [create(http, w, name)["id"] for name in names]
    page = http.get("/v1/contracts", params={"limit": 2}, headers=w.headers).json()
    schema_check("Page_Contract", page)
    assert len(page["items"]) == 2 and page["next_cursor"]
    rest = http.get("/v1/contracts", params={"limit": 2, "cursor": page["next_cursor"]}, headers=w.headers).json()
    assert [c["id"] for c in page["items"] + rest["items"]][:3] == ids[::-1] and rest["next_cursor"] is None
    only = http.get("/v1/contracts", params={"q": names[1]}, headers=w.headers).json()
    assert [c["id"] for c in only["items"]] == [ids[1]]
    assert http.get("/v1/contracts", params={"q": "%"}, headers=w.headers).json()["items"] == []
    err(http.get("/v1/contracts", params={"cursor": "e30"}, headers=w.headers), 400, "CURSOR_INVALID")
    err(http.get("/v1/contracts", params={"limit": 201}, headers=w.headers), 422, "VALIDATION_FAILED")
    c = http.get(f"/v1/contracts/{ids[0]}", headers=w.headers)
    assert c.status_code == 200 and c.headers["etag"] == '"1"'
    revs = http.get(f"/v1/contracts/{ids[0]}/revisions", headers=w.headers).json()
    schema_check("Page_ContractRevisionSummary", revs)
    assert [r["revision_no"] for r in revs["items"]] == [1]


def test_cookie_mutations_need_csrf(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    body = {"name": "csrf-contract", "draft": draft_body(w)}
    err(http.post("/v1/contracts", json=body, headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    err(http.post("/v1/contracts", json=body, headers={**cookie, **idem(), CSRF_HEADER: csrf}), 403, "CSRF_FAILED")
    ok = http.post("/v1/contracts", json=copy.deepcopy(body), headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN})
    assert ok.status_code == 201, ok.text
    assert http.get("/v1/contracts", headers=cookie).status_code == 200

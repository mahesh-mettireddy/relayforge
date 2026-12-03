"""API-030..033: model profiles and prompt versions (DATA-T16, DATA-T17, GAP-07).

Immutable versions, `base_version_no` as the explicit compare-and-swap, secret references by name only,
default deny, idempotency, audit rows and tenant isolation, over the real ASGI app and PostgreSQL.
"""

import uuid

from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie

from relayforge.api.auth.router import CSRF_HEADER

PERMS = ("profile:read", "profile:write")


def world(env, keys, perms=PERMS):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="p")


def profile_body(**over):  # type: ignore[no-untyped-def]
    body = {
        "name": f"planner-{uuid.uuid4().hex[:8]}", "provider": "anthropic", "model_id": "claude-sonnet-test",
        "capabilities": {"structured_output": True, "cached_tokens": True}, "region": "eu",
        "context_limit_tokens": 200000, "max_output_tokens": 8192, "temperature": "0.2",
        "tokenizer_strategy": "estimate-v1",
        "cost": {"input_per_mtok": "3", "output_per_mtok": "15", "currency": "USD", "state": "KNOWN"},
        "allowed_destination_class": "CONFIDENTIAL",
        "secret_ref": {"provider": "env", "ref": "MODEL_PLANNER_KEY"},
    }
    body.update(over)
    return body


def test_a_profile_is_created_listed_and_versioned(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    body = profile_body()
    key = idem()
    r = http.post("/v1/model-profiles", json=body, headers={**w.headers, **key})
    assert r.status_code == 201, r.text
    created = r.json()
    schema_check("ModelProfile", created)
    example("api_031_model_profile", created)
    assert created["version_no"] == 1 and created["lifecycle"] == "APPROVED" and created["author"] == str(w.principal)
    assert created["secret_ref"] == {"provider": "env", "ref": "MODEL_PLANNER_KEY"}
    assert created["cost"] == {"input_per_mtok": "3", "output_per_mtok": "15", "currency": "USD", "state": "KNOWN"}
    assert created["temperature"] == "0.2" and len(created["fingerprint"]) == 64
    replay = http.post("/v1/model-profiles", json=body, headers={**w.headers, **key})
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true" and replay.json() == created
    assert admin(env, "SELECT count(*) FROM model_profiles WHERE tenant_id = %s AND name = %s", (w.tenant, body["name"])) == [(1,)]
    assert admin(env, "SELECT count(*) FROM dependency_versions WHERE tenant_id = %s AND dep_type = 'MODEL_PROFILE'"
                 " AND dep_id = %s AND state = 'CURRENT'", (w.tenant, created["id"])) == [(1,)]
    audit = admin(env, "SELECT decision, data ->> 'secret_provider', data::text FROM audit_events WHERE tenant_id = %s"
                  " AND event_type = 'model_profile.created'", (w.tenant,))
    assert audit[0][:2] == ("ALLOW", "env") and "MODEL_PLANNER_KEY" not in audit[0][2]  # the audit holds no secret name
    # a second version names the one it edits
    err(http.post("/v1/model-profiles", json=body, headers={**w.headers, **idem()}), 409, "DUPLICATE_NAME")
    err(http.post("/v1/model-profiles", json={**body, "base_version_no": 3}, headers={**w.headers, **idem()}), 409,
        "REVISION_CONFLICT")
    second = http.post("/v1/model-profiles", json={**body, "base_version_no": 1, "max_output_tokens": 4096},
                       headers={**w.headers, **idem()})
    assert second.status_code == 201 and second.json()["version_no"] == 2
    assert second.json()["fingerprint"] != created["fingerprint"]
    page = http.get("/v1/model-profiles", headers=w.headers).json()
    schema_check("Page_ModelProfile", page)
    assert [p["id"] for p in page["items"]][:2] == [second.json()["id"], created["id"]]
    assert http.get("/v1/model-profiles", params={"limit": 1}, headers=w.headers).json()["next_cursor"]


def test_a_profile_is_validated(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)

    def post(**over):  # type: ignore[no-untyped-def]
        return http.post("/v1/model-profiles", json=profile_body(**over), headers={**w.headers, **idem()})

    err(post(capabilities={"structured_output": False}), 422, "MODEL_UNSUPPORTED")
    err(post(max_output_tokens=300000), 422, "VALIDATION_FAILED")
    err(post(temperature="3"), 422, "VALIDATION_FAILED")
    err(post(cost={"input_per_mtok": "1", "output_per_mtok": None, "currency": "USD", "state": "KNOWN"}), 422, "VALIDATION_FAILED")
    err(post(cost={"input_per_mtok": "1", "output_per_mtok": None, "currency": None, "state": "UNKNOWN"}), 422, "VALIDATION_FAILED")
    err(post(fallback_profile_id=str(uuid.uuid4())), 422, "VALIDATION_FAILED")
    err(post(secret_ref={"provider": "env"}), 422, "VALIDATION_FAILED")  # a name is required
    err(post(secret_ref={"provider": "env", "ref": "K", "value": "sk-live"}), 422, "VALIDATION_FAILED")  # no value field
    err(post(api_key="sk-live-123"), 422, "VALIDATION_FAILED")
    err(post(allowed_destination_class="SECRET"), 422, "VALIDATION_FAILED")
    err(post(tenant_id=str(w.tenant)), 422, "VALIDATION_FAILED")
    assert admin(env, "SELECT count(*) FROM model_profiles WHERE tenant_id = %s AND provider = 'anthropic'", (w.tenant,)) == [(0,)]
    absent = {k: v for k, v in profile_body(name="no-price").items() if k != "cost"}
    made = http.post("/v1/model-profiles", json=absent, headers={**w.headers, **idem()})
    assert made.status_code == 201 and made.json()["cost"] == {
        "input_per_mtok": None, "output_per_mtok": None, "currency": None, "state": "UNKNOWN"}  # unknown is not zero
    fb = http.post("/v1/model-profiles", json=profile_body(fallback_profile_id=made.json()["id"]),
                   headers={**w.headers, **idem()})
    assert fb.status_code == 201 and fb.json()["fallback_profile_id"] == made.json()["id"]


def test_prompt_versions_are_immutable_and_bind_a_template(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    body = {"name": "reconcile-prompt", "template_ref": str(w.seed.template),
            "variables_schema": {"type": "object", "properties": {"period": {"type": "string"}}}}
    r = http.post("/v1/prompt-versions", json=body, headers={**w.headers, **idem()})
    assert r.status_code == 201, r.text
    created = r.json()
    schema_check("PromptVersion", created)
    example("api_033_prompt_version", created)
    assert created["version_no"] == 1 and created["lifecycle"] == "APPROVED" and created["template_ref"] == str(w.seed.template)
    err(http.post("/v1/prompt-versions", json=body, headers={**w.headers, **idem()}), 409, "DUPLICATE_NAME")
    err(http.post("/v1/prompt-versions", json={**body, "base_version_no": 2}, headers={**w.headers, **idem()}), 409,
        "REVISION_CONFLICT")
    nxt = http.post("/v1/prompt-versions", json={**body, "base_version_no": 1}, headers={**w.headers, **idem()})
    assert nxt.status_code == 201 and nxt.json()["version_no"] == 2
    err(http.post("/v1/prompt-versions", json={**body, "name": "other", "template_ref": str(uuid.uuid4())},
                  headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")
    err(http.post("/v1/prompt-versions", json={**body, "name": "other", "template_ref": str(w.seed.artifact)},
                  headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")  # an input file is not a template
    err(http.post("/v1/prompt-versions", json={**body, "name": "other", "variables_schema": {"secret": "x"}},
                  headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")
    page = http.get("/v1/prompt-versions", headers=w.headers).json()
    schema_check("Page_PromptVersion", page)
    assert page["items"][0]["id"] == nxt.json()["id"]
    assert admin(env, "SELECT count(*) FROM dependency_versions WHERE tenant_id = %s AND dep_type = 'PROMPT' AND dep_id = %s",
                 (w.tenant, created["id"])) == [(1,)]
    # the table is append only for the API role: a version cannot be changed afterwards
    import psycopg
    import pytest

    with psycopg.connect(env.dsn["rf_api"]) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(w.tenant),))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE prompt_versions SET lifecycle = 'RETIRED' WHERE id = %s", (created["id"],))


def test_default_deny_audit_csrf_and_isolation(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    reader = world(env, keys, perms=("profile:read",))
    err(http.post("/v1/model-profiles", json=profile_body(), headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    err(http.post("/v1/prompt-versions", json={"name": "n", "template_ref": str(reader.seed.template), "variables_schema": {}},
                  headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    denied = admin(env, "SELECT event_type, decision FROM audit_events WHERE tenant_id = %s AND event_type LIKE '%%.denied'"
                   " ORDER BY event_type", (reader.tenant,))
    assert denied == [("model_profile.created.denied", "DENY"), ("prompt_version.created.denied", "DENY")]
    nobody = world(env, keys, perms=("run:read",))
    err(http.get("/v1/model-profiles", headers=nobody.headers), 403, "FORBIDDEN")
    err(http.get("/v1/prompt-versions", headers=nobody.headers), 403, "FORBIDDEN")
    err(http.get("/v1/model-profiles"), 401, "AUTH_REQUIRED")
    err(http.post("/v1/model-profiles", json=profile_body(), headers=idem()), 401, "AUTH_REQUIRED")
    w = world(env, keys)
    err(http.post("/v1/model-profiles", json=profile_body(), headers=w.headers), 400, "IDEMPOTENCY_KEY_REQUIRED")
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    err(http.post("/v1/model-profiles", json=profile_body(), headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    ok = http.post("/v1/model-profiles", json=profile_body(), headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN})
    assert ok.status_code == 201
    other = world(env, keys)
    mine = http.get("/v1/model-profiles", headers=w.headers).json()["items"]
    theirs = http.get("/v1/model-profiles", headers=other.headers).json()["items"]
    assert not {p["id"] for p in mine} & {p["id"] for p in theirs}
    err(http.post("/v1/model-profiles", json=profile_body(fallback_profile_id=mine[0]["id"]),
                  headers={**other.headers, **idem()}), 422, "VALIDATION_FAILED")  # another workspace's profile
    err(http.post("/v1/prompt-versions", json={"name": "n", "template_ref": str(w.seed.template), "variables_schema": {}},
                  headers={**other.headers, **idem()}), 422, "VALIDATION_FAILED")

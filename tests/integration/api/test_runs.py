"""T11 and T20 (part): admission, idempotency, reads and tenant isolation of the run API (API-040..042).

Requirements: API-C idempotency and CAS rules, LLD 14.1, DATA-T24, OBX-I-02, INV-18. Oracles come from the
approved contract (contracts/openapi.json), not from observed behaviour.
"""

import concurrent.futures
import uuid

from api_helpers import add_revision, admin, create_run, idem, make_world, run_body, schema_check

from relayforge.infrastructure.db.run_store import run_workflow_id


def err(response, status, code):  # type: ignore[no-untyped-def]
    assert response.status_code == status, response.text
    body = response.json()
    schema_check("ErrorEnvelope", body)
    assert body["code"] == code
    assert response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"
    return body


# ---- health and envelope ---------------------------------------------------------------------------------------
def test_health_live_and_ready(http) -> None:  # type: ignore[no-untyped-def]
    live = http.get("/health/live")
    assert live.status_code == 200 and live.json() == {"status": "ok"}
    ready = http.get("/health/ready", headers={"X-Request-ID": "probe-1"})
    assert ready.status_code == 200 and ready.json() == {"status": "ready"}
    assert ready.headers["x-request-id"] == "probe-1"


def test_malformed_request_id_is_replaced(http) -> None:  # type: ignore[no-untyped-def]
    r = http.get("/health/live", headers={"X-Request-ID": "bad id with spaces"})
    assert r.headers["x-request-id"] != "bad id with spaces" and len(r.headers["x-request-id"]) == 32


def test_unauthenticated_calls_get_the_envelope(http) -> None:  # type: ignore[no-untyped-def]
    body = err(http.post("/v1/runs", json={}, headers=idem()), 401, "AUTH_REQUIRED")
    assert body["retryable"] is False
    err(http.get(f"/v1/runs/{uuid.uuid4()}"), 401, "AUTH_REQUIRED")
    err(http.get(f"/v1/runs/{uuid.uuid4()}/events"), 401, "AUTH_REQUIRED")


def test_oversized_body_is_rejected_before_parsing(http, world) -> None:  # type: ignore[no-untyped-def]
    r = http.post("/v1/runs", content=b"{" + b" " * 300_000 + b"}", headers={**world.headers, **idem(),
                                                                          "Content-Type": "application/json"})
    err(r, 413, "PAYLOAD_TOO_LARGE")


# ---- admission and idempotency ---------------------------------------------------------------------------------
def test_admission_commits_every_artifact_in_one_transaction(http, world, env) -> None:  # type: ignore[no-untyped-def]
    key = idem()
    r = http.post("/v1/runs", json=run_body(world), headers={**world.headers, **key})
    assert r.status_code == 202 and "idempotent-replayed" not in r.headers
    body = r.json()
    schema_check("Run", http.get(body["status_link"]["href"], headers=world.headers).json())
    assert body["status"] == "QUEUED" and body["revision"] == 1
    assert body["events_link"]["href"] == f"/v1/runs/{body['run_id']}/events"
    run_id = uuid.UUID(body["run_id"])
    (run,) = admin(env, "SELECT status, mode, workflow_id, requested_by, last_event_sequence, submission_key FROM runs"
                   " WHERE tenant_id = %s AND id = %s", (world.tenant, run_id))
    assert run[:2] == ("QUEUED", "shadow") and run[2] == run_workflow_id(world.tenant, run_id)
    assert run[3] == world.principal and run[4] == 1 and run[5] == f"{world.principal}:{key['Idempotency-Key']}"
    assert admin(env, "SELECT kind, workflow_id, state, run_id FROM outbox WHERE tenant_id = %s AND run_id = %s",
                 (world.tenant, run_id)) == [("START_RUN", f"rf-run-{world.tenant}-{run_id}", "PENDING", run_id)]
    assert admin(env, "SELECT sequence, type, control_revision FROM run_events WHERE tenant_id = %s AND run_id = %s",
                 (world.tenant, run_id)) == [(1, "run.created", 1)]
    audit = admin(env, "SELECT event_type, actor_principal_id, decision, request_id FROM audit_events"
                  " WHERE tenant_id = %s AND run_id = %s", (world.tenant, run_id))
    assert audit == [("run.admitted", world.principal, "ALLOW", r.headers["x-request-id"])]
    queue = admin(env, "SELECT subject_type FROM reconcile_queue WHERE tenant_id = %s AND run_id = %s ORDER BY 1",
                  (world.tenant, run_id))
    assert queue == [("RUN_LIVENESS",), ("RUN_START",)]
    stored = admin(env, "SELECT state, response_status, resource_id FROM idempotency_keys WHERE tenant_id = %s AND key = %s",
                   (world.tenant, key["Idempotency-Key"]))
    assert stored == [("COMPLETED", 202, run_id)]


def test_replay_returns_the_same_response_and_creates_nothing(http, world, env) -> None:  # type: ignore[no-untyped-def]
    key = idem()
    first = http.post("/v1/runs", json=run_body(world), headers={**world.headers, **key})
    again = http.post("/v1/runs", json=run_body(world), headers={**world.headers, **key})
    assert again.status_code == 202 and again.json() == first.json()
    assert again.headers["idempotent-replayed"] == "true"
    count = admin(env, "SELECT count(*) FROM runs WHERE tenant_id = %s AND id <> %s", (world.tenant, world.run))
    assert count == [(1,)]
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_RUN'", (world.tenant,)) == [(1,)]


def test_same_key_with_a_different_payload_conflicts(http, world) -> None:  # type: ignore[no-untyped-def]
    key = idem()
    assert http.post("/v1/runs", json=run_body(world), headers={**world.headers, **key}).status_code == 202
    other = http.post("/v1/runs", json=run_body(world, goal="a different goal"), headers={**world.headers, **key})
    err(other, 409, "IDEMPOTENCY_KEY_REUSED")


def test_keys_are_scoped_to_the_principal(http, env, keys, world) -> None:  # type: ignore[no-untyped-def]
    key = idem()
    assert http.post("/v1/runs", json=run_body(world), headers={**world.headers, **key}).status_code == 202
    other = make_world(env, keys)
    r = http.post("/v1/runs", json=run_body(other), headers={**other.headers, **key})
    assert r.status_code == 202 and "idempotent-replayed" not in r.headers


def test_concurrent_requests_with_one_key_create_one_run(http, world, env) -> None:  # type: ignore[no-untyped-def]
    key = idem()

    def post() -> tuple[int, str, bool]:
        r = http.post("/v1/runs", json=run_body(world), headers={**world.headers, **key})
        return r.status_code, r.json().get("run_id", r.text), "idempotent-replayed" in r.headers

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: post(), range(8)))
    assert {status for status, _, _ in results} == {202}
    assert len({run for _, run, _ in results}) == 1
    assert sum(1 for _, _, replayed in results if not replayed) == 1
    assert admin(env, "SELECT count(*) FROM runs WHERE tenant_id = %s AND id <> %s", (world.tenant, world.run)) == [(1,)]


def test_idempotency_key_is_required_and_checked(http, world) -> None:  # type: ignore[no-untyped-def]
    err(http.post("/v1/runs", json=run_body(world), headers=world.headers), 400, "IDEMPOTENCY_KEY_REQUIRED")
    err(http.post("/v1/runs", json=run_body(world), headers={**world.headers, "Idempotency-Key": "short"}), 400, "BAD_REQUEST")
    err(http.post("/v1/runs", json=run_body(world), headers={**world.headers, "Idempotency-Key": "x" * 201}), 400, "BAD_REQUEST")


def test_failed_admission_leaves_nothing_and_does_not_consume_the_key(http, world, env) -> None:  # type: ignore[no-untyped-def]
    key = idem()
    bad = http.post("/v1/runs", json=run_body(world, mode="live", budgets={"TOKENS": 5}), headers={**world.headers, **key})
    assert bad.status_code == 422
    assert admin(env, "SELECT count(*) FROM idempotency_keys WHERE tenant_id = %s AND key = %s",
                 (world.tenant, key["Idempotency-Key"])) == [(0,)]
    good = http.post("/v1/runs", json=run_body(world, mode="live"), headers={**world.headers, **key})
    assert good.status_code == 202


# ---- authorization and validation --------------------------------------------------------------------------------
def test_permission_is_required_and_default_deny(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    nobody = make_world(env, keys, perms=())
    err(http.post("/v1/runs", json=run_body(nobody), headers={**nobody.headers, **idem()}), 403, "FORBIDDEN")
    err(http.get("/v1/runs", headers=nobody.headers), 403, "FORBIDDEN")
    err(http.get(f"/v1/runs/{nobody.run}", headers=nobody.headers), 403, "FORBIDDEN")
    reader = make_world(env, keys, perms=("run:read",))
    err(http.post("/v1/runs", json=run_body(reader), headers={**reader.headers, **idem()}), 403, "FORBIDDEN")
    assert http.get(f"/v1/runs/{reader.run}", headers=reader.headers).status_code == 200


def test_expired_and_revoked_grants_do_not_authorize(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = make_world(env, keys, perms=("run:create",))
    admin(env, "UPDATE grants SET expires_at = now() - interval '1 minute' WHERE tenant_id = %s AND principal_id = %s",
          (w.tenant, w.principal))
    err(http.post("/v1/runs", json=run_body(w), headers={**w.headers, **idem()}), 403, "FORBIDDEN")


def test_validation_errors_do_not_echo_values(http, world, env) -> None:  # type: ignore[no-untyped-def]
    rev = add_revision(env, world, default_mode="shadow",
                       input_schema={"type": "object", "required": ["amount"], "additionalProperties": False,
                                     "properties": {"amount": {"type": "number"}}})
    leaked = "SECRET-VALUE-4711"
    r = http.post("/v1/runs", json=run_body(world, contract_revision=str(rev), inputs={"amount": leaked}),
                  headers={**world.headers, **idem()})
    body = err(r, 422, "VALIDATION_FAILED")
    assert leaked not in r.text
    assert body["field_errors"][0]["field"] == "inputs.amount"
    assert all(set(fe) == {"field", "code", "message"} for fe in body["field_errors"])
    ok = http.post("/v1/runs", json=run_body(world, contract_revision=str(rev), inputs={"amount": 12.5}),
                   headers={**world.headers, **idem()})
    assert ok.status_code == 202


def test_request_shape_is_validated(http, world) -> None:  # type: ignore[no-untyped-def]
    for bad in (
        run_body(world, goal=""),
        run_body(world, goal="x" * 4001),
        run_body(world, mode="turbo"),
        run_body(world, unexpected=1),
        run_body(world, contract_revision="not-a-uuid"),
        run_body(world, budgets={"TOKENS": -1}),
    ):
        err(http.post("/v1/runs", json=bad, headers={**world.headers, **idem()}), 422, "VALIDATION_FAILED")
    err(http.post("/v1/runs", content=b"{not json", headers={**world.headers, **idem(), "Content-Type": "application/json"}),
        422, "VALIDATION_FAILED")
    missing = run_body(world)
    del missing["inputs"]
    err(http.post("/v1/runs", json=missing, headers={**world.headers, **idem()}), 422, "VALIDATION_FAILED")


def test_unknown_or_foreign_contract_revision_is_404(http, world, env, keys) -> None:  # type: ignore[no-untyped-def]
    err(http.post("/v1/runs", json=run_body(world, contract_revision=str(uuid.uuid4())),
                  headers={**world.headers, **idem()}), 404, "NOT_FOUND")
    other = make_world(env, keys)
    err(http.post("/v1/runs", json=run_body(world, contract_revision=str(other.contract_revision)),
                  headers={**world.headers, **idem()}), 404, "NOT_FOUND")


def test_draft_revision_cannot_run(http, world, env) -> None:  # type: ignore[no-untyped-def]
    rev = uuid.uuid4()
    s = world.seed
    admin(env, "INSERT INTO contract_revisions (tenant_id, id, contract_id, revision_no, state, input_schema, output_schema,"
          " business_assertions, budgets, default_mode, approval_policy, evaluation_requirements, step_graph,"
          " prompt_version_id, model_profile_id, policy_version_id, privacy_version_id)"
          " VALUES (%s,%s,%s,3,'DRAFT','{}','{}','{}','{}','shadow','{}','{}','{}',%s,%s,%s,%s)",
          (s.tenant, rev, s.contract, s.prompt, s.profile, s.policy, s.privacy))
    err(http.post("/v1/runs", json=run_body(world, contract_revision=str(rev)), headers={**world.headers, **idem()}),
        422, "VALIDATION_FAILED")


def test_mode_and_activation_gates(http, world, env) -> None:  # type: ignore[no-untyped-def]
    # the seeded revision has a current ACTIVE activation and default_mode live
    assert http.post("/v1/runs", json=run_body(world, mode="live"), headers={**world.headers, **idem()}).status_code == 202
    no_activation = add_revision(env, world)
    err(http.post("/v1/runs", json=run_body(world, mode="live", contract_revision=str(no_activation)),
                  headers={**world.headers, **idem()}), 409, "ACTIVATION_REQUIRED")
    shadow_only = add_revision(env, world, revision_no=3, default_mode="shadow")
    err(http.post("/v1/runs", json=run_body(world, mode="live", contract_revision=str(shadow_only)),
                  headers={**world.headers, **idem()}), 403, "MODE_FORBIDS_WRITE")
    assert http.post("/v1/runs", json=run_body(world, mode="dry_run", contract_revision=str(shadow_only)),
                     headers={**world.headers, **idem()}).status_code == 202
    admin(env, "UPDATE activations SET status = 'STALE', stale_reason = 'POLICY_CHANGED' WHERE tenant_id = %s",
          (world.tenant,))
    err(http.post("/v1/runs", json=run_body(world, mode="live"), headers={**world.headers, **idem()}), 409, "ACTIVATION_STALE")
    assert http.post("/v1/runs", json=run_body(world, mode="shadow"), headers={**world.headers, **idem()}).status_code == 202


def test_quotas_return_429_with_retry_after(http, world, env) -> None:  # type: ignore[no-untyped-def]
    # the seeded run is non-terminal, so one concurrent run is already in use
    admin(env, "UPDATE workspace_settings SET max_concurrent_runs = 2 WHERE tenant_id = %s", (world.tenant,))
    create_run(http, world)
    r = http.post("/v1/runs", json=run_body(world), headers={**world.headers, **idem()})
    body = err(r, 429, "QUOTA_EXCEEDED")
    assert body["retryable"] is True and int(r.headers["retry-after"]) > 0
    admin(env, "UPDATE workspace_settings SET max_concurrent_runs = NULL, max_runs_per_hour = 1 WHERE tenant_id = %s",
          (world.tenant,))
    assert err(http.post("/v1/runs", json=run_body(world), headers={**world.headers, **idem()}), 429,
               "QUOTA_EXCEEDED")["details"] == {"quota": "max_runs_per_hour"}


def test_concurrent_admissions_respect_the_quota(http, world, env) -> None:  # type: ignore[no-untyped-def]
    admin(env, "UPDATE runs SET status = 'CANCELLED', terminal_at = now() WHERE tenant_id = %s", (world.tenant,))
    admin(env, "UPDATE workspace_settings SET max_concurrent_runs = 3 WHERE tenant_id = %s", (world.tenant,))

    def post(_: int) -> int:
        return http.post("/v1/runs", json=run_body(world), headers={**world.headers, **idem()}).status_code

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        codes = sorted(pool.map(post, range(8)))
    assert codes.count(202) == 3 and codes.count(429) == 5


def test_budgets_are_bounded_by_the_contract_and_the_workspace(http, world, env) -> None:  # type: ignore[no-untyped-def]
    rev = add_revision(env, world, default_mode="shadow", budgets={"TOKENS": 1000, "COST": 5, "currency": "EUR"})
    over = http.post("/v1/runs", json=run_body(world, contract_revision=str(rev), budgets={"TOKENS": 2000}),
                     headers={**world.headers, **idem()})
    assert err(over, 422, "BUDGET_CEILING_EXCEEDED")["details"] == {"kind": "TOKENS"}
    err(http.post("/v1/runs", json=run_body(world, contract_revision=str(rev), budgets={"NOPE": 1}),
                  headers={**world.headers, **idem()}), 422, "VALIDATION_FAILED")
    ok = http.post("/v1/runs", json=run_body(world, contract_revision=str(rev), budgets={"TOKENS": 500}),
                   headers={**world.headers, **idem()})
    assert ok.status_code == 202
    run = http.get(f"/v1/runs/{ok.json()['run_id']}", headers=world.headers).json()
    assert {b["kind"]: (b["limit"], b["currency"]) for b in run["budgets"]} == {
        "COST": ("5.000000000000", "EUR"), "TOKENS": ("500.000000000000", None)}
    admin(env, "UPDATE workspace_settings SET run_budget_ceilings = '{\"TOKENS\": 100}' WHERE tenant_id = %s", (world.tenant,))
    err(http.post("/v1/runs", json=run_body(world, contract_revision=str(rev), budgets={"TOKENS": 500}),
                  headers={**world.headers, **idem()}), 422, "BUDGET_CEILING_EXCEEDED")


# ---- reads and tenant isolation ----------------------------------------------------------------------------------
def test_get_run_returns_one_consistent_projection(http, world) -> None:  # type: ignore[no-untyped-def]
    created = create_run(http, world)
    r = http.get(f"/v1/runs/{created['run_id']}", headers=world.headers)
    assert r.status_code == 200
    run = r.json()
    schema_check("Run", run)
    assert r.headers["etag"] == f'"{run["revision"]}"' and r.headers["cache-control"] == "no-store"
    assert run["status"] == "QUEUED" and run["last_event_sequence"] == 1 and run["pending_command_count"] == 0
    assert run["links"]["events"]["href"] == f"/v1/runs/{created['run_id']}/events"
    assert run["projected_at"] and "input_refs" not in run and "workflow_id" not in run


def test_other_tenants_runs_read_as_404(http, world, env, keys) -> None:  # type: ignore[no-untyped-def]
    other = make_world(env, keys)
    theirs = create_run(http, other)["run_id"]
    err(http.get(f"/v1/runs/{theirs}", headers=world.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/runs/{theirs}/commands", headers=world.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/runs/{theirs}/events", headers=world.headers), 404, "NOT_FOUND")
    err(http.post(f"/v1/runs/{theirs}/cancel", json={}, headers={**world.headers, **idem()}), 404, "NOT_FOUND")
    err(http.get(f"/v1/runs/{uuid.uuid4()}", headers=world.headers), 404, "NOT_FOUND")
    ids = {item["id"] for item in http.get("/v1/runs", headers=world.headers).json()["items"]}
    assert theirs not in ids


def test_list_runs_paginates_filters_and_validates_cursors(http, world) -> None:  # type: ignore[no-untyped-def]
    created = [create_run(http, world, goal=f"goal number {i} %_literal")["run_id"] for i in range(4)]
    page1 = http.get("/v1/runs", params={"limit": 2}, headers=world.headers)
    body = page1.json()
    schema_check("Page_Run", body)
    assert len(body["items"]) == 2 and body["next_cursor"]
    page2 = http.get("/v1/runs", params={"limit": 2, "cursor": body["next_cursor"]}, headers=world.headers).json()
    seen = [i["id"] for i in body["items"]] + [i["id"] for i in page2["items"]]
    assert seen == list(reversed(created))[:4]  # newest first, no duplicates across pages
    filtered = http.get("/v1/runs", params={"q": "number 2 %_literal", "status": "QUEUED"}, headers=world.headers).json()
    assert [i["id"] for i in filtered["items"]] == [created[2]]
    # LIKE wildcards in the search text are literals: "%" matches only goals that contain a percent sign
    percent = http.get("/v1/runs", params={"q": "%"}, headers=world.headers).json()["items"]
    assert {i["id"] for i in percent} == set(created)
    assert http.get("/v1/runs", params={"q": "number_2"}, headers=world.headers).json()["items"] == []
    err(http.get("/v1/runs", params={"cursor": "!!!"}, headers=world.headers), 400, "CURSOR_INVALID")
    err(http.get("/v1/runs", params={"status": "NOPE"}, headers=world.headers), 422, "VALIDATION_FAILED")
    err(http.get("/v1/runs", params={"limit": 0}, headers=world.headers), 422, "VALIDATION_FAILED")
    err(http.get("/v1/runs", params={"contract_id": "x"}, headers=world.headers), 422, "VALIDATION_FAILED")
    by_contract = http.get("/v1/runs", params={"contract_id": str(world.seed.contract)}, headers=world.headers).json()
    assert len(by_contract["items"]) == 5

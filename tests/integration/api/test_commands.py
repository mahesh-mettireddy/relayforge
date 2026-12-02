"""T11 and T20 (part): command acceptance, CAS, cancel and CSRF on cookie mutations (API-043, API-044, API-049).

Requirements: STM-D-01 (durable acknowledgement, per-run command_seq under the run row lock), API-C CAS rules,
SEC-04 (CSRF), INV-18.
"""

import concurrent.futures
import uuid

import psycopg
from api_helpers import ORIGIN, admin, create_run, idem, make_world, schema_check

from relayforge.api.auth.router import CSRF_HEADER, SESSION_COOKIE
from relayforge.infrastructure.identity.sessions import SessionService, Workspace


def err(response, status, code):  # type: ignore[no-untyped-def]
    assert response.status_code == status, response.text
    body = response.json()
    schema_check("ErrorEnvelope", body)
    assert body["code"] == code
    return body


def command(http, w, run_id, type_, payload=None, **extra):  # type: ignore[no-untyped-def]
    body = {"type": type_, "payload": payload or {}, **extra}
    return http.post(f"/v1/runs/{run_id}/commands", json=body, headers={**w.headers, **idem()})


def test_pause_is_persisted_durably_with_every_side_record(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    r = command(http, world, run_id, "PAUSE", {"reason": "operator check"})
    assert r.status_code == 202
    body = r.json()
    schema_check("Command", body)
    assert body["state"] == "PERSISTED" and body["command_seq"] == 1 and body["delivery"] == "PENDING"
    assert body["links"]["run"]["href"] == f"/v1/runs/{run_id}"
    cid = uuid.UUID(body["command_id"])
    (row,) = admin(env, "SELECT command_type, state, command_seq, requested_by, reason FROM commands"
                   " WHERE tenant_id = %s AND command_id = %s", (world.tenant, cid))
    assert row == ("PAUSE", "PERSISTED", 1, world.principal, "operator check")
    assert admin(env, "SELECT pause_requested, command_seq_next, last_event_sequence FROM runs WHERE tenant_id = %s AND id = %s",
                 (world.tenant, run_id)) == [(True, 2, 2)]
    assert admin(env, "SELECT kind, workflow_id, payload FROM outbox WHERE tenant_id = %s AND command_id = %s",
                 (world.tenant, cid)) == [("SIGNAL_COMMAND", f"rf-run-{world.tenant}-{run_id}", {"watermark": 1})]
    assert admin(env, "SELECT sequence, type, data FROM run_events WHERE tenant_id = %s AND run_id = %s AND sequence = 2",
                 (world.tenant, run_id)) == [(2, "command.accepted", {"command_id": str(cid), "command_seq": 1, "type": "PAUSE"})]
    assert admin(env, "SELECT event_type FROM audit_events WHERE tenant_id = %s AND run_id = %s ORDER BY occurred_at, event_type",
                 (world.tenant, run_id)) == [("run.admitted",), ("command.accepted",)]
    assert admin(env, "SELECT count(*) FROM reconcile_queue WHERE tenant_id = %s AND subject_type = 'COMMAND_UNAPPLIED'",
                 (world.tenant,)) == [(1,)]
    run = http.get(f"/v1/runs/{run_id}", headers=world.headers).json()
    assert run["pending_command_count"] == 1 and run["last_event_sequence"] == 2


def test_command_replay_and_conflicting_reuse(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    h = {**world.headers, **idem()}
    first = http.post(f"/v1/runs/{run_id}/commands", json={"type": "PAUSE", "payload": {}}, headers=h)
    again = http.post(f"/v1/runs/{run_id}/commands", json={"type": "PAUSE", "payload": {}}, headers=h)
    assert again.status_code == 202 and again.json() == first.json() and again.headers["idempotent-replayed"] == "true"
    assert admin(env, "SELECT count(*) FROM commands WHERE tenant_id = %s AND run_id = %s", (world.tenant, run_id)) == [(1,)]
    err(http.post(f"/v1/runs/{run_id}/commands", json={"type": "PAUSE", "payload": {"reason": "different"}}, headers=h),
        409, "IDEMPOTENCY_KEY_REUSED")
    # the same key on another run is another operation, so it is a new command
    other = create_run(http, world)["run_id"]
    assert http.post(f"/v1/runs/{other}/commands", json={"type": "PAUSE", "payload": {}}, headers=h).status_code == 202


def test_command_sequences_have_no_gaps_under_concurrency(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]

    def post(_: int) -> int:
        return command(http, world, run_id, "PAUSE").json()["command_seq"]

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        seqs = sorted(pool.map(post, range(10)))
    assert seqs == list(range(1, 11))
    events = admin(env, "SELECT sequence FROM run_events WHERE tenant_id = %s AND run_id = %s ORDER BY sequence",
                   (world.tenant, run_id))
    assert [e[0] for e in events] == list(range(1, 12))


def test_expected_control_revision_is_compare_and_set(http, world) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    revision = http.get(f"/v1/runs/{run_id}", headers=world.headers).json()["revision"]
    payload = {"clarification_id": str(uuid.uuid4()), "answer": "yes"}
    # required for a non-dominating command
    body = err(command(http, world, run_id, "CLARIFY", payload), 422, "VALIDATION_FAILED")
    assert body["field_errors"][0]["field"] == "expected_control_revision"
    stale = err(command(http, world, run_id, "REVISE_GOAL", {"expected_goal_revision": 1, "goal": "new goal"},
                        expected_control_revision=revision + 5), 409, "REVISION_CONFLICT")
    assert stale["details"]["current_control_revision"] == revision
    ok = command(http, world, run_id, "REVISE_GOAL", {"expected_goal_revision": 1, "goal": "new goal"},
                 expected_control_revision=revision)
    assert ok.status_code == 202
    # optional for PAUSE, but checked when present
    err(command(http, world, run_id, "PAUSE", expected_control_revision=revision + 1), 409, "REVISION_CONFLICT")
    assert command(http, world, run_id, "PAUSE", expected_control_revision=revision).status_code == 202


def test_a_rejected_command_leaves_no_trace(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    err(command(http, world, run_id, "PAUSE", expected_control_revision=99), 409, "REVISION_CONFLICT")
    assert admin(env, "SELECT command_seq_next, last_event_sequence FROM runs WHERE tenant_id = %s AND id = %s",
                 (world.tenant, run_id)) == [(1, 1)]
    assert admin(env, "SELECT count(*) FROM commands WHERE tenant_id = %s AND run_id = %s", (world.tenant, run_id)) == [(0,)]


def test_terminal_runs_refuse_commands(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    admin(env, "UPDATE runs SET status = 'FAILED', terminal_at = now() WHERE tenant_id = %s AND id = %s", (world.tenant, run_id))
    err(command(http, world, run_id, "PAUSE"), 409, "RUN_TERMINAL")
    err(http.post(f"/v1/runs/{run_id}/cancel", json={}, headers={**world.headers, **idem()}), 409, "RUN_TERMINAL")


def test_cancel_route_records_the_intent(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    r = http.post(f"/v1/runs/{run_id}/cancel", json={"reason": "no longer needed"}, headers={**world.headers, **idem()})
    assert r.status_code == 202
    schema_check("Command", r.json())
    assert r.json()["type"] == "CANCEL"
    assert admin(env, "SELECT cancel_requested_at IS NOT NULL, cancel_reason FROM runs WHERE tenant_id = %s AND id = %s",
                 (world.tenant, run_id)) == [(True, "no longer needed")]
    # a second cancel keeps the first reason and still persists its own command
    again = http.post(f"/v1/runs/{run_id}/cancel", json={"reason": "second"}, headers={**world.headers, **idem()})
    assert again.status_code == 202 and again.json()["command_seq"] == 2
    assert admin(env, "SELECT cancel_reason FROM runs WHERE tenant_id = %s AND id = %s", (world.tenant, run_id)) == [
        ("no longer needed",)]
    err(http.post(f"/v1/runs/{run_id}/cancel", json={"surprise": 1}, headers={**world.headers, **idem()}), 422,
        "VALIDATION_FAILED")


def test_each_command_type_needs_its_own_permission(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    cases = {
        "PAUSE": "run:steer", "RESUME": "run:steer", "REPLAN": "run:steer", "CANCEL": "run:cancel",
    }
    for type_, perm in cases.items():
        only_read = make_world(env, keys, perms=("run:create", "run:read"))
        only_this = make_world(env, keys, perms=("run:create", "run:read", perm))
        for w, expected in ((only_read, 403), (only_this, 202)):
            run_id = create_run(http, w)["run_id"]
            payload = {"type": type_, "payload": {}}
            if type_ in ("RESUME", "REPLAN"):
                payload["expected_control_revision"] = 1
            r = http.post(f"/v1/runs/{run_id}/commands", json=payload, headers={**w.headers, **idem()})
            assert r.status_code == expected, (type_, r.text)


def test_clarify_revoke_and_adjust_budget_are_validated_against_stored_state(http, world, env) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    rev = 1
    # clarification of another run or unknown
    err(command(http, world, run_id, "CLARIFY", {"clarification_id": str(uuid.uuid4()), "answer": "x"},
                expected_control_revision=rev), 422, "VALIDATION_FAILED")
    err(command(http, world, run_id, "CLARIFY", {"clarification_id": str(uuid.uuid4())}, expected_control_revision=rev),
        422, "VALIDATION_FAILED")  # neither answer nor artifact
    # revoke a capability: it must exist in the tenant
    err(command(http, world, run_id, "REVOKE_CAPABILITY", {"capability_id": str(uuid.uuid4()), "reason": "r"}),
        422, "VALIDATION_FAILED")
    cap = world.seed.read_cap
    ok = command(http, world, run_id, "REVOKE_CAPABILITY", {"capability_id": str(cap), "reason": "source untrusted"})
    assert ok.status_code == 202
    assert admin(env, "SELECT reason, revoked_by FROM run_capability_revocations WHERE tenant_id = %s AND run_id = %s",
                 (world.tenant, run_id)) == [("source untrusted", world.principal)]
    # budgets: the new limit stays within [reserved + consumed, ceiling]
    admin(env, "INSERT INTO run_budgets (tenant_id, run_id, kind, limit_value, consumed, ceiling) VALUES (%s,%s,'TOKENS',100,40,500)",
          (world.tenant, run_id))
    adj = {"kind": "TOKENS", "new_limit": "300"}
    assert command(http, world, run_id, "ADJUST_BUDGET", adj, expected_control_revision=rev).status_code == 202
    for bad in ("30", "501"):
        e = err(command(http, world, run_id, "ADJUST_BUDGET", {"kind": "TOKENS", "new_limit": bad}, expected_control_revision=rev),
                422, "BUDGET_CEILING_EXCEEDED")
        assert e["details"] == {"kind": "TOKENS"}
    err(command(http, world, run_id, "ADJUST_BUDGET", {"kind": "STEPS", "new_limit": "3"}, expected_control_revision=rev),
        422, "VALIDATION_FAILED")
    err(command(http, world, run_id, "ADJUST_BUDGET", {"kind": "TOKENS", "new_limit": "abc"}, expected_control_revision=rev),
        422, "VALIDATION_FAILED")


def test_payloads_are_closed_per_type(http, world) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    err(command(http, world, run_id, "PAUSE", {"unknown": 1}), 422, "VALIDATION_FAILED")
    err(command(http, world, run_id, "PAUSE", {"reason": "x" * 501}), 422, "VALIDATION_FAILED")
    err(command(http, world, run_id, "NOT_A_TYPE"), 422, "VALIDATION_FAILED")
    err(command(http, world, run_id, "RESUME", {"x": 1}, expected_control_revision=1), 422, "VALIDATION_FAILED")


def test_list_commands_orders_filters_and_paginates(http, world) -> None:  # type: ignore[no-untyped-def]
    run_id = create_run(http, world)["run_id"]
    sent = [command(http, world, run_id, "PAUSE").json()["command_id"] for _ in range(3)]
    page = http.get(f"/v1/runs/{run_id}/commands", params={"limit": 2}, headers=world.headers).json()
    schema_check("Page_Command", page)
    assert [c["command_id"] for c in page["items"]] == sent[:2] and page["next_cursor"]
    rest = http.get(f"/v1/runs/{run_id}/commands", params={"cursor": page["next_cursor"]}, headers=world.headers).json()
    assert [c["command_id"] for c in rest["items"]] == sent[2:] and rest["next_cursor"] is None
    assert http.get(f"/v1/runs/{run_id}/commands", params={"state": "APPLIED"}, headers=world.headers).json()["items"] == []
    err(http.get(f"/v1/runs/{run_id}/commands", params={"state": "BOGUS"}, headers=world.headers), 422, "VALIDATION_FAILED")
    err(http.get(f"/v1/runs/{run_id}/commands", params={"cursor": "e30"}, headers=world.headers), 400, "CURSOR_INVALID")


def test_commands_of_another_tenant_are_not_reachable(http, world, env, keys) -> None:  # type: ignore[no-untyped-def]
    other = make_world(env, keys)
    theirs = create_run(http, other)["run_id"]
    err(command(http, world, theirs, "PAUSE"), 404, "NOT_FOUND")
    assert admin(env, "SELECT count(*) FROM commands WHERE tenant_id = %s AND run_id = %s", (other.tenant, theirs)) == [(0,)]
    assert admin(env, "SELECT count(*) FROM commands WHERE run_id = %s", (theirs,)) == [(0,)]


# ---- CSRF on cookie mutations (SEC-04, API-C-04) ---------------------------------------------------------------
def cookie_session(env, w):  # type: ignore[no-untyped-def]
    sessions = SessionService(lambda: psycopg.connect(env.dsn["rf_api"]), idle_seconds=600, absolute_seconds=3600)
    issued = sessions.create(Workspace(w.tenant, w.principal, "slug", "Name"))
    return {"Cookie": f"{SESSION_COOKIE}={issued.cookie_value}"}, issued.csrf_token


def test_cookie_mutations_need_csrf_token_and_same_origin(http, world, env) -> None:  # type: ignore[no-untyped-def]
    cookie, csrf = cookie_session(env, world)
    body = {"contract_revision": str(world.contract_revision), "mode": "shadow", "goal": "g", "inputs": {}}
    # reads work with the cookie alone
    assert http.get("/v1/runs", headers=cookie).status_code == 200
    key = idem()
    err(http.post("/v1/runs", json=body, headers={**cookie, **key}), 403, "CSRF_FAILED")
    err(http.post("/v1/runs", json=body, headers={**cookie, **key, "Origin": ORIGIN}), 403, "CSRF_FAILED")
    err(http.post("/v1/runs", json=body, headers={**cookie, **key, CSRF_HEADER: csrf}), 403, "CSRF_FAILED")
    err(http.post("/v1/runs", json=body, headers={**cookie, **key, CSRF_HEADER: csrf, "Origin": "https://evil.test"}),
        403, "CSRF_FAILED")
    err(http.post("/v1/runs", json=body, headers={**cookie, **key, CSRF_HEADER: "wrong-token", "Origin": ORIGIN}),
        403, "CSRF_FAILED")
    assert admin(env, "SELECT count(*) FROM runs WHERE tenant_id = %s AND id <> %s", (world.tenant, world.run)) == [(0,)]
    ok = http.post("/v1/runs", json=body, headers={**cookie, **key, CSRF_HEADER: csrf, "Origin": ORIGIN})
    assert ok.status_code == 202
    run_id = ok.json()["run_id"]
    # the same rules cover commands and cancel
    err(http.post(f"/v1/runs/{run_id}/commands", json={"type": "PAUSE", "payload": {}}, headers={**cookie, **idem()}),
        403, "CSRF_FAILED")
    err(http.post(f"/v1/runs/{run_id}/cancel", json={}, headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    assert http.post(f"/v1/runs/{run_id}/cancel", json={},
                     headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN}).status_code == 202


def test_bearer_calls_are_exempt_from_csrf_and_cross_tenant_cookie_is_refused(http, world, env, keys) -> None:  # type: ignore[no-untyped-def]
    body = {"contract_revision": str(world.contract_revision), "mode": "shadow", "goal": "g", "inputs": {}}
    assert http.post("/v1/runs", json=body, headers={**world.headers, **idem()}).status_code == 202
    other = make_world(env, keys)
    cookie, csrf = cookie_session(env, other)
    # the tenant comes from the session, never from the request: a cookie of tenant B cannot name tenant A's contract
    r = http.post("/v1/runs", json=body, headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN})
    err(r, 404, "NOT_FOUND")

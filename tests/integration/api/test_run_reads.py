"""API-046, API-047, API-048, API-055: run actions, the Context Inspector, run artifacts and reconciliation.

Real ASGI app and PostgreSQL. The synthetic world holds a run with an action, an attempt, a receipt, a context
envelope and a model call. Nothing sensitive may leave through these routes: an action view has no arguments, an
artifact view has no storage reference or content and a context view is metadata and counters only.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie
from dbseed import h
from psycopg.types.json import Jsonb

from relayforge.api.auth.router import CSRF_HEADER

READ = ("run:read", "artifact:read")
RECONCILE = ("run:read", "action:reconcile")
EVIDENCE = "evidence-needs-no-secret"


def world(env, keys, perms=READ):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="r")


def add_envelope(env, w, *, step=None, invalidated=False) -> uuid.UUID:  # type: ignore[no-untyped-def]
    """A context envelope shaped like the one the context engine persists, and one model call that used it."""
    s = w.seed
    eid, entity = uuid.uuid4(), uuid.uuid4()
    composition = {
        "sections": {
            "TRUSTED_INSTRUCTIONS": {"items": 3, "estimated_tokens": 400},
            "TASK_STATE": {"items": 1, "estimated_tokens": 120},
            "EVIDENCE": {"items": 2, "estimated_tokens": 900},
        },
        "budget_ledger": {
            "context_limit": 200000, "output_reserve": 8192, "safety_margin": 2000, "working_input_limit": 189808,
            "default_allocation": {"evidence": 90000}, "granted": {"evidence": 80000, "history": 10000},
            "estimated_input": 1420,
        },
        "estimator": "estimate-v1",
        "truncation": [],
        "sanitization": {"PERSON": 4, "EMAIL_ADDRESS": 2},
        "destination_class": "CONFIDENTIAL",
    }
    notes = [
        {"kind": "compaction", "action": "evidence_truncated", "shown": 2, "total": 5, "reason": "token_budget"},
        {"kind": "retrieval", "method": "fts", "query": "SECRET-QUERY-TEXT", "shown": 2, "total": 5,
         "result": "results", "note": "free text must not leave"},
        {"kind": "sanitization", "counters": {"PERSON": 4}},
    ]
    vector = {"entries": [{"dep_type": "ENTITY", "dep_id": str(entity), "revision_no": 3},
                          {"dep_type": "GOAL", "dep_id": str(s.run), "revision_no": 1}], "revocation_epoch": 1}
    admin(env, "INSERT INTO context_envelopes (tenant_id, id, run_id, step_id, plan_revision_no, envelope_hash,"
          " dependency_vector, dependency_vector_hash, composition, fact_revisions, selected_capability_ids, notes,"
          " token_budget, estimated_input_tokens, input_tokens, input_tokens_state, invalidated_at,"
          " invalidation_reason) VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,200000,1420,%s,%s,%s,%s)",
          (w.tenant, eid, s.run, step, h(), Jsonb(vector), h(), Jsonb(composition),
           Jsonb([{"entity_id": str(entity), "revision_no": 3, "provenance_ref": "C1"}]),
           Jsonb([str(s.read_cap)]), Jsonb(notes), 1420 if not invalidated else None,
           "ESTIMATED" if not invalidated else "UNKNOWN", datetime.now(UTC) if invalidated else None,
           "DEPENDENCY_CHANGED" if invalidated else None))
    admin(env, "INSERT INTO model_calls (tenant_id, id, run_id, step_id, model_profile_id, context_envelope_id,"
          " envelope_hash, dependency_vector_hash, outcome, input_tokens, input_tokens_state, output_tokens,"
          " output_tokens_state, cost_state, reserved_tokens, latency_ms, started_at, finished_at)"
          " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'PROPOSAL',1388,'ACTUAL',NULL,'UNKNOWN','UNKNOWN',9612,840,now(),now())",
          (w.tenant, uuid.uuid4(), s.run, step, s.profile, eid, h(), h()))
    return eid


def test_run_actions_are_listed_without_arguments(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    s = w.seed
    page = http.get(f"/v1/runs/{s.run}/actions", headers=w.headers)
    assert page.status_code == 200, page.text
    body = page.json()
    schema_check("Page_ActionView", body)
    assert s.marker not in page.text and "arguments" not in page.text  # the action arguments hold the marker
    (action,) = body["items"]
    example("api_046_actions", body)
    assert action["id"] == str(s.action) and action["status"] == "AWAITING_APPROVAL" and action["effect_class"] == "WRITE"
    assert action["capability"] == {"id": str(s.write_cap), "key": "orders.update", "version": 1}
    assert action["destination"] == "orders.update" and len(action["canonical_hash"]) == 64
    assert [a["state"] for a in action["attempts"]] == ["CLAIMED"] and action["attempts"][0]["finished_at"] is None
    assert action["receipt"] == {"external_reference": None, "verification_state": "PENDING", "verified_at": None,
                                 "attested": False}
    assert action["resolution_basis"] is None and action["revision"] == 1
    assert http.get(f"/v1/runs/{s.run}/actions", params={"status": "AWAITING_APPROVAL"}, headers=w.headers).json()["items"]
    assert http.get(f"/v1/runs/{s.run}/actions", params={"status": "FAILED"}, headers=w.headers).json()["items"] == []
    err(http.get(f"/v1/runs/{s.run}/actions", params={"status": "NOT_A_STATUS"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get(f"/v1/runs/{s.run}/actions", params={"status": "lower"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get(f"/v1/runs/{s.run}/actions", params={"cursor": "e30"}, headers=w.headers), 400, "CURSOR_INVALID")
    err(http.get(f"/v1/runs/{uuid.uuid4()}/actions", headers=w.headers), 404, "NOT_FOUND")
    # a verified action with an attested receipt is never shown as a verified one
    admin(env, "UPDATE receipts SET verification_state = 'UNKNOWN', verified_at = now(), attested_by = %s,"
          " attestation_reason = 'checked'"
          " WHERE id = %s", (s.checker, s.receipt))
    again = http.get(f"/v1/runs/{s.run}/actions", headers=w.headers).json()["items"][0]
    assert again["receipt"]["attested"] is True and again["receipt"]["verification_state"] == "UNKNOWN"
    # paging
    second = uuid.uuid4()
    admin(env, "INSERT INTO action_proposals (tenant_id, id, run_id, plan_revision_no, step_id, proposal_id, capability_id,"
          " effect_class, status, arguments, arguments_classification, canonical_hash, hash_version, resource_key,"
          " desired_outcome, justification, risk_class, dependency_vector_hash, idempotency_key)"
          " VALUES (%s,%s,%s,1,%s,%s,%s,'READ','VALIDATED','{}','INTERNAL',%s,1,'k','read','why','LOW',%s,%s)",
          (w.tenant, second, s.run, s.step, uuid.uuid4(), s.read_cap, h(), h(), f"act2-{second}"))
    first = http.get(f"/v1/runs/{s.run}/actions", params={"limit": 1}, headers=w.headers).json()
    assert [a["id"] for a in first["items"]] == [str(s.action)] and first["next_cursor"]
    nxt = http.get(f"/v1/runs/{s.run}/actions", params={"limit": 1, "cursor": first["next_cursor"]}, headers=w.headers).json()
    assert [a["id"] for a in nxt["items"]] == [str(second)] and nxt["next_cursor"] is None


def test_the_context_inspector_returns_metadata_only(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    s = w.seed
    seeded = http.get(f"/v1/runs/{s.run}/context", headers=w.headers)
    assert seeded.status_code == 200, seeded.text
    schema_check("RunContext", seeded.json())
    (legacy,) = seeded.json()["envelopes"]  # the seed envelope has no section detail: nothing is invented for it
    assert legacy["composition"] == [] and legacy["budget"] is None and legacy["sanitization"] == {}
    assert legacy["model_calls"][0]["usage"]["input_tokens"] == {"value": None, "state": "UNKNOWN"}
    real = add_envelope(env, w, step=s.step)
    r = http.get(f"/v1/runs/{s.run}/context", headers=w.headers)
    body = r.json()
    schema_check("RunContext", body)
    assert r.headers["cache-control"] == "no-store"
    env_view = next(e for e in body["envelopes"] if e["envelope_id"] == str(real))
    example("api_047_context", {**body, "envelopes": [env_view]})
    assert [(c["kind"], c["item_count"], c["estimated_tokens"]) for c in env_view["composition"]] == [
        ("TRUSTED_INSTRUCTIONS", 3, 400), ("TASK_STATE", 1, 120), ("EVIDENCE", 2, 900)]
    assert env_view["fact_revisions"][0]["provenance_ref"] == "C1" and env_view["selected_capability_ids"] == [str(s.read_cap)]
    assert env_view["token_budget"] == 200000 and env_view["estimated_input_tokens"] == 1420
    assert env_view["input_tokens"] == {"value": 1420, "state": "ESTIMATED"}  # estimated, not yet reported by the provider
    assert env_view["budget"] == {"context_limit": 200000, "output_reserve": 8192, "safety_margin": 2000,
                                  "working_input_limit": 189808, "granted": {"evidence": 80000, "history": 10000}}
    assert env_view["sanitization"] == {"PERSON": 4, "EMAIL_ADDRESS": 2} and env_view["destination_class"] == "CONFIDENTIAL"
    assert env_view["estimator"] == "estimate-v1"
    assert {"dep_type": "ENTITY", "revision_no": 3} == {k: v for k, v in env_view["dependency_revisions"][0].items() if k != "dep_id"}
    kinds = {n["kind"]: n for n in env_view["notes"]}
    assert kinds["COMPACTION"] == {"kind": "COMPACTION", "code": "evidence_truncated",
                                   "detail": "shown 2 of 5; reason token_budget"}
    assert kinds["RETRIEVAL"]["code"] == "fts" and kinds["RETRIEVAL"]["detail"] == "result results; shown 2 of 5"
    assert "INVALIDATION" not in kinds
    call = env_view["model_calls"][0]
    assert call["outcome"] == "PROPOSAL" and call["reserved_tokens"] == 9612 and call["usage"]["latency_ms"] == 840
    assert call["usage"]["input_tokens"] == {"value": 1388, "state": "ACTUAL"}
    assert call["usage"]["output_tokens"] == {"value": None, "state": "UNKNOWN"}  # unknown is not zero
    assert call["usage"]["cost"] == {"amount": None, "currency": None, "state": "UNKNOWN"}
    assert "SECRET-QUERY-TEXT" not in r.text and "free text" not in r.text and s.marker not in r.text
    # a step filter, and an invalidated envelope
    bad = add_envelope(env, w, step=s.step2, invalidated=True)
    only = http.get(f"/v1/runs/{s.run}/context", params={"step_id": str(s.step2)}, headers=w.headers).json()
    schema_check("RunContext", only)
    assert only["step_id"] == str(s.step2) and [e["envelope_id"] for e in only["envelopes"]] == [str(bad)]
    inv = only["envelopes"][0]
    assert inv["invalidated_at"] and inv["invalidation_reason"] == "DEPENDENCY_CHANGED"
    assert inv["input_tokens"] == {"value": None, "state": "UNKNOWN"}
    assert {"kind": "INVALIDATION", "code": "DEPENDENCY_CHANGED", "detail": None} in inv["notes"]
    err(http.get(f"/v1/runs/{s.run}/context", params={"step_id": str(uuid.uuid4())}, headers=w.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/runs/{uuid.uuid4()}/context", headers=w.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/runs/{s.run}/context", params={"step_id": "x"}, headers=w.headers), 422, "VALIDATION_FAILED")


def test_run_artifacts_are_metadata_only(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    s = w.seed
    produced = uuid.uuid4()
    admin(env, "INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256, sensitivity,"
          " storage_ref, retention_class, state, created_by, source_run_id, original_name) VALUES"
          " (%s,%s,'REPORT','application/json',12,%s,'INTERNAL','pg:internal-ref','ret:artifact','ACTIVE',%s,%s,'r.json')",
          (w.tenant, produced, h(), w.principal, s.run))
    r = http.get(f"/v1/runs/{s.run}/artifacts", headers=w.headers)
    assert r.status_code == 200, r.text
    body = r.json()
    schema_check("Page_Artifact", body)
    example("api_048_run_artifacts", body)
    assert {a["id"] for a in body["items"]} == {str(produced), str(s.artifact)}  # the report and the run's input file
    assert s.marker not in r.text and "pg:" not in r.text and "storage_ref" not in r.text and "content" not in body["items"][0]
    first = http.get(f"/v1/runs/{s.run}/artifacts", params={"limit": 1}, headers=w.headers).json()
    assert len(first["items"]) == 1 and first["next_cursor"]
    err(http.get(f"/v1/runs/{uuid.uuid4()}/artifacts", headers=w.headers), 404, "NOT_FOUND")
    no_artifact = world(env, keys, perms=("run:read",))
    err(http.get(f"/v1/runs/{no_artifact.seed.run}/artifacts", headers=no_artifact.headers), 403, "FORBIDDEN")


def unknown_outcome(env, w) -> uuid.UUID:  # type: ignore[no-untyped-def]
    """The seed action, closed out the way the dispatch path leaves it: OUTCOME_UNKNOWN and no open request."""
    s = w.seed
    admin(env, "UPDATE action_proposals SET status = 'OUTCOME_UNKNOWN' WHERE id = %s", (s.action,))
    admin(env, "UPDATE reconciliations SET state = 'REJECTED', reject_reason_code = 'SEED', resolved_at = now()"
          " WHERE tenant_id = %s", (w.tenant,))
    return s.action  # type: ignore[no-any-return]


def reconcile_body(**over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"resolution": "VERIFY_NOW", "reason": "the verification read is due"}
    body.update(over)
    return body


def test_a_reconcile_request_is_queued_for_the_workflow(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys, perms=RECONCILE)
    s = w.seed
    url = f"/v1/actions/{s.action}/reconcile"
    err(http.post(url, json=reconcile_body(), headers={**w.headers, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json=reconcile_body(), headers={**w.headers, **idem(), "If-Match": '"1"'}), 409,
        "RECONCILIATION_NOT_ALLOWED")  # the seed action is awaiting approval: its outcome is not unknown
    unknown_outcome(env, w)
    err(http.post(url, json=reconcile_body(), headers={**w.headers, **idem(), "If-Match": '"7"'}), 412, "PRECONDITION_FAILED")
    err(http.post(url, json={"resolution": "FORCE_SUCCESS", "reason": "x"}, headers={**w.headers, **idem(), "If-Match": '"1"'}),
        422, "VALIDATION_FAILED")
    err(http.post(url, json=reconcile_body(reason=""), headers={**w.headers, **idem(), "If-Match": '"1"'}), 422,
        "VALIDATION_FAILED")
    err(http.post(url, json=reconcile_body(), headers={**w.headers, "If-Match": '"1"'}), 400, "IDEMPOTENCY_KEY_REQUIRED")
    key = idem()
    r = http.post(url, json=reconcile_body(), headers={**w.headers, **key, "If-Match": '"1"'})
    assert r.status_code == 202, r.text
    rec = r.json()
    schema_check("Reconciliation", rec)
    example("api_055_reconciliation", rec)
    assert rec["state"] == "PERSISTED" and rec["resolution"] == "VERIFY_NOW" and rec["resolution_basis"] is None
    assert rec["action_id"] == str(s.action)
    queued = admin(env, "SELECT kind, workflow_id, subject_type, subject_id, run_id, ref_id, state FROM outbox"
                   " WHERE tenant_id = %s AND kind = 'START_RECONCILIATION'", (w.tenant,))
    assert queued == [("START_RECONCILIATION", f"recon:{w.tenant}:{s.action}:2", "ACTION", s.action, s.run,
                       uuid.UUID(rec["id"]), "PENDING")]
    assert admin(env, "SELECT state, resolution, requested_by, request_no FROM reconciliations WHERE id = %s",
                 (rec["id"],)) == [("PERSISTED", "VERIFY_NOW", w.principal, 2)]
    replay = http.post(url, json=reconcile_body(), headers={**w.headers, **key, "If-Match": '"1"'})
    assert replay.status_code == 202 and replay.headers["idempotent-replayed"] == "true" and replay.json() == rec
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_RECONCILIATION'",
                 (w.tenant,)) == [(1,)]
    err(http.post(url, json=reconcile_body(reason="again"), headers={**w.headers, **idem(), "If-Match": '"1"'}), 409,
        "STATE_CONFLICT")  # a request for this action is still open
    assert admin(env, "SELECT decision, data ->> 'resolution', data ->> 'run_id' FROM audit_events WHERE tenant_id = %s"
                 " AND event_type = 'reconciliation.requested'", (w.tenant,)) == [("ALLOW", "VERIFY_NOW", str(s.run))]
    # the request never changes the action or sends a write
    assert admin(env, "SELECT status, revision FROM action_proposals WHERE id = %s", (s.action,)) == [("OUTCOME_UNKNOWN", 1)]


def test_an_attestation_needs_evidence_and_an_independent_actor(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys, perms=RECONCILE)
    s = w.seed
    unknown_outcome(env, w)
    url = f"/v1/actions/{s.action}/reconcile"
    hdr = {**w.headers, "If-Match": '"1"'}
    for resolution in ("CONFIRM_SUCCESS", "CONFIRM_NO_EFFECT"):
        err(http.post(url, json=reconcile_body(resolution=resolution), headers={**hdr, **idem()}), 409,
            "RECONCILIATION_NOT_ALLOWED")  # no evidence: an outcome cannot be forced
    foreign = world(env, keys)
    foreign_ref = [{"artifact_id": str(foreign.seed.artifact), "locator": None, "revision": None}]
    err(http.post(url, json=reconcile_body(resolution="CONFIRM_SUCCESS", evidence_refs=foreign_ref),
                  headers={**hdr, **idem()}), 422, "VALIDATION_FAILED")  # another workspace's artifact
    own = [{"artifact_id": str(s.artifact), "locator": "row 4", "revision": 1}]
    # the requester of the run cannot attest its outcome
    admin(env, "UPDATE runs SET requested_by = %s WHERE id = %s", (w.principal, s.run))
    err(http.post(url, json=reconcile_body(resolution="CONFIRM_SUCCESS", evidence_refs=own), headers={**hdr, **idem()}),
        403, "SELF_ATTESTATION_FORBIDDEN")
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_RECONCILIATION'",
                 (w.tenant,)) == [(0,)]
    admin(env, "UPDATE runs SET requested_by = %s WHERE id = %s", (s.maker, s.run))
    ok = http.post(url, json=reconcile_body(resolution="CONFIRM_SUCCESS", evidence_refs=own), headers={**hdr, **idem()})
    assert ok.status_code == 202, ok.text
    assert ok.json()["resolution"] == "CONFIRM_SUCCESS" and ok.json()["resolution_basis"] is None  # set only by the worker
    stored = admin(env, "SELECT evidence_refs FROM reconciliations WHERE id = %s", (ok.json()["id"],))[0][0]
    assert stored == own


def test_reconcile_is_default_deny_scoped_and_needs_csrf(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    reader = world(env, keys, perms=("run:read",))
    unknown_outcome(env, reader)
    url = f"/v1/actions/{reader.seed.action}/reconcile"
    err(http.post(url, json=reconcile_body(), headers={**reader.headers, **idem(), "If-Match": '"1"'}), 403, "FORBIDDEN")
    assert admin(env, "SELECT decision FROM audit_events WHERE tenant_id = %s AND event_type ="
                 " 'reconciliation.requested.denied'", (reader.tenant,)) == [("DENY",)]
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_RECONCILIATION'",
                 (reader.tenant,)) == [(0,)]
    w = world(env, keys, perms=RECONCILE)
    unknown_outcome(env, w)
    other = world(env, keys, perms=RECONCILE)
    err(http.post(f"/v1/actions/{w.seed.action}/reconcile", json=reconcile_body(),
                  headers={**other.headers, **idem(), "If-Match": '"1"'}), 404, "NOT_FOUND")  # another workspace's action
    err(http.get(f"/v1/runs/{w.seed.run}/actions", headers=other.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/runs/{w.seed.run}/context", headers=other.headers), 404, "NOT_FOUND")
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    url = f"/v1/actions/{w.seed.action}/reconcile"
    err(http.post(url, json=reconcile_body(), headers={**cookie, **idem(), "If-Match": '"1"'}), 403, "CSRF_FAILED")
    ok = http.post(url, json=reconcile_body(), headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN, "If-Match": '"1"'})
    assert ok.status_code == 202, ok.text
    err(http.get(f"/v1/runs/{w.seed.run}/actions"), 401, "AUTH_REQUIRED")

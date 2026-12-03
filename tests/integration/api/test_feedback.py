"""API-080, API-081, API-082: feedback submit, list and review (DATA-T51, RF-09.x).

Free text fails closed: a recognizable identifier or secret is refused, never stored and never echoed. A
different principal reviews, and only accepted feedback is sanitized.
"""

import uuid

import psycopg
from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie
from dbseed import ins
from identity_keys import ISSUER

from relayforge.api.auth.router import CSRF_HEADER

WRITE = ("feedback:write", "feedback:read", "run:read")
REVIEW = ("feedback:review", "feedback:read")


def world(env, keys, perms=WRITE):  # type: ignore[no-untyped-def]
    return make_world(env, keys, perms=perms, label="f")


def reviewer(env, keys, w, perms=REVIEW):  # type: ignore[no-untyped-def]
    """A second ACTIVE principal of the same workspace holding the review permission."""
    pid, subject = uuid.uuid4(), f"sub-{uuid.uuid4().hex}"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "principals", tenant_id=w.tenant, id=pid, issuer=ISSUER, subject=subject, kind="HUMAN", status="ACTIVE")
        ins(c, "memberships", tenant_id=w.tenant, id=uuid.uuid4(), principal_id=pid, role_key="reviewer", status="ACTIVE",
            granted_by=w.seed.checker)
        for perm in perms:
            ins(c, "grants", tenant_id=w.tenant, id=uuid.uuid4(), principal_id=pid, permission=perm,
                resource_type="feedback", status="ACTIVE", granted_by=w.seed.checker)
        c.commit()
    return {"Authorization": f"Bearer {keys.token(sub=subject)}"}


def submit(http, w, **over):  # type: ignore[no-untyped-def]
    body = {"kind": "INCORRECT_RESULT", "annotation": "The plan matched 41 of 43 rows and skipped two rounding cases."}
    body.update(over)
    return http.post("/v1/feedback", json=body, headers={**w.headers, **idem()})


def test_feedback_is_submitted_pending_and_unsanitized(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    s = w.seed
    key = idem()
    body = {"kind": "PLAN", "annotation": "Step 3 used orders.update where a read was enough.", "action_id": str(s.action)}
    r = http.post("/v1/feedback", json=body, headers={**w.headers, **key})
    assert r.status_code == 201, r.text
    fb = r.json()
    schema_check("Feedback", fb)
    example("api_080_feedback", fb)
    assert fb["review_state"] == "PENDING" and fb["sanitized"] is False and fb["reviewed_by"] is None
    assert fb["run_id"] == str(s.run) and fb["action_id"] == str(s.action)  # the run follows from the action
    assert fb["submitted_by"] == str(w.principal) and fb["revision"] == 1 and r.headers["etag"] == '"1"'
    replay = http.post("/v1/feedback", json=body, headers={**w.headers, **key})
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true" and replay.json() == fb
    assert admin(env, "SELECT count(*) FROM feedback WHERE tenant_id = %s AND submitted_by = %s", (w.tenant, w.principal)) == [(1,)]
    audit = admin(env, "SELECT data::text FROM audit_events WHERE tenant_id = %s AND event_type = 'feedback.submitted'",
                  (w.tenant,))
    assert "orders.update" not in audit[0][0]  # the audit row holds the length, never the text
    assert submit(http, w, run_id=str(s.run)).status_code == 201
    err(submit(http, w, run_id=str(uuid.uuid4())), 422, "VALIDATION_FAILED")
    err(submit(http, w, action_id=str(uuid.uuid4())), 422, "VALIDATION_FAILED")
    err(submit(http, w, action_id=str(s.action), run_id=str(uuid.uuid4())), 422, "VALIDATION_FAILED")
    err(submit(http, w, kind="RANT"), 422, "VALIDATION_FAILED")
    err(submit(http, w, annotation=""), 422, "VALIDATION_FAILED")
    err(submit(http, w, annotation="x" * 4001), 422, "VALIDATION_FAILED")
    err(submit(http, w, tenant_id=str(w.tenant)), 422, "VALIDATION_FAILED")
    err(http.post("/v1/feedback", json=body, headers=w.headers), 400, "IDEMPOTENCY_KEY_REQUIRED")


def test_text_with_an_identifier_or_a_secret_is_refused_and_never_stored(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    cases = {
        "EMAIL_ADDRESS": "Customer jane.doe@example.com was charged twice.",
        "CREDIT_CARD": "The card 4111 1111 1111 1111 was declined.",
        "API_KEY": "Used sk-live-abcdefghijklmnop1234 for the call.",
        "SECRET_ASSIGNMENT": "The log shows password = hunter2 in clear.",
    }
    before = admin(env, "SELECT count(*) FROM feedback WHERE tenant_id = %s", (w.tenant,))
    for category, text in cases.items():
        r = submit(http, w, annotation=text)
        body = err(r, 403, "PRIVACY_BLOCKED")
        assert category in body["details"]["categories"]
        assert text not in r.text and "jane.doe" not in r.text and "hunter2" not in r.text  # never echoed
    assert admin(env, "SELECT count(*) FROM feedback WHERE tenant_id = %s", (w.tenant,)) == before
    blocked = admin(env, "SELECT decision, reason_code, data::text FROM audit_events WHERE tenant_id = %s"
                    " AND event_type = 'feedback.submitted.blocked'", (w.tenant,))
    assert len(blocked) == 4 and {b[:2] for b in blocked} == {("DENY", "PRIVACY_BLOCKED")}
    assert all("jane.doe" not in b[2] and "hunter2" not in b[2] and "sk-live" not in b[2] for b in blocked)


def test_a_different_principal_reviews_feedback(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys, perms=WRITE + ("feedback:review",))
    other = reviewer(env, keys, w)
    fb = submit(http, w).json()
    url = f"/v1/feedback/{fb['id']}/review"
    accept = {"decision": "ACCEPT", "reason": "reads as a real defect"}
    err(http.post(url, json=accept, headers={**other, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json=accept, headers={**other, **idem(), "If-Match": '"5"'}), 412, "PRECONDITION_FAILED")
    err(http.post(url, json=accept, headers={**w.headers, **idem(), "If-Match": '"1"'}), 403, "SELF_APPROVAL_FORBIDDEN")
    err(http.post(url, json={"decision": "MAYBE", "reason": "x"}, headers={**other, **idem(), "If-Match": '"1"'}), 422,
        "VALIDATION_FAILED")
    err(http.post(url, json={"decision": "REJECT", "reason": "x", "sanitized_annotation": "clean"},
                  headers={**other, **idem(), "If-Match": '"1"'}), 422, "VALIDATION_FAILED")
    blocked = {**accept, "sanitized_annotation": "Mail jane.doe@example.com for the case."}
    err(http.post(url, json=blocked, headers={**other, **idem(), "If-Match": '"1"'}), 403, "PRIVACY_BLOCKED")
    key = idem()
    clean = {**accept, "sanitized_annotation": "The plan matched 41 of 43 rows."}
    ok = http.post(url, json=clean, headers={**other, **key, "If-Match": '"1"'})
    assert ok.status_code == 200, ok.text
    done = ok.json()
    schema_check("Feedback", done)
    example("api_082_reviewed_feedback", done)
    assert done["review_state"] == "ACCEPTED" and done["sanitized"] is True and done["revision"] == 2
    assert done["annotation"] == "The plan matched 41 of 43 rows." and done["reviewed_by"] and done["reviewed_at"]
    assert ok.headers["etag"] == '"2"'
    assert http.post(url, json=clean, headers={**other, **key, "If-Match": '"1"'}).headers["idempotent-replayed"] == "true"
    err(http.post(url, json=accept, headers={**other, **idem(), "If-Match": '"2"'}), 409, "STATE_CONFLICT")
    assert admin(env, "SELECT data ->> 'reason', data ->> 'replaced_text' FROM audit_events WHERE tenant_id = %s AND"
                 " event_type = 'feedback.reviewed'", (w.tenant,)) == [("reads as a real defect", "true")]
    # a rejection is final and the text stays unsanitized
    second = submit(http, w).json()
    rej = http.post(f"/v1/feedback/{second['id']}/review", json={"decision": "REJECT", "reason": "not actionable"},
                    headers={**other, **idem(), "If-Match": '"1"'})
    assert rej.status_code == 200 and rej.json()["review_state"] == "REJECTED" and rej.json()["sanitized"] is False
    err(http.post(f"/v1/feedback/{uuid.uuid4()}/review", json=accept, headers={**other, **idem(), "If-Match": '"1"'}), 404,
        "NOT_FOUND")
    # accepted feedback is the only kind marked sanitized
    assert admin(env, "SELECT review_state, sanitized FROM feedback WHERE id = %s", (second["id"],)) == [("REJECTED", False)]


def test_feedback_lists_filter_and_page(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys, perms=WRITE)
    other = reviewer(env, keys, w)
    made = [submit(http, w, annotation=f"Case number {i} was wrong.").json()["id"] for i in range(3)]
    http.post(f"/v1/feedback/{made[0]}/review", json={"decision": "REJECT", "reason": "dup"},
              headers={**other, **idem(), "If-Match": '"1"'})
    page = http.get("/v1/feedback", params={"limit": 2}, headers=w.headers).json()
    schema_check("Page_Feedback", page)
    assert [f["id"] for f in page["items"]] == made[::-1][:2] and page["next_cursor"]
    nxt = http.get("/v1/feedback", params={"limit": 2, "cursor": page["next_cursor"]}, headers=w.headers).json()
    assert [f["id"] for f in nxt["items"]][:1] == [made[0]]  # the seeded row of the world follows

    def mine(state):  # type: ignore[no-untyped-def]
        items = http.get("/v1/feedback", params={"review_state": state}, headers=w.headers).json()["items"]
        return {f["id"] for f in items if f["submitted_by"] == str(w.principal)}

    assert mine("PENDING") == {made[1], made[2]} and mine("REJECTED") == {made[0]} and mine("ACCEPTED") == set()
    err(http.get("/v1/feedback", params={"review_state": "OPEN"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get("/v1/feedback", params={"cursor": "e30"}, headers=w.headers), 400, "CURSOR_INVALID")


def test_feedback_is_default_deny_isolated_and_csrf_protected(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    reader = world(env, keys, perms=("feedback:read",))
    err(submit(http, reader), 403, "FORBIDDEN")
    assert admin(env, "SELECT decision FROM audit_events WHERE tenant_id = %s AND event_type = 'feedback.submitted.denied'",
                 (reader.tenant,)) == [("DENY",)]
    err(http.get("/v1/feedback", headers=world(env, keys, perms=("run:read",)).headers), 403, "FORBIDDEN")
    w = world(env, keys)
    fb = submit(http, w).json()
    other = world(env, keys, perms=WRITE + ("feedback:review",))
    err(http.post(f"/v1/feedback/{fb['id']}/review", json={"decision": "ACCEPT", "reason": "x"},
                  headers={**other.headers, **idem(), "If-Match": '"1"'}), 404, "NOT_FOUND")
    assert fb["id"] not in str(http.get("/v1/feedback", headers=other.headers).json())
    err(http.get("/v1/feedback"), 401, "AUTH_REQUIRED")
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    body = {"kind": "OTHER", "annotation": "A note from the console."}
    err(http.post("/v1/feedback", json=body, headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    assert http.post("/v1/feedback", json=body, headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN}
                     ).status_code == 201

"""API-050..053 end to end: maker and checker are two principals provisioned through the #38 entry point. The
decision commits one transition (STM-P-02), the maker can not decide, stale input is refused with the contract's
codes, every mutation is audited, and a cookie session needs the CSRF token (SEC-04)."""
import threading
import uuid

import pytest
from api_helpers import ORIGIN, admin, err, idem, schema_check, session_cookie
from gov_world import approval_row, governance_world

from relayforge.api.auth.router import CSRF_HEADER

pytestmark = pytest.mark.requires_db


@pytest.fixture()
def gw(env, keys):  # type: ignore[no-untyped-def]
    return governance_world(env, keys, extra={"checker": ("approval:revoke",)})


def decision(gw, hash_hex: str, *, approve: bool = True, reason: str = "reviewed the evidence"):  # type: ignore[no-untyped-def]
    return {"decision": "APPROVE" if approve else "REJECT", "action_hash": hash_hex, "reason": reason}


def current_etag(http, headers, approval_id: str) -> str:  # type: ignore[no-untyped-def]
    r = http.get(f"/v1/approvals/{approval_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.headers["ETag"]  # type: ignore[no-any-return]


def test_the_checker_reads_the_approval_review_and_the_read_is_audited(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    approval = str(gw.approval)
    listed = http.get("/v1/approvals", headers=gw.checker.headers, params={"status": "PENDING"})
    assert listed.status_code == 200
    schema_check("Page_ApprovalView", listed.json())
    assert approval in [i["id"] for i in listed.json()["items"]]
    r = http.get(f"/v1/approvals/{approval}", headers=gw.checker.headers)
    assert r.status_code == 200 and r.headers["ETag"] == '"1"'
    body = r.json()
    schema_check("ApprovalView", body)
    assert body["status"] == body["effective_status"] == "PENDING" and body["stale_reason"] is None
    assert body["action_hash"] == gw.scenario.expected.action_hash.hex()
    assert body["maker"]["id"] == str(gw.maker.id) and body["decisions"] == []
    assert body["review"]["destination"] == "ticket-service" and body["review"]["risk_class"] == "HIGH"
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'approval.review_viewed'",
                 (gw.tenant,)) == [(1,)]


def test_a_principal_without_approval_read_gets_403_and_a_denied_audit_row(http, gw, env, keys) -> None:  # type: ignore[no-untyped-def]
    from api_helpers import make_world  # noqa: PLC0415

    stranger = make_world(env, keys)  # another workspace, no approval grants
    err(http.get("/v1/approvals", headers=stranger.headers), 403, "FORBIDDEN")
    err(http.get(f"/v1/approvals/{gw.approval}", headers=stranger.headers), 403, "FORBIDDEN")
    err(http.get(f"/v1/approvals/{uuid.uuid4()}", headers=gw.checker.headers), 404, "NOT_FOUND")
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'approval.review_viewed.denied'",
                 (stranger.tenant,)) == [(1,)]


def test_the_checker_approves_once_and_the_decision_is_recorded_signalled_and_replayable(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    approval, hash_hex = str(gw.approval), gw.scenario.expected.action_hash.hex()
    key = idem()
    url = f"/v1/approvals/{approval}/decision"
    ok = http.post(url, json=decision(gw, hash_hex), headers={**gw.checker.headers, **key, "If-Match": '"1"'})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    schema_check("ApprovalView", body)
    assert body["status"] == "APPROVED" and body["revision"] == 2 and ok.headers["ETag"] == '"2"'
    assert [d["decision"] for d in body["decisions"]] == ["APPROVE"]
    assert body["decisions"][0]["actor"]["id"] == str(gw.checker.id) and body["decisions"][0]["reason"] == "reviewed the evidence"
    assert approval_row(env, gw.approval) == ("APPROVED", 2)
    assert admin(env, "SELECT actor_principal_id, maker_principal_id, bound_action_hash FROM approval_decisions"
                      " WHERE approval_id = %s", (gw.approval,)) == [(gw.checker.id, gw.maker.id, gw.scenario.expected.action_hash)]
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'approval.approved'",
                 (gw.tenant,)) == [(1,)]
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'SIGNAL_APPROVAL_DECISION' AND run_id = %s",
                 (gw.tenant, gw.scenario.run)) == [(1,)]  # the run workflow is woken by the relay
    replay = http.post(url, json=decision(gw, hash_hex), headers={**gw.checker.headers, **key, "If-Match": '"1"'})
    assert replay.status_code == 200 and replay.headers["Idempotent-Replayed"] == "true" and replay.json() == body
    assert approval_row(env, gw.approval) == ("APPROVED", 2)  # the replay changed nothing
    assert admin(env, "SELECT count(*) FROM approval_decisions WHERE approval_id = %s", (gw.approval,)) == [(1,)]
    err(http.post(url, json=decision(gw, hash_hex, reason="different"), headers={**gw.checker.headers, **key,
                                                                                "If-Match": '"1"'}), 409, "IDEMPOTENCY_KEY_REUSED")
    # a second decision on the decided approval is refused, with the current revision
    err(http.post(url, json=decision(gw, hash_hex), headers={**gw.checker.headers, **idem(), "If-Match": '"2"'}),
        409, "APPROVAL_NOT_PENDING")


def test_the_maker_can_not_decide_even_when_holding_the_permission(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    gw = governance_world(env, keys, extra={"maker": ("approval:decide",)})
    approval, hash_hex = str(gw.approval), gw.scenario.expected.action_hash.hex()
    err(http.post(f"/v1/approvals/{approval}/decision", json=decision(gw, hash_hex),
                  headers={**gw.maker.headers, **idem(), "If-Match": '"1"'}), 403, "SELF_APPROVAL_FORBIDDEN")
    assert approval_row(env, gw.approval) == ("PENDING", 1)
    assert admin(env, "SELECT count(*) FROM approval_decisions WHERE approval_id = %s", (gw.approval,)) == [(0,)]
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'approval.decision_refused'"
                      " AND reason_code = 'SELF_APPROVAL_FORBIDDEN'", (gw.tenant,)) == [(1,)]


def test_the_maker_without_the_permission_is_denied_and_audited(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    err(http.post(f"/v1/approvals/{gw.approval}/decision", json=decision(gw, gw.scenario.expected.action_hash.hex()),
                  headers={**gw.maker.headers, **idem(), "If-Match": '"1"'}), 403, "FORBIDDEN")
    assert approval_row(env, gw.approval) == ("PENDING", 1)
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'approval.decision_accepted.denied'",
                 (gw.tenant,)) == [(1,)]


def test_stale_inputs_are_refused_with_the_contract_codes_and_change_nothing(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    approval, hash_hex = str(gw.approval), gw.scenario.expected.action_hash.hex()
    url = f"/v1/approvals/{approval}/decision"
    base = {**gw.checker.headers}
    err(http.post(url, json=decision(gw, hash_hex), headers={**base, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json=decision(gw, hash_hex), headers={**base, **idem(), "If-Match": "1"}), 400, "BAD_REQUEST")
    err(http.post(url, json=decision(gw, hash_hex), headers={**base, **idem(), "If-Match": '"7"'}), 412, "PRECONDITION_FAILED")
    err(http.post(url, json=decision(gw, "0" * 64), headers={**base, **idem(), "If-Match": '"1"'}), 409, "APPROVAL_HASH_MISMATCH")
    err(http.post(url, json={"decision": "MAYBE", "action_hash": hash_hex, "reason": "x"},
                  headers={**base, **idem(), "If-Match": '"1"'}), 422, "VALIDATION_FAILED")
    err(http.post(url, json=decision(gw, hash_hex, approve=False, reason=""), headers={**base, **idem(), "If-Match": '"1"'}),
        422, "VALIDATION_FAILED")
    err(http.post(f"/v1/approvals/{uuid.uuid4()}/decision", json=decision(gw, hash_hex),
                  headers={**base, **idem(), "If-Match": '"1"'}), 404, "NOT_FOUND")
    assert approval_row(env, gw.approval) == ("PENDING", 1)


def test_a_dependency_change_after_the_request_makes_the_decision_stale_and_revokes_the_approval(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    admin(env, "UPDATE dependency_versions SET revocation_epoch = revocation_epoch + 1 WHERE tenant_id = %s AND dep_id = %s",
          (gw.tenant, gw.seed.policy))
    view = http.get(f"/v1/approvals/{gw.approval}", headers=gw.checker.headers).json()
    assert view["status"] == "PENDING" and view["effective_status"] == "REVOKED" and view["stale_reason"] == "DEPENDENCY_CHANGED"
    err(http.post(f"/v1/approvals/{gw.approval}/decision", json=decision(gw, gw.scenario.expected.action_hash.hex()),
                  headers={**gw.checker.headers, **idem(), "If-Match": '"1"'}), 409, "APPROVAL_STALE")
    assert approval_row(env, gw.approval)[0] == "REVOKED"  # the stale decision revoked it, it is never approved


def test_a_reject_needs_a_reason_and_ends_the_approval(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    r = http.post(f"/v1/approvals/{gw.approval}/decision", json=decision(gw, gw.scenario.expected.action_hash.hex(),
                                                                          approve=False, reason="amount is wrong"),
                  headers={**gw.checker.headers, **idem(), "If-Match": '"1"'})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'approval.rejected'",
                 (gw.tenant,)) == [(1,)]


def test_concurrent_decisions_yield_one_valid_transition(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    url = f"/v1/approvals/{gw.approval}/decision"
    hash_hex = gw.scenario.expected.action_hash.hex()
    statuses: list[int] = []
    barrier = threading.Barrier(4)

    def attempt() -> None:
        import httpx  # noqa: PLC0415

        barrier.wait()
        with httpx.Client(base_url=str(http.base_url), timeout=30) as client:
            statuses.append(client.post(url, json=decision(gw, hash_hex), headers={**gw.checker.headers, **idem(),
                                                                                  "If-Match": '"1"'}).status_code)

    threads = [threading.Thread(target=attempt) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(statuses).count(200) == 1 and set(statuses) <= {200, 409, 412}, statuses
    assert admin(env, "SELECT count(*) FROM approval_decisions WHERE approval_id = %s AND decision = 'APPROVE'",
                 (gw.approval,)) == [(1,)]
    assert approval_row(env, gw.approval) == ("APPROVED", 2)


def test_revoke_ends_a_live_approval_with_if_match_and_a_reason(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    url = f"/v1/approvals/{gw.approval}/revoke"
    err(http.post(url, json={"reason": "no longer wanted"}, headers={**gw.maker.headers, **idem(), "If-Match": '"1"'}),
        403, "FORBIDDEN")  # the maker role has no approval:revoke
    err(http.post(url, json={"reason": "no longer wanted"}, headers={**gw.checker.headers, **idem(), "If-Match": '"5"'}),
        412, "PRECONDITION_FAILED")
    ok = http.post(url, json={"reason": "no longer wanted"}, headers={**gw.checker.headers, **idem(), "If-Match": '"1"'})
    assert ok.status_code == 200 and ok.json()["status"] == "REVOKED"
    schema_check("ApprovalView", ok.json())
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'approval.revoked'",
                 (gw.tenant,)) == [(1,)]
    err(http.post(url, json={"reason": "again"}, headers={**gw.checker.headers, **idem(), "If-Match": '"2"'}),
        409, "APPROVAL_NOT_PENDING")
    err(http.post(f"/v1/approvals/{gw.approval}/decision", json=decision(gw, gw.scenario.expected.action_hash.hex()),
                  headers={**gw.checker.headers, **idem(), "If-Match": '"2"'}), 409, "APPROVAL_NOT_PENDING")


def test_a_cookie_session_needs_the_csrf_token_and_a_same_origin_request(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    cookie, csrf = session_cookie(env, gw.tenant, gw.checker.id)
    url = f"/v1/approvals/{gw.approval}/decision"
    body = decision(gw, gw.scenario.expected.action_hash.hex())
    headers = {**cookie, "If-Match": '"1"'}
    assert http.get("/v1/approvals", headers=cookie).status_code == 200
    err(http.post(url, json=body, headers={**headers, **idem()}), 403, "CSRF_FAILED")
    err(http.post(url, json=body, headers={**headers, **idem(), CSRF_HEADER: csrf}), 403, "CSRF_FAILED")
    err(http.post(url, json=body, headers={**headers, **idem(), CSRF_HEADER: csrf, "Origin": "https://evil.test"}), 403, "CSRF_FAILED")
    assert approval_row(env, gw.approval) == ("PENDING", 1)
    ok = http.post(url, json=body, headers={**headers, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN})
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"

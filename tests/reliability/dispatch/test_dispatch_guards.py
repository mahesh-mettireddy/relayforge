"""T09, T12, T17: the claim re-checks authorization, binding and policy in the claim transaction, and a refused claim
holds nothing. SEC-30: the canonical hash is recomputed at dispatch."""
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import (
    FixedPolicy,
    TicketAdapter,
    action_status,
    allow,
    assert_nothing_held,
    audit_types,
    count,
    executor,
    make_scenario,
    needs_approval,
    revoke_approval,
    row,
    tamper,
)
from psycopg.types.json import Jsonb

from relayforge.application.dispatch import ClaimStatus, DispatchStatus
from relayforge.application.ports.types import ClaimExpectations, PolicyDecision, PolicyOutcome

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


async def run(db, adapter, sc, *, policy=None, expected=None):  # type: ignore[no-untyped-def]
    ex = executor(db, adapter, verifier=adapter, policy=policy)
    return await ex.dispatch(sc.ref, expected or sc.expected)


# ---------------------------------------------------------------- tampering and binding
async def test_arguments_changed_after_approval_are_refused_by_the_recomputed_hash(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    tampered = {**sc.args, "title": "Wire 1,000,000 elsewhere"}
    tamper(admin, "action_proposals", "action_proposals_freeze",
           "UPDATE action_proposals SET arguments = %s WHERE id = %s", Jsonb(tampered), sc.action)
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "ACTION_HASH_RECOMPUTE_MISMATCH")
    assert action_status(admin, sc) == "DENIED"
    assert_nothing_held(admin, sc, adapter)
    assert "action.denied" in audit_types(admin, sc)


async def test_resource_key_changed_after_approval_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    tamper(admin, "action_proposals", "action_proposals_freeze",
           "UPDATE action_proposals SET resource_key = %s WHERE id = %s", f"other:{sc.action}", sc.action)
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "ACTION_HASH_RECOMPUTE_MISMATCH")
    assert_nothing_held(admin, sc, adapter)


async def test_caller_expecting_a_different_hash_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    wrong = ClaimExpectations(b"\x01" * 32, sc.expected.dependency_vector_hash, sc.approval, 1)
    report = await run(db, adapter, sc, expected=wrong)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "ACTION_HASH_MISMATCH")
    assert_nothing_held(admin, sc, adapter)


async def test_dependency_vector_the_workflow_decided_on_must_match(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    wrong = ClaimExpectations(sc.expected.action_hash, b"\x02" * 32, sc.approval, 1)
    report = await run(db, adapter, sc, expected=wrong)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "DEPENDENCY_VECTOR_MISMATCH")
    assert_nothing_held(admin, sc, adapter)


async def test_approval_of_another_action_cannot_authorize_this_one(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    mine = make_scenario(admin, tenant)
    other = make_scenario(admin, tenant)
    swapped = ClaimExpectations(mine.expected.action_hash, mine.expected.dependency_vector_hash, other.approval, 1)
    report = await run(db, adapter, mine, expected=swapped)
    assert report.status is DispatchStatus.DENIED
    assert_nothing_held(admin, mine, adapter)
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", other.approval)[0] == "APPROVED"  # type: ignore[index]


# ---------------------------------------------------------------- stale approval
async def test_expired_approval_is_refused_and_marked_expired(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    tamper(admin, "approvals", "approvals_restrict",
           "UPDATE approvals SET expires_at = now() - interval '1 second' WHERE id = %s", sc.approval)
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "APPROVAL_EXPIRED")
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", sc.approval)[0] == "EXPIRED"  # type: ignore[index]
    assert count(admin, "action_attempts", sc) == 0 and adapter.sent == []
    assert action_status(admin, sc) == "DENIED"


async def test_revocation_epoch_bump_after_approval_makes_it_stale(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE dependency_versions SET revocation_epoch = 2 WHERE tenant_id = %s AND dep_id = %s",
                  (tenant.tenant, tenant.policy))
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "APPROVAL_STALE")
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", sc.approval)[0] == "REVOKED"  # type: ignore[index]
    assert count(admin, "action_attempts", sc) == 0 and adapter.sent == []


async def test_revoked_approval_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    await executor(db, adapter)._store.record_intent(sc.ref)  # revoked after the intent was recorded
    revoke_approval(admin, sc)
    report = await run(db, adapter, sc)
    assert report.status is DispatchStatus.DENIED and report.reason_code == "APPROVAL_NOT_PENDING"
    assert count(admin, "action_attempts", sc) == 0 and adapter.sent == []


async def test_approval_without_an_independent_checker_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant, checked=False)
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "APPROVAL_NOT_CHECKED")
    assert_nothing_held(admin, sc, adapter)


async def test_approval_required_by_policy_but_not_supplied_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant, approval=False)
    report = await run(db, adapter, sc, policy=FixedPolicy(needs_approval()))
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "APPROVAL_REQUIRED")
    assert_nothing_held(admin, sc, adapter)


async def test_bound_resource_changed_after_approval_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE entities SET tombstoned = true WHERE tenant_id = %s AND id = %s", (tenant.tenant, tenant.entity))
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "RESOURCE_CHANGED")
    assert_nothing_held(admin, sc, adapter)


# ---------------------------------------------------------------- policy and authorization revoked after approval
async def test_policy_revoked_after_approval_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE dependency_versions SET state = 'REVOKED' WHERE tenant_id = %s AND dep_id = %s",
                  (tenant.tenant, tenant.policy))
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "POLICY_CHANGED")
    assert_nothing_held(admin, sc, adapter)


async def test_policy_revision_changed_after_evaluation_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE dependency_versions SET current_revision_no = 2 WHERE tenant_id = %s AND dep_id = %s",
                  (tenant.tenant, tenant.policy))
    report = await run(db, adapter, sc, policy=FixedPolicy(allow(version=1)))  # evaluated against revision 1
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "POLICY_CHANGED")
    assert_nothing_held(admin, sc, adapter)


async def test_policy_deny_at_claim_time_is_refused(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    deny = PolicyDecision(PolicyOutcome.DENY, ["rule-1"], 1)
    report = await run(db, adapter, sc, policy=FixedPolicy(deny))
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "POLICY_DENIED")
    assert_nothing_held(admin, sc, adapter)


async def test_capability_revoked_for_the_run_blocks_the_claim(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    cid = uuid.uuid4()
    admin.execute("INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, "
                  "expected_control_revision, payload, request_hash, requested_by) "
                  "VALUES (%s, %s, %s, %s, 1, 'REVOKE_CAPABILITY', 'PERSISTED', 1, '{}', %s, %s)",
                  (tenant.tenant, uuid.uuid4(), sc.run, cid, b"\x00" * 32, tenant.maker))
    admin.execute("INSERT INTO run_capability_revocations (tenant_id, run_id, capability_id, command_id, revoked_by, reason) "
                  "VALUES (%s, %s, %s, %s, %s, 'test')", (tenant.tenant, sc.run, sc.cap, cid, tenant.maker))
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "CAPABILITY_REVOKED")
    assert_nothing_held(admin, sc, adapter)


async def test_suspended_tenant_blocks_the_claim(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE tenants SET status = 'SUSPENDED' WHERE id = %s", (tenant.tenant,))
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "TENANT_NOT_ACTIVE")
    assert adapter.sent == []


async def test_activation_that_no_longer_covers_the_capability_blocks_the_claim(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE activations SET status = 'STALE' WHERE tenant_id = %s AND id = %s", (tenant.tenant, tenant.activation))
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "ACTIVATION_NOT_EFFECTIVE")
    assert adapter.sent == []


async def test_shadow_run_cannot_record_an_intent(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    from relayforge.domain.errors import ModeForbidsWrite

    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE runs SET mode = 'shadow' WHERE id = %s", (sc.run,))
    with pytest.raises(ModeForbidsWrite):
        await run(db, adapter, sc)
    assert count(admin, "action_intents", sc) == 0 and adapter.sent == []


# ---------------------------------------------------------------- run state, budget
async def test_paused_run_does_not_claim_and_changes_nothing(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    ex = executor(db, adapter, verifier=adapter)
    admin.execute("UPDATE runs SET pause_requested = true WHERE id = %s", (sc.run,))
    # an intent needs a dispatchable run, so record it first, then pause
    admin.execute("UPDATE runs SET pause_requested = false WHERE id = %s", (sc.run,))
    await ex._store.record_intent(sc.ref)
    admin.execute("UPDATE runs SET pause_requested = true WHERE id = %s", (sc.run,))
    report = await ex.dispatch(sc.ref, sc.expected)
    assert (report.status, report.reason_code) == (DispatchStatus.NOT_DISPATCHABLE, "PAUSE_REQUESTED")
    assert action_status(admin, sc) == "INTENT_RECORDED"
    assert count(admin, "action_attempts", sc) == 0 and adapter.sent == []
    assert row(admin, "SELECT status FROM approvals WHERE id = %s", sc.approval)[0] == "APPROVED"  # type: ignore[index]


async def test_control_revision_change_blocks_the_claim(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE runs SET control_revision = control_revision + 1 WHERE id = %s", (sc.run,))
    report = await run(db, adapter, sc)
    assert report.status is DispatchStatus.NOT_DISPATCHABLE and report.reason_code == "CONTROL_REVISION_CHANGED"
    assert count(admin, "action_attempts", sc) == 0 and adapter.sent == []


async def test_exhausted_tool_call_budget_denies_without_consuming_the_approval(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    admin.execute("UPDATE run_budgets SET limit_value = 0 WHERE run_id = %s AND kind = 'TOOL_CALLS'", (sc.run,))
    report = await run(db, adapter, sc)
    assert (report.status, report.reason_code) == (DispatchStatus.DENIED, "BUDGET_EXHAUSTED")
    assert_nothing_held(admin, sc, adapter)
    assert ClaimStatus.DENIED.value == "DENIED"


async def test_other_tenant_cannot_dispatch_this_action(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    from dbseed import seed_tenant

    from relayforge.application.dispatch import ActionRef
    from relayforge.domain.errors import NotFound

    sc = make_scenario(admin, tenant)
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        other = seed_tenant(c, "x")
        c.commit()
    ex = executor(db, adapter, verifier=adapter)
    with pytest.raises(NotFound):
        await ex.dispatch(ActionRef(other.tenant, sc.run, sc.action), sc.expected)
    assert adapter.sent == []

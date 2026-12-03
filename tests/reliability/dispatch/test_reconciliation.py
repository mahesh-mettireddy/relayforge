"""TASK-35, T12: lookup, quarantine and attestation rules (REC-02, REC-03, REC-04, A2-18, D-A23)."""
import os
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dsp_support import (
    FaultyAdapter,
    Scenario,
    TicketAdapter,
    action_status,
    audit_types,
    executor,
    make_scenario,
    reservation,
    row,
)
from psycopg.types.json import Jsonb

from relayforge.application.dispatch import DispatchStatus
from relayforge.infrastructure.dispatch.recovery import enter_recovery_mode

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest.fixture()
def adapter(tickets: SimpleNamespace) -> TicketAdapter:
    return TicketAdapter(tickets.base, tickets.read, tickets.write)


async def unknown_action(db, admin, tenant, adapter, **kw) -> Scenario:  # type: ignore[no-untyped-def]
    """An action whose response was lost and that has no trustworthy lookup: OUTCOME_UNKNOWN, quarantined."""
    sc = make_scenario(admin, tenant, reconcile_support="NONE", **kw)
    report = await executor(db, FaultyAdapter(adapter, "after_send")).dispatch(sc.ref, sc.expected)
    assert report.status is DispatchStatus.NEEDS_RECONCILIATION
    assert reservation(admin, sc)[0] == "QUARANTINED"  # type: ignore[index]
    return sc


def request(admin: "psycopg.Connection", sc: Scenario, resolution: str, by: uuid.UUID, evidence: list[str] | None = None,
            reason: str = "checked the ticket system by hand") -> uuid.UUID:
    rid = uuid.uuid4()
    admin.execute(
        "INSERT INTO reconciliations (tenant_id, id, action_id, run_id, request_no, resolution, state, reason, "
        "evidence_refs, requested_by, request_hash) VALUES (%s, %s, %s, %s, "
        "(SELECT COALESCE(max(request_no), 0) + 1 FROM reconciliations WHERE action_id = %s), %s, 'PERSISTED', %s, "
        "%s, %s, %s)",
        (sc.t.tenant, rid, sc.action, sc.run, sc.action, resolution, reason, Jsonb(evidence if evidence is not None
                                                                                  else ["ticket:INV-1"]), by, os.urandom(32)))
    return rid


def run_state(admin: "psycopg.Connection", sc: Scenario) -> tuple[str, int]:
    r = row(admin, "SELECT status, unresolved_effect_count FROM runs WHERE id = %s", sc.run)
    assert r is not None
    return str(r[0]), int(r[1])


async def test_an_unknown_run_waits_for_reconciliation(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    assert run_state(admin, sc) == ("NEEDS_RECONCILIATION", 1)  # REC-09: the effect stays visible


async def test_confirmed_no_effect_is_manual_attestation_never_a_verified_receipt(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    rid = request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker)
    result = await executor(db, adapter).apply_resolution(sc.ref, rid)
    assert (result.applied, result.state, result.action_status) == (True, "APPLIED", "VERIFIED_NO_EFFECT")
    assert row(admin, "SELECT status, resolution_basis FROM action_proposals WHERE id = %s", sc.action) == (
        "VERIFIED_NO_EFFECT", "MANUAL_ATTESTATION")
    r = row(admin, "SELECT verification_state, attested_by, verification_capability_id FROM receipts WHERE action_id = %s",
            sc.action)
    assert r == ("UNKNOWN", tenant.checker, None)  # carries the attester, never reads as VERIFIED_*
    assert reservation(admin, sc)[0] == "RELEASED" and reservation(admin, sc)[3] == "AUTHORIZED_RESOLUTION"  # type: ignore[index]
    assert run_state(admin, sc) == ("PLANNING", 0)
    assert row(admin, "SELECT state, resolution_basis FROM reconciliations WHERE id = %s", rid) == (
        "APPLIED", "MANUAL_ATTESTATION")
    assert "reconciliation.resolved" in audit_types(admin, sc)
    assert adapter.sent == [sc.key]  # the one original send, attestation never calls the target


async def test_confirmed_success_by_attestation_moves_the_run_to_verifying_not_completed(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    result = await executor(db, adapter).apply_resolution(sc.ref, request(admin, sc, "CONFIRM_SUCCESS", tenant.checker))
    assert result.state == "APPLIED"
    assert row(admin, "SELECT status, resolution_basis FROM action_proposals WHERE id = %s", sc.action) == (
        "VERIFIED_SUCCESS", "MANUAL_ATTESTATION")  # D-A23: the basis stays MANUAL_ATTESTATION, so no COMPLETED
    assert run_state(admin, sc) == ("VERIFYING", 0)


async def test_mark_failed_ends_the_action_and_fails_the_run(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    result = await executor(db, adapter).apply_resolution(sc.ref, request(admin, sc, "MARK_FAILED", tenant.checker, []))
    assert (result.state, result.action_status) == ("APPLIED", "FAILED")
    assert run_state(admin, sc) == ("FAILED", 0)


async def test_cancel_requested_run_resolves_to_cancelled(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    admin.execute("UPDATE runs SET cancel_requested_at = now() WHERE id = %s", (sc.run,))
    await executor(db, adapter).apply_resolution(sc.ref, request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker))
    assert run_state(admin, sc) == ("CANCELLED", 0)


async def test_the_database_refuses_a_self_attestation_by_the_maker_or_the_run_requester(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    with pytest.raises(psycopg.errors.CheckViolation, match="SELF_ATTESTATION_FORBIDDEN"):
        request(admin, sc, "CONFIRM_SUCCESS", tenant.maker)  # tenant.maker made the approval and requested the run
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"


async def test_the_store_refuses_a_self_attestation_even_when_the_trigger_is_absent(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    admin.execute("ALTER TABLE reconciliations DISABLE TRIGGER reconciliations_attestation_guard")
    try:
        rid = request(admin, sc, "CONFIRM_SUCCESS", tenant.maker)
    finally:
        admin.execute("ALTER TABLE reconciliations ENABLE TRIGGER reconciliations_attestation_guard")
    result = await executor(db, adapter).apply_resolution(sc.ref, rid)
    assert (result.applied, result.state, result.reason_code) == (False, "REJECTED", "SELF_ATTESTATION_FORBIDDEN")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN" and reservation(admin, sc)[0] == "QUARANTINED"  # type: ignore[index]
    assert row(admin, "SELECT state, reject_reason_code FROM reconciliations WHERE id = %s", rid) == (
        "REJECTED", "SELF_ATTESTATION_FORBIDDEN")


async def test_success_cannot_be_forced_without_evidence(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    rid = request(admin, sc, "CONFIRM_SUCCESS", tenant.checker, evidence=[])
    result = await executor(db, adapter).apply_resolution(sc.ref, rid)
    assert (result.state, result.reason_code) == ("REJECTED", "EVIDENCE_REQUIRED")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"


async def test_an_inactive_principal_cannot_attest(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    admin.execute("UPDATE principals SET status = 'REVOKED', revoked_at = now() WHERE id = %s", (tenant.checker,))
    result = await executor(db, adapter).apply_resolution(sc.ref, request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker))
    assert (result.state, result.reason_code) == ("REJECTED", "ATTESTER_NOT_ACTIVE")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"


async def test_applying_twice_changes_nothing_the_second_time(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    rid = request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker)
    ex = executor(db, adapter)
    assert (await ex.apply_resolution(sc.ref, rid)).applied
    again = await ex.apply_resolution(sc.ref, rid)
    assert (again.applied, again.state) == (False, "APPLIED")
    assert audit_types(admin, sc).count("reconciliation.resolved") == 1


async def test_an_action_that_is_not_unknown_cannot_be_attested(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    assert (await executor(db, adapter, verifier=adapter).dispatch(sc.ref, sc.expected)).status is (
        DispatchStatus.VERIFIED_SUCCESS)
    result = await executor(db, adapter).apply_resolution(sc.ref, request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker))
    assert (result.state, result.reason_code) == ("REJECTED", "ACTION_NOT_UNKNOWN")
    assert action_status(admin, sc) == "VERIFIED_SUCCESS"


async def test_verify_now_is_a_read_not_an_attestation(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    result = await executor(db, adapter).apply_resolution(sc.ref, request(admin, sc, "VERIFY_NOW", tenant.checker))
    assert result.state == "NOT_ATTESTATION" and action_status(admin, sc) == "OUTCOME_UNKNOWN"


async def test_attestation_is_allowed_in_reconcile_only_mode(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = await unknown_action(db, admin, tenant, adapter)
    enter_recovery_mode(admin, tenant_id=None, entered_by="operator-a", backup_id="b", reason="restore")
    result = await executor(db, adapter).apply_resolution(sc.ref, request(admin, sc, "CONFIRM_NO_EFFECT", tenant.checker))
    assert result.state == "APPLIED"


# ---------------------------------------------------------------- lookup (REC-02) and its limits
async def test_inconclusive_lookup_keeps_the_action_unknown_and_the_reservation_held(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, tickets: SimpleNamespace
) -> None:
    sc = make_scenario(admin, tenant)
    real = TicketAdapter(tickets.base, tickets.read, tickets.write)
    await executor(db, FaultyAdapter(real, "after_send")).dispatch(sc.ref, sc.expected)
    broken_read = TicketAdapter(tickets.base, "x" * 24, tickets.write)  # the lookup is refused (401): inconclusive
    out = await executor(db, real, verifier=broken_read, reconciler=broken_read).reconcile(sc.ref)
    assert (out.status, out.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "LOOKUP_INCONCLUSIVE")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN" and reservation(admin, sc)[0] in ("HELD", "QUARANTINED")  # type: ignore[index]


async def test_found_but_not_independently_verifiable_stays_unknown(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant)
    await executor(db, FaultyAdapter(adapter, "after_send")).dispatch(sc.ref, sc.expected)
    out = await executor(db, adapter, reconciler=adapter).reconcile(sc.ref)  # no verifier wired
    assert (out.status, out.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "NO_INDEPENDENT_VERIFIER")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"


async def test_absence_that_is_not_authoritative_is_not_no_effect(
    db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, adapter: TicketAdapter
) -> None:
    sc = make_scenario(admin, tenant, absence_authoritative=False)
    ex = executor(db, adapter, timeout=0.3, margin=0.3, verifier=adapter, reconciler=adapter)

    from dsp_support import WorkerCrash

    async def crash(name: str) -> None:
        if name == "after_claim":
            raise WorkerCrash(name)

    with pytest.raises(WorkerCrash):
        await executor(db, adapter, timeout=0.3, margin=0.3, boundary=crash).dispatch(sc.ref, sc.expected)
    import asyncio

    await asyncio.sleep(0.8)
    out = await ex.reconcile(sc.ref)
    assert (out.status, out.reason_code) == (DispatchStatus.NEEDS_RECONCILIATION, "LOOKUP_INCONCLUSIVE")
    assert action_status(admin, sc) == "OUTCOME_UNKNOWN"

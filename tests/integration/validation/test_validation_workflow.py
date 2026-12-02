"""Connector validation workflow and SHADOW_READY against real systems (TASK-23, STM-C-02..05, RF-01, RF-03).

Oracle: SHADOW_READY only when every required check ran green against the real system and the evidence rows are
persisted. A red or missing check ends FAILED. The write secret reference is never resolved. Synthetic data only.
"""

from __future__ import annotations

import socket
import uuid
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from psycopg import errors
from temporalio.client import Client
from valhelpers import manifest_for

from relayforge.application.connectors.validation import REQUIRED_CHECKS, RevisionSnapshot
from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


async def validate(client: Client, queue: str, rev: SimpleNamespace, *, with_ref: bool = True) -> dict[str, Any]:
    arg = {"tenant_id": str(rev.tenant), "subject_type": "CONNECTOR_REVISION", "subject_id": str(rev.revision)}
    if with_ref:
        arg["ref_id"] = str(rev.report)
    result: dict[str, Any] = await client.execute_workflow(
        "ValidationWorkflow", arg, id=f"val:{rev.tenant}:{rev.report}:{uuid.uuid4().hex[:6]}", task_queue=queue
    )
    return result


def state(env: SimpleNamespace, rev: SimpleNamespace) -> dict[str, Any]:
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        lifecycle, validated_at = c.execute(
            "SELECT lifecycle_state, validated_at FROM connector_revisions WHERE tenant_id = %s AND id = %s",
            (rev.tenant, rev.revision),
        ).fetchone()
        outcome, checks, not_tested, finished = c.execute(
            "SELECT outcome, checks, not_tested, finished_at FROM validation_reports WHERE tenant_id = %s AND id = %s",
            (rev.tenant, rev.report),
        ).fetchone()
        audit = [r[0] for r in c.execute(
            "SELECT event_type FROM audit_events WHERE tenant_id = %s AND event_type LIKE 'connector.%%' "
            "ORDER BY occurred_at, id", (rev.tenant,)).fetchall()]
        health = c.execute(
            "SELECT health_state, consecutive_failures, consecutive_successes FROM connector_health "
            "WHERE tenant_id = %s AND connector_revision_id = %s", (rev.tenant, rev.revision)).fetchone()
    return {"lifecycle": lifecycle, "validated_at": validated_at, "outcome": outcome,
            "checks": {c["name"]: c for c in checks}, "not_tested": not_tested, "finished_at": finished,
            "audit": audit, "health": health}


async def test_all_required_checks_green_gives_shadow_ready(env, make_revision, run_worker, real_targets, spy, client) -> None:  # type: ignore[no-untyped-def]
    rev = make_revision()
    async with run_worker(real_targets) as queue:
        result = await validate(client, queue, rev)
    s = state(env, rev)
    assert result["outcome"] == "PASSED" and result["shadow_ready"] is True
    assert s["lifecycle"] == "SHADOW_READY" and s["validated_at"] is not None
    assert s["outcome"] == "PASSED" and s["finished_at"] is not None
    # every required check ran, and ran green: this is the persisted evidence
    assert set(s["checks"]) == set(REQUIRED_CHECKS)
    assert all(c["passed"] and c["detail"] for c in s["checks"].values())
    assert any(n.startswith("receipt_verification") for n in s["not_tested"])
    assert s["audit"] == ["connector.validated", "connector.shadow_ready"]
    assert s["health"] == ("healthy", 0, 1)
    # INV-14 and D-A11: only the read reference was resolved, the write reference never
    assert spy.resolved and set(spy.resolved) == {"example-reader-password"}


async def test_write_capable_credential_never_reaches_shadow_ready(env, make_revision, run_worker, real_targets, spy, client, example_db) -> None:  # type: ignore[no-untyped-def]
    """T16: a read reference that maps to a credential able to write fails least privilege, and the probe is undone."""
    rev = make_revision(read_ref="example-writer-password", user=example_db.writer)
    async with run_worker(real_targets) as queue:
        result = await validate(client, queue, rev)
    s = state(env, rev)
    assert result["outcome"] == "FAILED" and result["shadow_ready"] is False
    assert s["lifecycle"] == "FAILED" and s["validated_at"] is None
    assert s["checks"]["least_privilege"]["passed"] is False
    assert s["checks"]["side_effects"]["passed"] is False
    assert s["audit"] == ["connector.validation_failed"]
    with psycopg.connect(example_db.admin_dsn) as c:  # the probe table was rolled back
        left = c.execute("SELECT count(*) FROM pg_tables WHERE tablename LIKE 'rf_validation_probe_%'").fetchone()[0]
    assert left == 0


async def test_unreachable_source_is_failed_and_the_rest_is_not_tested(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]  # nothing listens here once the socket is closed
    rev = make_revision(port=closed_port)
    async with run_worker(real_targets) as queue:
        result = await validate(client, queue, rev)
    s = state(env, rev)
    assert result["outcome"] == "FAILED" and s["lifecycle"] == "FAILED"
    assert s["checks"]["connectivity"]["passed"] is False
    assert "authentication" not in s["checks"] and any(n.startswith("authentication:") for n in s["not_tested"])
    assert s["health"][0] == "unavailable"


async def test_unknown_role_fails_authentication(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    # A role the server does not know is refused under every authentication method, including the trust
    # method of a local scratch server (where a wrong password alone would be accepted).
    rev = make_revision(user="rf_val_no_such_role")
    async with run_worker(real_targets) as queue:
        result = await validate(client, queue, rev)
    s = state(env, rev)
    assert result["outcome"] == "FAILED" and s["lifecycle"] == "FAILED"
    assert s["checks"]["connectivity"]["passed"] is True
    assert s["checks"]["authentication"]["passed"] is False
    assert s["health"][0] == "unavailable"


async def test_missing_secret_file_fails_without_a_value_in_the_report(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    rev = make_revision(read_ref="no-such-secret")
    async with run_worker(real_targets) as queue:
        await validate(client, queue, rev)
    s = state(env, rev)
    assert s["lifecycle"] == "FAILED" and s["checks"]["authentication"]["passed"] is False
    assert s["checks"]["authentication"]["detail"].endswith("(CREDENTIAL_UNAVAILABLE)")


async def test_unsupported_protocol_is_inconclusive_and_failed_never_shadow_ready(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    rev = make_revision(protocol="REST")
    async with run_worker(real_targets) as queue:
        result = await validate(client, queue, rev)
    s = state(env, rev)
    assert result["outcome"] == "INCONCLUSIVE" and result["shadow_ready"] is False
    assert s["outcome"] == "INCONCLUSIVE" and s["lifecycle"] == "FAILED" and s["checks"] == {}
    assert any("no validation target exists for protocol REST" in n for n in s["not_tested"])


async def test_unusable_manifest_is_inconclusive(env, make_revision, run_worker, real_targets, example_db, client) -> None:  # type: ignore[no-untyped-def]
    bad = manifest_for(example_db)
    del bad["validation"]
    rev = make_revision(manifest=bad)
    async with run_worker(real_targets) as queue:
        await validate(client, queue, rev)
    s = state(env, rev)
    assert s["outcome"] == "INCONCLUSIVE" and s["lifecycle"] == "FAILED"


async def test_activity_failure_still_completes_the_report(env, make_revision, run_worker, client) -> None:  # type: ignore[no-untyped-def]
    class Broken:
        async def build(self, revision: RevisionSnapshot) -> Any:
            raise RuntimeError("harness failure")

    rev = make_revision()
    async with run_worker(Broken()) as queue:
        result = await validate(client, queue, rev)
    s = state(env, rev)
    assert result["outcome"] == "INCONCLUSIVE" and s["lifecycle"] == "FAILED" and s["finished_at"] is not None


async def test_revoked_revision_is_not_validated(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    rev = make_revision(state="REVOKED", revoked=True)
    async with run_worker(real_targets) as queue:
        result = await validate(client, queue, rev)
    s = state(env, rev)
    assert result["outcome"] == "FAILED" and s["lifecycle"] == "REVOKED"
    assert s["checks"]["lifecycle_precondition"]["passed"] is False


async def test_registered_revision_is_moved_to_validating_and_completed(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    rev = make_revision(state="REGISTERED")
    async with run_worker(real_targets) as queue:
        result = await validate(client, queue, rev, with_ref=False)  # the latest PENDING report of the subject
    s = state(env, rev)
    assert result["shadow_ready"] is True and s["lifecycle"] == "SHADOW_READY"
    assert s["audit"] == ["connector.validation_started", "connector.validated", "connector.shadow_ready"]


async def test_second_run_after_completion_changes_nothing(env, make_revision, run_worker, real_targets, spy, client) -> None:  # type: ignore[no-untyped-def]
    rev = make_revision()
    async with run_worker(real_targets) as queue:
        first = await validate(client, queue, rev)
        before = state(env, rev)
        resolved = len(spy.resolved)
        second = await validate(client, queue, rev)
    assert second["outcome"] == first["outcome"] and second["lifecycle_state"] == "SHADOW_READY"
    assert state(env, rev) == before and len(spy.resolved) == resolved  # no new probes, no new audit rows


async def test_completed_report_is_immutable(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    rev = make_revision()
    async with run_worker(real_targets) as queue:
        await validate(client, queue, rev)
    with psycopg.connect(env.dsn["rf_worker"]) as c, pytest.raises(errors.Error):
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(rev.tenant),))
        c.execute("UPDATE validation_reports SET outcome = 'FAILED' WHERE tenant_id = %s AND id = %s",
                  (rev.tenant, rev.report))


async def test_outbox_start_validation_row_is_delivered_and_validated(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    """The API's outbox row (START_VALIDATION) reaches the worker through the real relay and Temporal."""
    rev = make_revision()
    workflow_id = f"val:{rev.tenant}:{rev.report}"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("DELETE FROM outbox")
        c.execute(
            "INSERT INTO outbox (tenant_id, id, kind, workflow_id, subject_type, subject_id, ref_id, state) "
            "VALUES (%s, %s, 'START_VALIDATION', %s, 'CONNECTOR_REVISION', %s, %s, 'PENDING')",
            (rev.tenant, uuid.uuid4(), workflow_id, rev.revision, rev.report),
        )
        c.commit()
    async with run_worker(real_targets) as queue:
        with psycopg.connect(env.dsn["rf_relay"]) as relay_conn:
            stats = await OutboxRelay(TemporalGateway(client), RelayConfig(owner="val-test", task_queue=queue)).run_once(relay_conn)
        assert stats.delivered == 1
        result = await client.get_workflow_handle(workflow_id).result()
    assert result["outcome"] == "PASSED" and state(env, rev)["lifecycle"] == "SHADOW_READY"


async def test_tenants_are_isolated(env, make_revision, run_worker, real_targets, client) -> None:  # type: ignore[no-untyped-def]
    a, b = make_revision(), make_revision()
    async with run_worker(real_targets) as queue:
        await validate(client, queue, a)
    assert state(env, a)["lifecycle"] == "SHADOW_READY" and state(env, b)["lifecycle"] == "VALIDATING"
    assert state(env, b)["outcome"] == "PENDING"

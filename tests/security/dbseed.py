"""Synthetic two-tenant seed for the database security suite (T06).

Every tenant-owned table receives at least one row per tenant, so the isolation sweep proves that a row of
tenant B is never visible to tenant A through any table. Written as rf_admin (BYPASSRLS). Synthetic data only.
"""
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb


def u() -> uuid.UUID:
    return uuid.uuid4()


def h() -> bytes:
    return os.urandom(32)


def ins(conn: psycopg.Connection, table: str, **vals: Any) -> None:
    cols = list(vals)
    params = [Jsonb(v) if isinstance(v, dict | list) else v for v in vals.values()]
    conn.execute(
        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table),
            sql.SQL(", ").join(map(sql.Identifier, cols)),
            sql.SQL(", ").join(sql.Placeholder() * len(cols)),
        ),
        params,
    )


def seed_tenant(conn: psycopg.Connection, label: str, provisioned: SimpleNamespace | None = None) -> SimpleNamespace:
    """Insert one complete synthetic tenant. Returns the generated IDs. The caller commits.

    `provisioned` (tenant, maker, checker) seeds the rest of the world into a workspace and two principals that the
    provisioning entry point created, so API tests can authenticate as them."""
    t = provisioned.tenant if provisioned else u()
    s = SimpleNamespace(tenant=t, label=label, marker=f"CONFIDENTIAL-MARKER-{label}-{t}")
    now = datetime.now(UTC)
    if provisioned is None:
        ins(conn, "tenants", id=t, slug=f"tenant-{label}-{t.hex[:8]}", display_name=f"Tenant {label}", status="ACTIVE")

    # identity
    s.maker, s.checker, s.requester = (provisioned.maker, provisioned.checker, u()) if provisioned else (u(), u(), u())
    people = ((s.requester, "SERVICE", "svc"),) if provisioned else (
        (s.maker, "HUMAN", "maker"), (s.checker, "HUMAN", "checker"), (s.requester, "SERVICE", "svc"))
    for pid, kind, sub in people:
        ins(conn, "principals", tenant_id=t, id=pid, issuer="https://idp.test", subject=f"{label}-{sub}", kind=kind, status="ACTIVE")
    if provisioned is None:
        ins(conn, "memberships", tenant_id=t, id=u(), principal_id=s.maker, role_key="operator", status="ACTIVE", granted_by=s.checker)
        ins(conn, "grants", tenant_id=t, id=u(), principal_id=s.maker, permission="runs:create", resource_type="contract",
            status="ACTIVE", granted_by=s.checker)
    ins(conn, "sessions", tenant_id=t, id=u(), principal_id=s.maker, token_hash=h(), csrf_binding_hash=h(),
        expires_at=now + timedelta(hours=1))
    if provisioned is None:
        ins(conn, "workspace_settings", tenant_id=t, max_concurrent_runs=5)
    ins(conn, "idempotency_keys", tenant_id=t, id=u(), principal_id=s.maker, operation="POST /v1/runs",
        key=f"idem-{label}-0001", request_hash=h(), state="COMPLETED", expires_at=now + timedelta(days=1))
    ins(conn, "tenant_storage_usage", tenant_id=t)

    # artifacts
    s.artifact, s.template = u(), u()
    for aid, kind, body in ((s.artifact, "INPUT_FILE", s.marker.encode()), (s.template, "PROMPT_TEMPLATE", b"template")):
        ins(conn, "artifacts", tenant_id=t, id=aid, kind=kind, content_type="text/plain", byte_size=len(body),
            checksum_sha256=h(), sensitivity="CONFIDENTIAL", storage_ref=f"pg:{aid}", retention_class="ret:artifact",
            state="ACTIVE", created_by=s.maker)
        ins(conn, "artifact_blobs", tenant_id=t, artifact_id=aid, content=body)

    # connector, capabilities
    s.connector, s.connector_rev = u(), u()
    ins(conn, "connector_instances", tenant_id=t, id=s.connector, name=f"crm-{label}", protocol="SQL", created_by=s.maker)
    ins(conn, "connector_revisions", tenant_id=t, id=s.connector_rev, connector_id=s.connector, revision_no=1,
        lifecycle_state="REGISTERED", manifest={}, manifest_hash=h(), config_hash=h(), adapter_fingerprint="fp",
        read_secret_ref={"provider": "env", "ref": "R", "version": "1"}, network_scopes=[], trust_state="VERIFIED",
        created_by=s.maker)
    conn.execute("UPDATE connector_instances SET current_revision_id = %s WHERE tenant_id = %s AND id = %s",
                 (s.connector_rev, t, s.connector))
    ins(conn, "connector_health", tenant_id=t, connector_revision_id=s.connector_rev, health_state="healthy",
        circuit_state="CLOSED")
    ins(conn, "validation_reports", tenant_id=t, id=u(), subject_type="CONNECTOR_REVISION", subject_id=s.connector_rev,
        config_hash=h(), requested_by=s.maker)
    s.read_cap, s.write_cap = u(), u()
    common = dict(tenant_id=t, connector_revision_id=s.connector_rev, capability_version=1, descriptor={},
                  descriptor_hash=h(), risk_class="LOW", idempotency_support="KEY", reconcile_support="NONE",
                  external_fencing="NONE")
    ins(conn, "capabilities", id=s.read_cap, capability_key="orders.read", effect_class="READ", credential_class="READ",
        **common)
    ins(conn, "capabilities", id=s.write_cap, capability_key="orders.update", effect_class="WRITE",
        credential_class="WRITE", verification_capability_id=s.read_cap, **common)

    # versions and contract
    s.prompt, s.profile, s.policy, s.privacy = u(), u(), u(), u()
    ver = dict(tenant_id=t, name="v", version_no=1, author=s.maker, lifecycle="APPROVED")
    ins(conn, "prompt_versions", id=s.prompt, fingerprint=h(), template_ref=s.template, variables_schema={}, **ver)
    ins(conn, "model_profiles", id=s.profile, fingerprint=h(), provider="test", model_id="m", capabilities={"structured_output": True},
        context_limit_tokens=1000, max_output_tokens=100, tokenizer_strategy="approx", cost_state="UNKNOWN",
        allowed_destination_class="INTERNAL", secret_ref={"provider": "none"}, **ver)
    ins(conn, "policy_versions", id=s.policy, fingerprint=h(), rules={}, **ver)
    ins(conn, "privacy_versions", id=s.privacy, fingerprint=h(), classification_rules={}, recognizer_config={},
        destination_allowlist=[], **ver)
    s.contract, s.contract_rev = u(), u()
    ins(conn, "contracts", tenant_id=t, id=s.contract, name=f"contract-{label}", created_by=s.maker)
    ins(conn, "contract_revisions", tenant_id=t, id=s.contract_rev, contract_id=s.contract, revision_no=1, state="PUBLISHED",
        input_schema={}, output_schema={}, business_assertions={}, budgets={}, default_mode="live", approval_policy={},
        evaluation_requirements={}, step_graph={}, prompt_version_id=s.prompt, model_profile_id=s.profile,
        policy_version_id=s.policy, privacy_version_id=s.privacy, content_hash=h(), published_at=now, published_by=s.maker)
    ins(conn, "contract_revision_capabilities", tenant_id=t, contract_revision_id=s.contract_rev, capability_id=s.write_cap)
    ins(conn, "dependency_versions", tenant_id=t, dep_type="POLICY", dep_id=s.policy, current_revision_no=1, state="CURRENT")
    ins(conn, "invalidation_log", tenant_id=t, id=u(), dep_type="POLICY", dep_id=s.policy, new_revision_no=1, cause_type="TEST")

    # entities
    s.entity = u()
    ins(conn, "entities", tenant_id=t, id=s.entity, entity_type="invoice", external_key="INV-1", current_revision_no=1,
        classification="CONFIDENTIAL")
    ins(conn, "entity_revisions", tenant_id=t, entity_id=s.entity, revision_no=1, value={"amount": "50000"},
        value_hash=h(), provenance={}, verification_state="VERIFIED", lifecycle="CURRENT")

    # run graph
    s.run = u()
    ins(conn, "runs", tenant_id=t, id=s.run, workflow_id=f"rf-run-{t}-{s.run}", contract_revision_id=s.contract_rev,
        mode="live", status="EXECUTING", goal=f"goal {s.marker}", submission_operation="POST /v1/runs",
        submission_key=f"{s.maker}:key-{label}-0001", request_hash=h(), requested_by=s.maker, input_artifact_id=s.artifact,
        command_seq_next=2)
    ins(conn, "plan_revisions", tenant_id=t, id=u(), run_id=s.run, revision_no=1, goal_revision=1, plan={}, plan_hash=h(),
        created_by_kind="PLANNER")
    s.step, s.step2 = u(), u()
    for sid, no in ((s.step, 1), (s.step2, 2)):
        ins(conn, "steps", tenant_id=t, id=sid, run_id=s.run, plan_revision_no=1, step_no=no, kind="WRITE", state="PENDING")
    ins(conn, "step_dependencies", tenant_id=t, step_id=s.step2, depends_on_step_id=s.step)
    ins(conn, "run_budgets", tenant_id=t, run_id=s.run, kind="TOKENS", limit_value=1000)
    ins(conn, "budget_reservations", tenant_id=t, run_id=s.run, reservation_key=f"seed-{label}", kind="TOKENS", amount=10,
        state="SETTLED", charged=10, settled_at=now)
    s.envelope = u()
    ins(conn, "context_envelopes", tenant_id=t, id=s.envelope, run_id=s.run, plan_revision_no=1, envelope_hash=h(),
        dependency_vector={}, dependency_vector_hash=h(), composition={}, token_budget=100, estimated_input_tokens=10, input_tokens=10)
    ins(conn, "model_calls", tenant_id=t, id=u(), run_id=s.run, model_profile_id=s.profile, context_envelope_id=s.envelope,
        envelope_hash=h(), dependency_vector_hash=h(), outcome="PROPOSAL", input_tokens_state="UNKNOWN",
        output_tokens_state="UNKNOWN", cost_state="UNKNOWN", reserved_tokens=10, started_at=now)
    ins(conn, "run_clarifications", tenant_id=t, id=u(), run_id=s.run, plan_revision_no=1, question_ref=s.artifact,
        state="OPEN")
    ins(conn, "transition_keys", tenant_id=t, aggregate_type="RUN", aggregate_id=s.run, event_key="start")

    # commands and outbox
    s.command_id, s.command = u(), u()
    ins(conn, "commands", tenant_id=t, id=s.command, run_id=s.run, command_id=s.command_id, command_seq=1,
        command_type="PAUSE", state="PERSISTED", request_hash=h(), requested_by=s.maker, payload={"note": s.marker})
    ins(conn, "run_capability_revocations", tenant_id=t, run_id=s.run, capability_id=s.write_cap, command_id=s.command_id,
        revoked_by=s.maker, reason="test")
    s.outbox = u()
    ins(conn, "outbox", tenant_id=t, id=s.outbox, run_id=s.run, kind="SIGNAL_COMMAND", workflow_id=f"rf-run-{t}-{s.run}",
        command_id=s.command_id, state="PENDING", payload={"watermark": 1})
    ins(conn, "reconcile_queue", tenant_id=t, id=u(), subject_type="RUN_START", subject_id=s.run, run_id=s.run, due_at=now)

    # actions
    s.action = u()
    ins(conn, "action_proposals", tenant_id=t, id=s.action, run_id=s.run, plan_revision_no=1, step_id=s.step,
        proposal_id=u(), capability_id=s.write_cap, effect_class="WRITE", status="AWAITING_APPROVAL",
        arguments={"amount": "50000", "marker": s.marker}, arguments_classification="CONFIDENTIAL", canonical_hash=h(),
        hash_version=1, resource_key=f"invoice:{t}", desired_outcome="update", justification="because",
        risk_class="HIGH", dependency_vector_hash=h(), idempotency_key=f"act-{t}")
    ins(conn, "resource_reservations", tenant_id=t, id=u(), resource_key=f"invoice:{t}", generation=1, state="RELEASED",
        released_basis="KNOWN_NOT_SENT")
    s.approval = u()
    ins(conn, "approvals", tenant_id=t, id=s.approval, action_id=s.action, run_id=s.run, status="PENDING",
        action_hash=h(), hash_version=1, bound_resources=[], dependency_vector={}, dependency_vector_hash=h(),
        revocation_epoch=1, maker_principal_id=s.maker, scope={}, expires_at=now + timedelta(hours=1))
    ins(conn, "approval_decisions", tenant_id=t, id=u(), approval_id=s.approval, decision="REJECT", actor_kind="HUMAN",
        actor_principal_id=s.checker, maker_principal_id=s.maker, expected_approval_revision=1, bound_action_hash=h())
    row = conn.execute("SELECT canonical_hash FROM action_proposals WHERE tenant_id = %s AND id = %s", (t, s.action)).fetchone()
    assert row is not None
    ins(conn, "action_intents", tenant_id=t, id=u(), action_id=s.action, canonical_hash=row[0], hash_version=1,
        idempotency_key=f"act-{t}", audit_event_id=u(), dispatch_state="RECORDED")
    s.attempt = u()
    ins(conn, "action_attempts", tenant_id=t, id=s.attempt, action_id=s.action, attempt_no=1, state="CLAIMED",
        claim_generation=1, started_at=now, worker_identity="worker-1")
    s.receipt = u()
    ins(conn, "receipts", tenant_id=t, id=s.receipt, action_id=s.action, attempt_id=s.attempt, verification_state="PENDING")
    ins(conn, "reconciliations", tenant_id=t, id=u(), action_id=s.action, run_id=s.run, request_no=1, resolution="VERIFY_NOW",
        state="PERSISTED", reason="check", requested_by=s.checker, request_hash=h())

    # evaluation and activation
    s.dataset = u()
    ins(conn, "eval_datasets", tenant_id=t, id=s.dataset, name="ds", version_no=1, content_hash=h(), designation="SYNTHETIC",
        provenance={}, data_handling="synthetic", created_by=s.maker)
    s.case_train, s.case_holdout = u(), u()
    for cid, split in ((s.case_train, "TRAIN_DEV"), (s.case_holdout, "HOLDOUT")):
        ins(conn, "eval_cases", tenant_id=t, id=cid, dataset_id=s.dataset, case_key=split, split=split, input_ref=s.artifact,
            expected={"secret": s.marker}, assertions={})
    s.eval_run = u()
    ins(conn, "eval_runs", tenant_id=t, id=s.eval_run, dataset_id=s.dataset, contract_revision_id=s.contract_rev,
        kind="OFFLINE", state="QUEUED", dataset_hash=h(), grader_hash=h(), config_hash=h(), environment={},
        requested_by=s.maker)
    ins(conn, "eval_results", tenant_id=t, id=u(), eval_run_id=s.eval_run, case_id=s.case_train, outcome="PASS", metrics={})
    s.activation = u()
    ins(conn, "activations", tenant_id=t, id=s.activation, contract_revision_id=s.contract_rev, scope={}, scope_hash=h(),
        manifest={}, manifest_hash=h(), hash_version=1, version_vector={}, version_vector_hash=h(), revocation_epoch=1,
        status="ACTIVE", eval_run_id=s.eval_run, approver_principal_id=s.checker, expires_at=now + timedelta(days=1))
    ins(conn, "activation_capabilities", tenant_id=t, activation_id=s.activation, capability_id=s.write_cap)

    # events, audit, misc
    ins(conn, "run_events", tenant_id=t, run_id=s.run, sequence=1, event_id=u(), type="run.created", control_revision=1)
    ins(conn, "audit_events", tenant_id=t, id=u(), event_type="run.created", actor_kind="HUMAN", actor_principal_id=s.maker)
    ins(conn, "tenant_events", tenant_id=t, sequence=1, event_id=u(), type="activation.changed",
        subject_type="ACTIVATION", subject_id=s.activation)
    ins(conn, "feedback", tenant_id=t, id=u(), kind="OTHER", annotation="note", review_state="PENDING", submitted_by=s.maker,
        provenance={})
    s.retention_job = u()
    ins(conn, "retention_jobs", tenant_id=t, id=s.retention_job, retention_class="ret:operational", target_type="run_events",
        criteria={}, state="SCHEDULED")
    ins(conn, "audit_exports", tenant_id=t, id=u(), requested_by=s.maker, filter={}, state="REQUESTED",
        expires_at=now + timedelta(days=1))
    return s

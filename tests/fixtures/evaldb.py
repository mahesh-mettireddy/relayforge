"""Database helpers of the evaluation and activation integration tests (TASK-28, TASK-37). Test code only.

Everything runs on the production schema as the real service roles: rf_api registers datasets and publishes
activations, rf_worker moves run states and sweeps, rf_grader reads holdout and grades.
"""

from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from dbseed import ins, u
from evalharness import EVALS, bundle, runner

from relayforge.application.evaluation import EvaluationService
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.activation import PgActivationStore
from relayforge.infrastructure.evaluation import PgEvalAdmin, PgGradingStore, PgRunLifecycle

SPLIT_DEV, SPLIT_HOLDOUT = "TRAIN_DEV", "HOLDOUT"


def connector(env: Any, role: str):  # type: ignore[no-untyped-def]
    @contextmanager
    def connect():  # type: ignore[no-untyped-def]
        with psycopg.connect(env.dsn[role]) as conn:
            yield conn

    return connect


def ctx_of(tenant: Any, principal: UUID | None = None) -> TenantContext:
    return TenantContext(TenantId(tenant.tenant), PrincipalId(principal) if principal else None, "req-eval-test")


def shipped_thresholds() -> dict[str, Any]:
    return json.loads((EVALS / "thresholds.json").read_text())


def declared_thresholds() -> dict[str, Any]:
    """A test declaration: every threshold the owner left undefined is declared as 1 (all cases), and the metrics
    that other suites measure are dropped. It is test configuration, not the shipped file."""
    doc = copy.deepcopy(shipped_thresholds())
    for name in list(doc["metrics"]):
        spec = doc["metrics"][name]
        if name not in ("business_correctness", "expected_inconclusive_detection", "shadow_write_count"):
            del doc["metrics"][name]
        elif spec["value"] is None:
            spec["value"] = "1"
            spec.pop("undefined_reason", None)
    return doc


def prepare_world(env: Any, tenant: Any) -> Any:
    """Make the seeded tenant publishable: usable connector, grants, dependency versions, consistent event counter."""
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("UPDATE connector_revisions SET lifecycle_state = 'SHADOW_READY' WHERE tenant_id = %s", (tenant.tenant,))
        c.execute("UPDATE tenants SET last_event_sequence = 1 WHERE id = %s", (tenant.tenant,))
        # The generic seed carries an unrelated ACTIVE activation row. End it so only the tests' activations count.
        c.execute("UPDATE activations SET status = 'REVOKED', revoked_at = now(), revoked_by = %s, revoke_reason = 'seed' "
                  "WHERE tenant_id = %s AND id = %s", (tenant.checker, tenant.tenant, tenant.activation))
        for perm in ("activation:publish", "activation:revoke"):
            ins(c, "grants", tenant_id=tenant.tenant, id=u(), principal_id=tenant.checker, permission=perm,
                resource_type="contract", status="ACTIVE", granted_by=tenant.maker)
        deps = [("CONTRACT", tenant.contract, 1, tenant.contract_rev), ("CONNECTOR", tenant.connector, 1, tenant.connector_rev),
                ("CAPABILITY", tenant.write_cap, 1, None), ("MODEL_PROFILE", tenant.profile, 1, None),
                ("PROMPT", tenant.prompt, 1, None), ("PRIVACY", tenant.privacy, 1, None)]
        for kind, dep_id, rev, rev_id in deps:
            ins(c, "dependency_versions", tenant_id=tenant.tenant, dep_type=kind, dep_id=dep_id, current_revision_no=rev,
                current_revision_id=rev_id, state="CURRENT")
        c.commit()
    return tenant


def register(env: Any, tenant: Any) -> UUID:
    admin = PgEvalAdmin(connector(env, "rf_api"))
    return admin.register_dataset(ctx_of(tenant, tenant.maker), bundle(), tenant.maker)


def run_eval(
    env: Any, tenant: Any, dataset_id: UUID, *, thresholds: dict[str, Any], splits: tuple[str, ...],
    external: dict[str, Any] | None = None,
) -> tuple[UUID, dict[str, Any]]:
    """Declare as rf_api, execute with worker lifecycle and grader store. Returns the run id and its report."""
    import asyncio  # noqa: PLC0415

    admin = PgEvalAdmin(connector(env, "rf_api"))
    ctx = ctx_of(tenant, tenant.maker)
    run_id = admin.create_run(
        ctx, dataset_id=dataset_id, contract_revision_id=tenant.contract_rev, requested_by=tenant.maker,
        thresholds=thresholds, splits=splits, candidate_config={"mode": "deterministic-shadow-path"},
        runtime_version="python-3.11-test", external_measurements=external)
    service = EvaluationService(PgRunLifecycle(connector(env, "rf_worker")), PgGradingStore(connector(env, "rf_grader")),
                                runner())
    report = asyncio.run(service.execute(ctx, run_id))
    return run_id, report


def activation_stores(env: Any, clock: Any = None) -> tuple[PgActivationStore, PgActivationStore]:
    kw = {"clock": clock} if clock else {}
    return (PgActivationStore(connector(env, "rf_api"), **kw),
            PgActivationStore(connector(env, "rf_worker"), bump_revision=False, **kw))


def in_future(days: int = 30) -> datetime:
    return datetime.now(UTC) + timedelta(days=days)

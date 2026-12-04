"""Database helpers of the evaluation and activation integration tests (TASK-28, TASK-37). Test code only.

Everything runs on the production schema as the real service roles: rf_api registers datasets and publishes
activations, rf_worker moves run states and sweeps, rf_grader reads holdout and grades.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import measurement_fixture
import psycopg
from dbseed import ins, u
from evalharness import EVALS, bundle, runner

from relayforge.application.evaluation import DatasetBundle, EvaluationService
from relayforge.application.evaluation.declaration import declare
from relayforge.application.evaluation.grading import grader_hash
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.activation import PgActivationStore
from relayforge.infrastructure.evaluation import PgEvalAdmin, PgGradingStore, PgRunLifecycle
from relayforge.infrastructure.evaluation.measurements import load_measurement_set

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
    """The superseded first threshold file: values the owner left undefined, so it waives mandatory gates."""
    return json.loads((EVALS / "thresholds.json").read_text())


def declared_thresholds() -> dict[str, Any]:
    """The full mandatory gate set at the owner's values: the committed thresholds.v2.json, byte for byte."""
    return json.loads((EVALS / "thresholds.v2.json").read_text())


def reviewed_bundle() -> DatasetBundle:
    """The dataset with an independent review recorded in its provenance (EVAL-04, B3-08). Test fixture."""
    b = bundle()
    review = {"reviewer": "Independent Reviewer (test fixture)", "recorded_at": "2026-12-04T00:00:00Z",
              "decision_ref": "tests/fixtures/evaldb.py"}
    return dataclasses.replace(b, provenance={**b.provenance, "independent_review": review})


def declaration_for(thresholds: dict[str, Any], dataset: DatasetBundle, declared_at: str | None = None) -> dict[str, Any]:
    """A current (schema 2) declaration of `thresholds` for `dataset`, dated now: after the dataset was created
    and before any run of the test (a declaration dated before the dataset is refused, B3-02)."""
    declared_at = declared_at or (datetime.now(UTC) - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return declare(thresholds_file="test-thresholds.json", raw=json.dumps(thresholds, sort_keys=True).encode(),
                   thresholds=thresholds, declared_at=declared_at, dataset_hash=dataset.content_hash,
                   grader_hash=grader_hash()).to_json()


_MEASURED: dict[str, Any] = {}
DEFAULT = object()  # `external` not given: attach the attested synthetic measurement set


def attested_measurements() -> tuple[dict[str, Any], dict[str, Any]]:
    """(external measurements, attestation) of a synthetic all-clear set, verified through the real loader."""
    if not _MEASURED:
        directory = measurement_fixture.build(Path(tempfile.mkdtemp(prefix="rf-measurements-")))
        _MEASURED["set"] = load_measurement_set(directory, app_version=measurement_fixture.APP_VERSION)
    return _MEASURED["set"]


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


def register(env: Any, tenant: Any, *, reviewed: bool = True) -> UUID:
    """Register the dataset. `reviewed=False` registers the committed dataset, which records no review."""
    admin = PgEvalAdmin(connector(env, "rf_api"))
    return admin.register_dataset(ctx_of(tenant, tenant.maker), reviewed_bundle() if reviewed else bundle(),
                                  tenant.maker)


def create_declared_run(
    env: Any, tenant: Any, dataset_id: UUID, *, thresholds: dict[str, Any], splits: tuple[str, ...],
    external: Any = DEFAULT, reviewed: bool = True, declaration: dict[str, Any] | None = None,
) -> UUID:
    """Declare a run as rf_api with a current declaration of `thresholds` (nothing is executed)."""
    measured, attestation = (attested_measurements() if external is DEFAULT else (external, None))
    admin = PgEvalAdmin(connector(env, "rf_api"))
    return admin.create_run(
        ctx_of(tenant, tenant.maker), dataset_id=dataset_id, contract_revision_id=tenant.contract_rev,
        requested_by=tenant.maker, thresholds=thresholds, splits=splits,
        candidate_config={"mode": "deterministic-shadow-path"}, runtime_version="python-3.11-test",
        threshold_declaration=declaration or declaration_for(thresholds, reviewed_bundle() if reviewed else bundle()),
        external_measurements=measured, measurement_attestation=attestation)


def run_eval(
    env: Any, tenant: Any, dataset_id: UUID, *, thresholds: dict[str, Any], splits: tuple[str, ...],
    external: Any = DEFAULT, reviewed: bool = True,
) -> tuple[UUID, dict[str, Any]]:
    """Declare as rf_api, execute with worker lifecycle and grader store. Returns the run id and its report."""
    import asyncio  # noqa: PLC0415

    ctx = ctx_of(tenant, tenant.maker)
    run_id = create_declared_run(env, tenant, dataset_id, thresholds=thresholds, splits=splits, external=external,
                                 reviewed=reviewed)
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

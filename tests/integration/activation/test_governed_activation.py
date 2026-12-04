"""Activation under the declared thresholds, by a scoped activator, with the ADR-22 write gate closed (TASK-37,
TASK-41, EVAL-12, OWNER_ACTIONS item 11).

The holdout run uses the committed threshold file v1. Seven of its required metrics are measured by other
suites and no measurement exists, so the real verdict is INCONCLUSIVE and the run is not qualifying evidence.
The scoped activator is refused for that reason, nothing is activated, and the write gate stays closed. Nothing
here supplies a measurement, an approval or a review. Synthetic data only.
"""
import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from dbseed import seed_tenant
from evaldb import SPLIT_HOLDOUT, connector, ctx_of, prepare_world, register
from evalharness import EVALS, runner

from relayforge.application.evaluation import EvaluationService
from relayforge.entrypoints import provisioning as cli
from relayforge.entrypoints import worker as worker_composition
from relayforge.forge.write_gate import REQUIRED_TESTS, WriteGateClosed, check_write_gate
from relayforge.infrastructure.db.activation_api_store import ActivationApiStore
from relayforge.infrastructure.db.mutations import Caller, StoreError
from relayforge.infrastructure.evaluation import (
    PgEvalAdmin,
    PgGradingStore,
    PgRunLifecycle,
    load_declared_thresholds,
)

pytestmark = pytest.mark.requires_db

ISSUER = "http://localhost:8080/dex"
ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "docs" / "evidence" / "status_overrides.csv"


def provisioned_world(env):  # type: ignore[no-untyped-def]
    slug = f"ws-{uuid.uuid4().hex[:12]}"
    e = {"RELAYFORGE_MIGRATE_DSN": env.dsn["rf_admin"], "RELAYFORGE_PROVISIONING_PROFILE": "ci",
         "RELAYFORGE_ENV": "ci", "RELAYFORGE_PROVISIONING_ISSUERS": ISSUER}

    def member(role):  # type: ignore[no-untyped-def]
        return cli.run(["ensure-member", "--profile", "ci", "--issuer", ISSUER, "--workspace", slug, "--role", role,
                        "--dex-user-id", str(uuid.uuid4())], e)

    maker, checker = member("operator"), member("reviewer")
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        seed = seed_tenant(c, "gov", SimpleNamespace(
            tenant=uuid.UUID(maker["workspace_id"]), maker=uuid.UUID(maker["principal_id"]),
            checker=uuid.UUID(checker["principal_id"])))
        c.commit()
    prepare_world(env, seed)
    return slug, e, seed


def activate_body(seed, run_id):  # type: ignore[no-untyped-def]
    return {"contract_revision_id": str(seed.contract_rev), "eval_run_id": str(run_id), "scope": {"modes": ["live"]},
            "capability_ids": [str(seed.write_cap)], "expires_at": "2099-01-01T00:00:00+00:00"}


def connect_api(env):  # type: ignore[no-untyped-def]
    return connector(env, "rf_api")


def test_a_holdout_run_under_the_declared_thresholds_cannot_activate_a_write_contract(env) -> None:  # type: ignore[no-untyped-def]
    slug, e, seed = provisioned_world(env)
    dataset = register(env, seed, reviewed=False)
    doc, declaration = load_declared_thresholds(EVALS / "thresholds.v2.json",
                                                EVALS / "thresholds.v2.declaration.json")
    ctx = ctx_of(seed, seed.maker)
    run_id = PgEvalAdmin(connector(env, "rf_api")).create_run(
        ctx, dataset_id=dataset, contract_revision_id=seed.contract_rev, requested_by=seed.maker, thresholds=doc,
        splits=(SPLIT_HOLDOUT,), candidate_config={"mode": "deterministic-shadow-path"},
        runtime_version="python-3.11-test", threshold_declaration=declaration.to_json())
    report = asyncio.run(EvaluationService(
        PgRunLifecycle(connector(env, "rf_worker")), PgGradingStore(connector(env, "rf_grader")), runner()
    ).execute(ctx, run_id))
    assert report["decision_inputs"]["verdict"] == "INCONCLUSIVE"
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT state FROM eval_runs WHERE id = %s", (run_id,)).fetchone()[0] == "INCONCLUSIVE"
        effects = {r[0] for r in c.execute(
            "SELECT c.effect_class FROM contract_revision_capabilities x JOIN capabilities c"
            " ON c.tenant_id = x.tenant_id AND c.id = x.capability_id WHERE x.tenant_id = %s"
            " AND x.contract_revision_id = %s", (seed.tenant, seed.contract_rev))}
    assert effects == {"WRITE"}  # the contract revision under test binds a WRITE capability

    activator = cli.run(["ensure-scoped-member", "--profile", "ci", "--issuer", ISSUER, "--workspace", slug,
                         "--role", "activator", "--dex-user-id", str(uuid.uuid4()),
                         "--resource-id", str(seed.contract), "--ttl-minutes", "30"], e)
    store = ActivationApiStore(connect_api(env))
    who = Caller(seed.tenant, uuid.UUID(activator["principal_id"]), "req-gov-test")
    with pytest.raises(StoreError) as refused:  # authorized by its grant, refused on the evidence
        store.publish(who, f"key-{uuid.uuid4().hex}", activate_body(seed, run_id))
    assert refused.value.code == "EVIDENCE_INCOMPLETE" and "RUN_STATE_INCONCLUSIVE" in refused.value.message
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT count(*) FROM activations WHERE tenant_id = %s AND contract_revision_id = %s"
                         " AND status = 'ACTIVE'", (seed.tenant, seed.contract_rev)).fetchone()[0] == 0


def test_the_committed_evidence_keeps_the_write_gate_closed_for_every_required_test() -> None:
    result = check_write_gate(EVIDENCE)
    assert result.is_open is False and result.verified == ()
    assert {r.split(":")[0] for r in result.reasons} == set(REQUIRED_TESTS)


def test_a_worker_that_asks_for_write_dispatch_stops_at_the_closed_gate() -> None:
    env = {worker_composition.WRITE_ENABLE_ENV: "true", worker_composition.WRITE_EVIDENCE_ENV: str(EVIDENCE)}
    with pytest.raises(WriteGateClosed) as closed:
        worker_composition.resolve_write_gate(env)
    assert len(closed.value.reasons) == len(REQUIRED_TESTS)

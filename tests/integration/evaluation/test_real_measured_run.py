"""Dev and holdout evaluation under the declared v2 thresholds with the REAL measurement set (B3-04, B3-08).

Skipped unless RELAYFORGE_EVAL_MEASUREMENTS_DIR names a directory written by `scripts/eval/collect_measurements.py
collect` on the commit under evaluation. The set is verified by `load_measurement_set` (every value re-derived
from the stored JUnit and report files, the commit bound to the measured one). The test asserts no verdict in
advance: it records what the engine decided (RELAYFORGE_EVAL_RESULTS_OUT names the file) and then asserts the
one outcome that must hold whatever the verdict is: the committed dataset records no independent review, so an
activation of the holdout run is refused.
"""

import asyncio
import json
import os
from pathlib import Path

import pytest
from evaldb import (
    SPLIT_DEV,
    SPLIT_HOLDOUT,
    activation_stores,
    connector,
    ctx_of,
    in_future,
    prepare_world,
    register,
)
from evalharness import EVALS, runner

from relayforge.application.activation import EvidenceNotEligible
from relayforge.application.evaluation import EvaluationService
from relayforge.infrastructure.activation import PublishRequest
from relayforge.infrastructure.evaluation import (
    PgEvalAdmin,
    PgGradingStore,
    PgRunLifecycle,
    load_declared_thresholds,
)
from relayforge.infrastructure.evaluation.measurements import load_measurement_set

pytestmark = pytest.mark.requires_db

DIRECTORY = os.environ.get("RELAYFORGE_EVAL_MEASUREMENTS_DIR", "")
OUT = os.environ.get("RELAYFORGE_EVAL_RESULTS_OUT", "")


def execute(env, tenant, dataset, split, thresholds, declaration, external, attestation):  # type: ignore[no-untyped-def]
    ctx = ctx_of(tenant, tenant.maker)
    run_id = PgEvalAdmin(connector(env, "rf_api")).create_run(
        ctx, dataset_id=dataset, contract_revision_id=tenant.contract_rev, requested_by=tenant.maker,
        thresholds=thresholds, splits=(split,), candidate_config={"mode": "deterministic-shadow-path"},
        runtime_version="python-3.11-test", threshold_declaration=declaration.to_json(),
        external_measurements=external, measurement_attestation=attestation)
    service = EvaluationService(PgRunLifecycle(connector(env, "rf_worker")),
                                PgGradingStore(connector(env, "rf_grader")), runner())
    return run_id, asyncio.run(service.execute(ctx, run_id))


def summary(report):  # type: ignore[no-untyped-def]
    return {
        "verdict": report["decision_inputs"]["verdict"],
        "reasons": report["decision_inputs"]["reasons"],
        "counts": report["counts"],
        "baseline": report["baseline_comparison"],
        "skipped": len(report["skipped"]),
        "metrics": {m["name"]: {"numerator": m["numerator"], "denominator": m["denominator"],
                                "unknown": m["unknown_flag"]} for m in report["metrics"]},
        "threshold_results": {t["metric"]: t["result"] for t in report["decision_inputs"]["threshold_results"]},
    }


@pytest.mark.skipif(not DIRECTORY, reason="RELAYFORGE_EVAL_MEASUREMENTS_DIR is not set")
def test_dev_then_holdout_with_the_real_measurements_and_an_activation_that_must_be_refused(env, fresh):  # type: ignore[no-untyped-def]
    tenant = prepare_world(env, fresh)
    commit = json.loads((Path(DIRECTORY) / "measurements.json").read_text())["commit_sha"]
    external, attestation = load_measurement_set(Path(DIRECTORY), app_version=commit)
    thresholds, declaration = load_declared_thresholds(EVALS / "thresholds.v2.json",
                                                       EVALS / "thresholds.v2.declaration.json")
    dataset = register(env, tenant, reviewed=False)
    results = {"measured_commit": commit, "declared_at": declaration.declared_at,
               "threshold_hash": declaration.threshold_hash, "grader_hash": declaration.grader_hash,
               "measurements": {k: {a: v.get(a) for a in ("numerator", "denominator", "source_ref")}
                                for k, v in sorted(external.items())}}
    runs = {}
    for split in (SPLIT_DEV, SPLIT_HOLDOUT):  # dev first, then holdout, as the declared flow requires
        run_id, report = execute(env, tenant, dataset, split, thresholds, declaration, external, attestation)
        runs[split] = run_id
        results[split.lower()] = summary(report)
    if OUT:
        Path(OUT).write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    print("MEASURED", json.dumps(results, sort_keys=True))
    api, _ = activation_stores(env)
    with pytest.raises(EvidenceNotEligible) as refused:
        api.publish(ctx_of(tenant, tenant.checker), PublishRequest(tenant.contract_rev, runs[SPLIT_HOLDOUT], in_future()))
    assert "NO_INDEPENDENT_REVIEWER" in refused.value.reasons
    print("ACTIVATION REFUSED", refused.value.reasons)

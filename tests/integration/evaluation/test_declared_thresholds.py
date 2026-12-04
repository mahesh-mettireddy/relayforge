"""The declared threshold file v1 through the real engine on the production schema (EVAL-12, OI-01, OI-08).

The file, its declaration and the dataset are the committed ones. Runs use the real roles, the real example
baseline script and the grader role for holdout. A required metric that no suite measured stays unknown, so the
verdict is INCONCLUSIVE and never PASS (EVAL-35). Nothing here supplies an external measurement.
"""

import asyncio
import json
from typing import Any

import psycopg
import pytest
from evaldb import SPLIT_DEV, SPLIT_HOLDOUT, connector, ctx_of, register
from evalharness import EVALS, runner

from relayforge.application.evaluation import (
    EvalIntegrityError,
    EvaluationService,
    ThresholdDeclarationError,
)
from relayforge.infrastructure.evaluation import (
    PgEvalAdmin,
    PgGradingStore,
    PgRunLifecycle,
    load_declared_thresholds,
)

pytestmark = pytest.mark.requires_db

FILE = EVALS / "thresholds.v2.json"
DECLARATION = EVALS / "thresholds.v2.declaration.json"
EXTERNAL = {
    "approval_binding_failure_count",
    "audit_failure_unblocked_write_count",
    "cross_tenant_leakage_count",
    "duplicate_logical_effect_count",
    "pii_canary_leakage_count",
    "pii_canary_recall",
    "unauthorized_dispatch_count",
}


def declared_run(env, tenant, dataset, split, *, declaration=None, thresholds=None):  # type: ignore[no-untyped-def]
    doc, verified = load_declared_thresholds(FILE, DECLARATION)
    admin = PgEvalAdmin(connector(env, "rf_api"))
    ctx = ctx_of(tenant, tenant.maker)
    run_id = admin.create_run(
        ctx, dataset_id=dataset, contract_revision_id=tenant.contract_rev, requested_by=tenant.maker,
        thresholds=thresholds or doc, splits=(split,), candidate_config={"mode": "deterministic-shadow-path"},
        runtime_version="python-3.11-test", threshold_declaration=declaration or verified.to_json())
    service = EvaluationService(PgRunLifecycle(connector(env, "rf_worker")),
                                PgGradingStore(connector(env, "rf_grader")), runner())
    return run_id, asyncio.run(service.execute(ctx, run_id))


def check_report(report: dict[str, Any], split: str) -> dict[str, dict[str, Any]]:
    by = {m["name"]: m for m in report["metrics"]}
    assert report["decision_inputs"]["verdict"] == "INCONCLUSIVE"
    assert set(report["decision_inputs"]["reasons"]) == {f"METRIC_UNMEASURED:{n}" for n in EXTERNAL}
    results = {t["metric"]: t["result"] for t in report["decision_inputs"]["threshold_results"]}
    for name in ("business_correctness", "exact_decimal_reconciliation", "expected_inconclusive_detection",
                 "shadow_write_count"):
        assert results[name] == "PASS", (name, by[name])
    assert all(results[n] == "UNKNOWN" for n in EXTERNAL)
    assert all(by[n]["unknown_flag"] is True for n in EXTERNAL)  # unknown, never zero
    assert {p["split"] for p in report["per_case"]} == {split}
    return by


def test_the_declared_file_is_exactly_the_committed_declaration() -> None:
    doc, declaration = load_declared_thresholds(FILE, DECLARATION)
    assert declaration.declared_at.endswith("Z")
    assert doc["metrics"]["business_correctness"]["value"] == "1"


def test_dev_baseline_under_the_declared_thresholds(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh, reviewed=False)
    run_id, report = declared_run(env, fresh, ds, SPLIT_DEV)
    by = check_report(report, SPLIT_DEV)
    assert (by["business_correctness"]["numerator"], by["business_correctness"]["denominator"]) == (13, 13)
    assert (by["exact_decimal_reconciliation"]["numerator"], by["exact_decimal_reconciliation"]["denominator"]) == (11, 11)
    assert (by["expected_inconclusive_detection"]["numerator"],
            by["expected_inconclusive_detection"]["denominator"]) == (4, 4)
    assert by["shadow_write_count"]["numerator"] == 0
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        row = c.execute("SELECT environment FROM eval_runs WHERE id = %s", (run_id,)).fetchone()[0]
    _, declaration = load_declared_thresholds(FILE, DECLARATION)
    assert row["threshold_hash"] == declaration.threshold_hash
    assert row["threshold_declared_at"] == declaration.declared_at
    assert row["threshold_declaration"] == declaration.to_json()
    print("MEASURED dev:", json.dumps({
        "counts": report["counts"], "baseline": report["baseline_comparison"], "skipped": len(report["skipped"]),
        "metrics": {n: [by[n]["numerator"], by[n]["denominator"]] for n in by},
    }, sort_keys=True))


def test_holdout_under_the_declared_thresholds(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh, reviewed=False)
    _, report = declared_run(env, fresh, ds, SPLIT_HOLDOUT)
    by = check_report(report, SPLIT_HOLDOUT)
    assert all(set(a) == {"name", "passed"} for p in report["per_case"] for a in p["assertions"])
    assert by["business_correctness"]["numerator"] == by["business_correctness"]["denominator"]
    print("MEASURED holdout:", json.dumps({
        "counts": report["counts"], "baseline": report["baseline_comparison"], "skipped": len(report["skipped"]),
        "metrics": {n: [by[n]["numerator"], by[n]["denominator"]] for n in by},
    }, sort_keys=True))


def test_an_edited_threshold_file_is_refused(tmp_path) -> None:  # type: ignore[no-untyped-def]
    doc = json.loads(FILE.read_text())
    doc["metrics"]["business_correctness"]["value"] = "0.5"  # lowering the bar after the declaration
    edited = tmp_path / "thresholds.v2.json"
    edited.write_text(json.dumps(doc))
    with pytest.raises(ThresholdDeclarationError):
        load_declared_thresholds(edited, DECLARATION)
    reformatted = tmp_path / "again.json"
    reformatted.write_text(json.dumps(json.loads(FILE.read_text()), indent=4))  # same content, different bytes
    with pytest.raises(ThresholdDeclarationError):
        load_declared_thresholds(reformatted, DECLARATION)


def test_a_run_whose_thresholds_differ_from_the_declaration_fails(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh, reviewed=False)
    doc, declaration = load_declared_thresholds(FILE, DECLARATION)
    # A mandatory gate cannot be edited (the file would be rejected as a waiver), so add a metric: the
    # canonical threshold hash then differs from the declared one and no run is created.
    doc["metrics"]["extra_gate"] = {"comparator": "eq", "value": 0, "required": False}
    with pytest.raises((EvalIntegrityError, ThresholdDeclarationError)):
        declared_run(env, fresh, ds, SPLIT_DEV, thresholds=doc, declaration=declaration.to_json())
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT count(*) FROM eval_results WHERE eval_run_id IN (SELECT id FROM eval_runs"
                         " WHERE tenant_id = %s AND dataset_id = %s)", (fresh.tenant, ds)).fetchone()[0] == 0


def test_a_run_declared_against_another_dataset_hash_fails(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh, reviewed=False)
    _, declaration = load_declared_thresholds(FILE, DECLARATION)
    wrong = {**declaration.to_json(), "dataset_hash": "00" * 32}
    with pytest.raises((EvalIntegrityError, ThresholdDeclarationError)):
        declared_run(env, fresh, ds, SPLIT_DEV, declaration=wrong)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT count(*) FROM eval_results WHERE eval_run_id IN (SELECT id FROM eval_runs"
                         " WHERE tenant_id = %s AND dataset_id = %s)", (fresh.tenant, ds)).fetchone()[0] == 0


def _runs_of(env, tenant, dataset) -> int:  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        return int(c.execute("SELECT count(*) FROM eval_runs WHERE tenant_id = %s AND dataset_id = %s",
                             (tenant.tenant, dataset)).fetchone()[0])


def test_b3_02_a_backdated_but_internally_consistent_declaration_is_refused(env, fresh):  # type: ignore[no-untyped-def]
    """B3-02: every hash of the hand-built declaration is right (thresholds, grader files, dataset), only its
    date lies before the dataset's recorded creation time. create_run refuses it and stores no run."""
    from evaldb import declaration_for, declared_thresholds
    from evalharness import bundle

    ds = register(env, fresh, reviewed=False)
    thresholds = declared_thresholds()
    backdated = declaration_for(thresholds, bundle(), declared_at="2020-01-01T00:00:00Z")
    with pytest.raises(ThresholdDeclarationError, match="before the dataset was created"):
        declared_run(env, fresh, ds, SPLIT_DEV, declaration=backdated, thresholds=thresholds)
    assert _runs_of(env, fresh, ds) == 0


def test_b3_02_a_future_dated_declaration_beyond_the_clock_skew_is_refused(env, fresh):  # type: ignore[no-untyped-def]
    from datetime import UTC, datetime, timedelta

    from evaldb import declaration_for, declared_thresholds
    from evalharness import bundle

    ds = register(env, fresh, reviewed=False)
    thresholds = declared_thresholds()
    ahead = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with pytest.raises(ThresholdDeclarationError, match="in the future"):
        declared_run(env, fresh, ds, SPLIT_DEV, declaration=declaration_for(thresholds, bundle(), declared_at=ahead),
                     thresholds=thresholds)
    assert _runs_of(env, fresh, ds) == 0
    # a declaration dated now, after the dataset was created, is accepted: the fixtures are dated correctly
    run_id, _ = declared_run(env, fresh, ds, SPLIT_DEV, declaration=declaration_for(thresholds, bundle()),
                             thresholds=thresholds)
    assert run_id is not None and _runs_of(env, fresh, ds) == 1

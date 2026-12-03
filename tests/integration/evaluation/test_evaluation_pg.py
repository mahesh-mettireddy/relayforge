"""Evaluation on the production schema as the real roles (TASK-28, T03, T23, T06).

Holdout isolation is tested with the roles themselves: rf_api and rf_worker get zero holdout rows whatever they
set, rf_grader sees them. Runs use the real example baseline script, the real compute adapter and the dataset
under `evals/`. Synthetic data only.
"""

import asyncio
import json

import psycopg
import pytest
from evaldb import (
    SPLIT_DEV,
    SPLIT_HOLDOUT,
    connector,
    ctx_of,
    declared_thresholds,
    register,
    run_eval,
    shipped_thresholds,
)
from evalharness import bundle, runner
from psycopg import errors

from relayforge.application.evaluation import EvalIntegrityError, EvaluationService
from relayforge.domain.errors import StateConflict
from relayforge.infrastructure.evaluation import PgEvalAdmin, PgGradingStore, PgRunLifecycle

pytestmark = pytest.mark.requires_db


def _count(env, role, tenant, sql, params=()):  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn[role]) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant.tenant),))
        return c.execute(sql, params).fetchone()[0]


def test_holdout_cases_are_invisible_to_api_and_worker_and_visible_to_the_grader(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh)
    b = bundle()
    holdout = sum(1 for c in b.cases if c.split == SPLIT_HOLDOUT)
    dev = len(b.cases) - holdout
    for role in ("rf_api", "rf_worker"):
        assert _count(env, role, fresh, "SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT'") == 0
        assert _count(env, role, fresh, "SELECT count(*) FROM eval_cases WHERE dataset_id = %s", (ds,)) == dev
        with psycopg.connect(env.dsn[role]) as c:  # a session setting is not the gate (A2-13)
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
            c.execute("SELECT set_config('app.holdout_access', 'on', false)")
            assert c.execute("SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT'").fetchone()[0] == 0
    seen = _count(env, "rf_grader", fresh, "SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT' AND dataset_id = %s", (ds,))
    assert seen == holdout


def test_holdout_inputs_and_expected_values_are_not_readable_through_other_tables(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh)
    run_id, _ = run_eval(env, fresh, ds, thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,))
    probes = ("H-111", "600.50", "SV1", "K5")  # values that only the holdout snapshots and oracle contain
    for role in ("rf_api", "rf_worker"):
        with psycopg.connect(env.dsn[role]) as c:
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
            blobs = " ".join(bytes(r[0]).decode() for r in c.execute("SELECT content FROM artifact_blobs"))
            results = json.dumps([r[0] for r in c.execute("SELECT metrics FROM eval_results")])
            run = json.dumps(c.execute("SELECT summary FROM eval_runs WHERE id = %s", (run_id,)).fetchone()[0])
            for p in probes:
                assert p not in blobs and p not in results and p not in run, (role, p)
            # Rows exist, but the join to the hidden cases returns nothing for the worker and the API.
            joined = c.execute("SELECT count(*) FROM eval_results r JOIN eval_cases c ON c.id = r.case_id "
                               "WHERE r.eval_run_id = %s", (run_id,)).fetchone()[0]
            assert joined == 0


def test_only_the_grader_can_write_results_and_nobody_can_edit_a_declared_run(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh)
    run_id, _ = run_eval(env, fresh, ds, thresholds=declared_thresholds(), splits=(SPLIT_DEV,))
    for role in ("rf_api", "rf_worker"):
        with psycopg.connect(env.dsn[role]) as c:
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
            with pytest.raises(errors.InsufficientPrivilege):
                c.execute("INSERT INTO eval_results (tenant_id, id, eval_run_id, case_id, outcome, metrics) "
                          "SELECT tenant_id, gen_random_uuid(), eval_run_id, case_id, 'PASS', '{}' FROM eval_results LIMIT 1")
    for role, col in (("rf_worker", "environment"), ("rf_worker", "config_hash"), ("rf_grader", "state"),
                      ("rf_api", "environment")):
        with psycopg.connect(env.dsn[role]) as c:
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
            with pytest.raises(errors.InsufficientPrivilege):
                c.execute(f"UPDATE eval_runs SET {col} = {col} WHERE id = %s", (run_id,))


def test_dev_run_with_the_shipped_thresholds_is_blocked_and_reports_denominators(env, fresh):  # type: ignore[no-untyped-def]
    """The shipped threshold file leaves the business-correctness threshold undefined (OI-08)."""
    ds = register(env, fresh)
    run_id, report = run_eval(env, fresh, ds, thresholds=shipped_thresholds(), splits=(SPLIT_DEV,))
    assert report["decision_inputs"]["verdict"] == "BLOCKED_THRESHOLD_UNDEFINED"
    by = {m["name"]: m for m in report["metrics"]}
    assert by["business_correctness"]["unknown_flag"] is False
    assert (by["business_correctness"]["numerator"], by["business_correctness"]["denominator"]) == (13, 13)
    assert (by["expected_inconclusive_detection"]["numerator"], by["expected_inconclusive_detection"]["denominator"]) == (4, 4)
    assert by["shadow_write_count"]["numerator"] == 0
    assert by["pii_canary_recall"]["unknown_flag"] is True  # unknown, never zero (EVAL-35)
    assert {s["category"] for s in report["skipped"]} == {"EVAL-C07", "EVAL-C08", "EVAL-C09", "EVAL-C12"}
    assert report["baseline_comparison"]["agreement_alone_yields_pass"] is False
    assert report["counts"]["pass"] == 13 and report["counts"]["inconclusive"] == 4
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        state, writes = c.execute("SELECT state, write_count FROM eval_runs WHERE id = %s", (run_id,)).fetchone()
        assert (state, writes) == ("COMPLETED", 0)
    print("MEASURED dev:", json.dumps({"counts": report["counts"], "baseline": report["baseline_comparison"]}))


def test_holdout_run_graded_by_the_grader_role_passes_declared_thresholds(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh)
    run_id, report = run_eval(env, fresh, ds, thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,))
    assert report["decision_inputs"]["verdict"] == "PASS"
    by = {m["name"]: m for m in report["metrics"]}
    assert (by["business_correctness"]["numerator"], by["business_correctness"]["denominator"]) == (10, 10)
    assert (by["expected_inconclusive_detection"]["numerator"], by["expected_inconclusive_detection"]["denominator"]) == (5, 5)
    assert all(p["split"] == SPLIT_HOLDOUT for p in report["per_case"])
    assert all(set(a) == {"name", "passed"} for p in report["per_case"] for a in p["assertions"])
    print("MEASURED holdout:", json.dumps({"counts": report["counts"], "baseline": report["baseline_comparison"]}))


def test_a_run_over_a_tampered_dataset_binding_fails_and_produces_no_verdict(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh)
    admin = PgEvalAdmin(connector(env, "rf_api"))
    run_id = admin.create_run(
        ctx_of(fresh, fresh.maker), dataset_id=ds, contract_revision_id=fresh.contract_rev, requested_by=fresh.maker,
        thresholds=declared_thresholds(), splits=(SPLIT_DEV,), candidate_config={}, runtime_version="t")
    with psycopg.connect(env.dsn["rf_admin"]) as c:  # the owner of the tables forges the declared dataset hash
        c.execute("UPDATE eval_runs SET dataset_hash = %s WHERE id = %s", (b"\x01" * 32, run_id))
        c.commit()
    service = EvaluationService(PgRunLifecycle(connector(env, "rf_worker")), PgGradingStore(connector(env, "rf_grader")),
                                runner())
    with pytest.raises(EvalIntegrityError):
        asyncio.run(service.execute(ctx_of(fresh, fresh.maker), run_id))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        assert c.execute("SELECT state, summary FROM eval_runs WHERE id = %s", (run_id,)).fetchone() == ("FAILED", None)
        assert c.execute("SELECT count(*) FROM eval_results WHERE eval_run_id = %s", (run_id,)).fetchone()[0] == 0


def test_changed_thresholds_after_declaration_are_detected(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh)
    admin = PgEvalAdmin(connector(env, "rf_api"))
    run_id = admin.create_run(
        ctx_of(fresh, fresh.maker), dataset_id=ds, contract_revision_id=fresh.contract_rev, requested_by=fresh.maker,
        thresholds=declared_thresholds(), splits=(SPLIT_DEV,), candidate_config={}, runtime_version="t")
    with psycopg.connect(env.dsn["rf_admin"]) as c:  # an owner lowers the bar after the run was declared
        c.execute("UPDATE eval_runs SET environment = jsonb_set(environment, '{thresholds,metrics,business_correctness,value}', '\"0\"') "
                  "WHERE id = %s", (run_id,))
        c.commit()
    service = EvaluationService(PgRunLifecycle(connector(env, "rf_worker")), PgGradingStore(connector(env, "rf_grader")),
                                runner())
    with pytest.raises(EvalIntegrityError):
        asyncio.run(service.execute(ctx_of(fresh, fresh.maker), run_id))


def test_a_finished_run_cannot_be_executed_again(env, fresh):  # type: ignore[no-untyped-def]
    ds = register(env, fresh)
    run_id, _ = run_eval(env, fresh, ds, thresholds=declared_thresholds(), splits=(SPLIT_DEV,))
    service = EvaluationService(PgRunLifecycle(connector(env, "rf_worker")), PgGradingStore(connector(env, "rf_grader")),
                                runner())
    with pytest.raises(StateConflict):
        asyncio.run(service.execute(ctx_of(fresh, fresh.maker), run_id))


def test_dataset_versions_are_immutable_and_cannot_be_registered_twice(env, fresh):  # type: ignore[no-untyped-def]
    register(env, fresh)
    with pytest.raises(errors.UniqueViolation):
        register(env, fresh)
    with psycopg.connect(env.dsn["rf_admin"]) as c, pytest.raises(errors.IntegrityConstraintViolation):
        c.execute("UPDATE eval_cases SET expected = '{}' WHERE tenant_id = %s", (fresh.tenant,))

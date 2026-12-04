"""Evaluation service (TASK-28): run a dataset's cases through the deterministic shadow path and grade them.

Order of one execution:
  1. Load the run header (worker role). Verify what was declared before the run: the configuration hash, the
     threshold hash and the grader hash (EVAL-12, EVAL-20).
  2. Load the dataset through the grader role and verify its content hash (EVAL-03). Holdout cases exist
  only on
     this path (EVAL-06).
  3. For each case of the selected splits: run the shadow path, grade against the independent expected result,
     store the result. Cases that need a component outside the shadow path are listed as skipped, not graded.
  4. Recompute the verdict from the stored results and write the report summary.
A failed integrity check ends the run FAILED and raises. It never produces a verdict.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from relayforge.application.evaluation.dataset import dataset_content_hash
from relayforge.application.evaluation.declaration import ThresholdDeclarationError, parse, require_current
from relayforge.application.evaluation.grading import GRADER_VERSION, grade_case, grader_hash
from relayforge.application.evaluation.model import (
    EXECUTOR_EXTERNAL,
    SPLIT_HOLDOUT,
    SPLITS,
    CaseGrade,
    CaseOutcome,
    Verdict,
)
from relayforge.application.evaluation.ports import (
    CaseRunner,
    GradingStore,
    RunHeader,
    RunLifecycle,
    StoredCase,
)
from relayforge.application.evaluation.verdict import ResultFacts, evaluate_run, threshold_hash
from relayforge.domain.errors import DomainError, StateConflict
from relayforge.domain.hashing import canonical_json
from relayforge.domain.ids import TenantContext

RUNNER_ERROR = "RUNNER_ERROR"

NOT_TESTED = (
    "Categories EVAL-C07, C08, C09 and C12 need policy, model or approval components. They are covered "
    "by the T06, "
    "T07, T09 and T04 suites and are not graded by this executor.",
    "EVAL-C06 late-record classification by a contract cut-off rule: the contract defines no such rule "
    "yet. Only the "
    "changed-snapshot behaviour is graded.",
    "Metrics EVAL-M02 to M04 and M06 to M08 are not measured by this executor and are reported as unknown.",
    "Live connectors, other SQL dialects, load levels and model behaviour.",
)
LIMITATIONS = (
    "A finite synthetic case set does not prove universal correctness.",
    "The baseline is the legacy process and may be wrong. Agreement with it is not correctness.",
    "Expected outcomes were authored by hand from the stated business rules. Reviewer independence is "
    "not machine checked.",
)


class EvalIntegrityError(DomainError):
    err_code = "EVAL_INTEGRITY"


def config_hash_of(environment: Mapping[str, Any]) -> bytes:
    return hashlib.sha256(b"relayforge.eval.config.v1\x00" + canonical_json(environment)).digest()


def declared_environment(
    *,
    thresholds: Mapping[str, Any],
    splits: tuple[str, ...],
    candidate_config: Mapping[str, Any],
    declared_at: str,
    external_measurements: Mapping[str, Any] | None = None,
    runtime_version: str,
    threshold_declaration: Mapping[str, Any] | None = None,
    measurement_attestation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The document stored in `eval_runs.environment` when the run is created. Nothing roles can
    update later."""
    if not splits or any(s not in SPLITS for s in splits):
        raise ValueError("splits are TRAIN_DEV and HOLDOUT")
    declared_time = threshold_declaration["declared_at"] if threshold_declaration else declared_at
    env: dict[str, Any] = {
        "thresholds": dict(thresholds),
        "threshold_hash": threshold_hash(thresholds).hex(),
        # With a declaration, the time that matters is when the thresholds were declared, not the run.
        "threshold_declared_at": declared_time,
        "splits": list(splits),
        "grader_version": GRADER_VERSION,
        "candidate_config": dict(candidate_config),
        "external_measurements": dict(external_measurements or {}),
        "runtime_version": runtime_version,
        "mode": "offline-shadow-path",
    }
    if threshold_declaration is not None:
        env["threshold_declaration"] = dict(threshold_declaration)
    if measurement_attestation is not None:
        # The verified measurement set the external metrics came from: hashes, commit, cleanliness (B3-04).
        env["measurement_attestation"] = dict(measurement_attestation)
    return env


def _verify(header: RunHeader, dataset_hash: bytes, stored_hash: bytes) -> None:
    env = header.environment
    if header.state not in ("QUEUED", "RUNNING"):
        raise StateConflict(f"eval run is {header.state}")
    if config_hash_of(env) != header.config_hash:
        raise EvalIntegrityError("run configuration differs from the declared config hash")
    if threshold_hash(env["thresholds"]).hex() != env["threshold_hash"]:
        raise EvalIntegrityError("thresholds changed after the run was declared (EVAL-12)")
    if header.grader_hash != grader_hash():
        raise EvalIntegrityError("grader differs from the grader hash declared for the run")
    declaration = env.get("threshold_declaration")
    if declaration is None:
        raise EvalIntegrityError("the run has no threshold declaration (EVAL-12)")
    try:
        # Every declared hash must still hold, and only the current schema 2 declaration is accepted.
        require_current(parse(declaration), thresholds=env["thresholds"], dataset_hash=header.dataset_hash)
    except ThresholdDeclarationError as exc:
        raise EvalIntegrityError(str(exc)) from exc
    if dataset_hash != header.dataset_hash or stored_hash != header.dataset_hash:
        raise EvalIntegrityError("dataset content differs from the declared version (EVAL-03)")


class EvaluationService:
    def __init__(self, lifecycle: RunLifecycle, grading: GradingStore, runner: CaseRunner) -> None:
        self._life = lifecycle
        self._grading = grading
        self._runner = runner

    async def execute(self, ctx: TenantContext, run_id: Any) -> dict[str, Any]:
        header = self._life.load(ctx, run_id)
        if header.state == "QUEUED":
            self._life.mark_running(ctx, run_id)
        dataset = self._grading.load_dataset(ctx, header.dataset_id)
        effects_before = self._life.count_write_effects(ctx)
        recomputed = dataset_content_hash(
            dataset.name,
            dataset.version_no,
            dataset.designation,
            dataset.provenance,
            dataset.data_handling,
            [c.spec for c in dataset.cases],
        )
        try:
            _verify(header, recomputed, dataset.content_hash)
        except (EvalIntegrityError, StateConflict):
            if header.state in ("QUEUED", "RUNNING"):
                self._life.finish(ctx, run_id, "FAILED", 0)
            raise
        splits = tuple(header.environment["splits"])
        selected = sorted((c for c in dataset.cases if c.spec.split in splits), key=lambda c: c.spec.case_key)
        done = {r.case_key for r in self._grading.load_results(ctx, run_id)}
        skipped: list[dict[str, str]] = []
        for case in selected:
            if case.spec.executor == EXECUTOR_EXTERNAL:
                skipped.append(
                    {
                        "case_id": case.spec.case_key,
                        "category": case.spec.category,
                        "reason": case.spec.external_note or "needs a component outside the shadow path",
                    }
                )
                continue
            if case.spec.case_key in done:
                continue  # resumed run: a stored result is never overwritten (unique per run and case)
            await self._run_one(ctx, run_id, case)
        observed = max(0, self._life.count_write_effects(ctx) - effects_before)
        report = self.report(ctx, run_id, header, dataset.name, dataset.version_no, skipped, observed)
        verdict = report["decision_inputs"]["verdict"]
        self._grading.write_summary(ctx, run_id, report)
        state = "INCONCLUSIVE" if verdict == Verdict.INCONCLUSIVE.value else "COMPLETED"
        self._life.finish(ctx, run_id, state, int(report["write_count"]))
        return report

    async def _run_one(self, ctx: TenantContext, run_id: Any, case: StoredCase) -> None:
        try:
            obs = await self._runner.run(case.spec)
            grade = grade_case(case.spec, obs)
        except Exception:  # noqa: BLE001  a runner failure is a stored ERROR, not an aborted run
            grade = CaseGrade(CaseOutcome.ERROR, RUNNER_ERROR)
        self._grading.record_result(ctx, run_id, case, grade)

    def report(
        self,
        ctx: TenantContext,
        run_id: Any,
        header: RunHeader,
        dataset_name: str,
        version_no: int,
        skipped: list[dict[str, str]],
        observed_effects: int = 0,
    ) -> dict[str, Any]:
        """EVALUATION_SPEC section 10, rebuilt from stored results. Holdout results carry no expected
        values."""
        results = self._grading.load_results(ctx, run_id)
        facts = [ResultFacts.from_row(r.outcome, r.metrics) for r in results]
        env = header.environment
        case_writes = sum(f.write_calls for f in facts)
        write_count = case_writes + observed_effects
        verdict = evaluate_run(
            facts, env["thresholds"], env.get("external_measurements"), run_write_count=write_count
        )
        per_case = [
            {
                "case_id": r.case_key,
                "split": r.metrics["split"],
                "category": r.metrics["category"],
                "outcome": r.outcome,
                "reason_code": r.reason_code,
                "assertions": r.metrics["assertions"],
                "legacy_agreement": r.metrics["legacy_agreement"],
                "baseline_correct": r.metrics["baseline_correct"],
                "shadow_reason_codes": r.metrics["shadow_reason_codes"],
                "write_calls": r.metrics.get("write_calls"),
            }
            for r in sorted(results, key=lambda r: r.case_key)
        ]
        shadow = [p for p in per_case if p["legacy_agreement"] is not None]
        base = [p for p in per_case if p["baseline_correct"] is not None]
        return {
            "schema_version": 1,
            "run_id": str(run_id),
            "mode": "offline",
            "dataset": dataset_name,
            "dataset_version": version_no,
            "splits": env["splits"],
            "hashes": {
                "dataset_hash": header.dataset_hash.hex(),
                "grader_hash": header.grader_hash.hex(),
                "config_hash": header.config_hash.hex(),
                "threshold_hash": env["threshold_hash"],
            },
            "grader_version": env["grader_version"],
            "threshold_declared_at": env["threshold_declared_at"],
            "environment": {"runtime_version": env["runtime_version"], "mode": env["mode"]},
            "coverage": {
                "required": env["thresholds"]["required_categories"],
                "missing": list(verdict.missing_categories),
            },
            "counts": dict(verdict.counts),
            "metrics": [m.to_dict() for m in verdict.metrics],
            "per_case": per_case,
            "baseline_comparison": {
                "caveat": "The baseline may be wrong. Agreement between baseline and candidate is not "
                "correctness.",
                "baseline_correct_vs_expected": {
                    "numerator": sum(1 for p in base if p["baseline_correct"]),
                    "denominator": len(base),
                },
                "baseline_agrees_with_candidate": {
                    "numerator": sum(1 for p in shadow if p["legacy_agreement"]),
                    "denominator": len(shadow),
                },
                "agreement_alone_yields_pass": False,
            },
            "skipped": skipped,
            "not_tested": list(NOT_TESTED),
            "known_limitations": list(LIMITATIONS),
            "decision_inputs": {
                "verdict": verdict.verdict.value,
                "reasons": list(verdict.reasons),
                "threshold_results": [dict(t) for t in verdict.threshold_results],
            },
            "write_count": write_count,
            "observed_write_attempts": observed_effects,
            "holdout_expected_included": False if SPLIT_HOLDOUT in env["splits"] else None,
        }

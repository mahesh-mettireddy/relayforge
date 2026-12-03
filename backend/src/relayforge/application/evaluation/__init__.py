"""Evidence engine: independent grading, thresholds and run verdicts (TASK-28)."""

from relayforge.application.evaluation.dataset import DatasetBundle, DatasetError, build_bundle
from relayforge.application.evaluation.declaration import ThresholdDeclaration, ThresholdDeclarationError
from relayforge.application.evaluation.grading import GRADER_VERSION, grade_case, grader_hash
from relayforge.application.evaluation.model import (
    CaseGrade,
    CaseOutcome,
    CaseSpec,
    Observation,
    OutcomeClass,
    RunVerdict,
    Verdict,
)
from relayforge.application.evaluation.service import (
    EvalIntegrityError,
    EvaluationService,
    config_hash_of,
    declared_environment,
)
from relayforge.application.evaluation.verdict import ResultFacts, evaluate_run, threshold_hash

__all__ = [
    "GRADER_VERSION",
    "CaseGrade",
    "CaseOutcome",
    "CaseSpec",
    "DatasetBundle",
    "DatasetError",
    "EvalIntegrityError",
    "EvaluationService",
    "Observation",
    "ThresholdDeclaration",
    "ThresholdDeclarationError",
    "OutcomeClass",
    "ResultFacts",
    "RunVerdict",
    "Verdict",
    "build_bundle",
    "config_hash_of",
    "declared_environment",
    "evaluate_run",
    "grade_case",
    "grader_hash",
    "threshold_hash",
]

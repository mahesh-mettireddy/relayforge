"""Eligibility of an evaluation run as activation evidence (EVAL-12, EVAL-23, EVAL-26, STM-V-01). Pure.

The verdict is recomputed from the stored case results and the thresholds frozen in the run, so a cached
summary
is never trusted. Agreement with the legacy baseline does not appear here: a run is eligible only when its
verdict is PASS against the independent expected outcomes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from relayforge.application.activation.errors import EvidenceNotEligible
from relayforge.application.evaluation.model import SPLIT_HOLDOUT, RunVerdict, Verdict
from relayforge.application.evaluation.service import config_hash_of
from relayforge.application.evaluation.verdict import ResultFacts, evaluate_run, threshold_hash

ELIGIBLE_KINDS = (
    "OFFLINE",
    "SHADOW",
    "REGRESSION",
)  # REPLAY needs thresholds that accept it beforehand (spec 13)


@dataclass(frozen=True)
class RunEvidence:
    eval_run_id: UUID
    contract_revision_id: UUID
    state: str
    kind: str
    write_count: int
    environment: Mapping[str, Any]
    dataset_hash: bytes
    grader_hash: bytes
    config_hash: bytes
    requested_by: UUID
    results: Sequence[tuple[str, Mapping[str, Any]]]  # (outcome, metrics) of each stored case result


def check_evidence(
    ev: RunEvidence,
    *,
    contract_revision_id: UUID,
    approver: UUID,
    current_dataset_hash: bytes,
    current_grader_hash: bytes,
) -> RunVerdict:
    reasons: list[str] = []
    env = ev.environment
    if ev.contract_revision_id != contract_revision_id:
        reasons.append("RUN_FOR_OTHER_WORKFLOW_REVISION")
    if ev.state != "COMPLETED":
        reasons.append(f"RUN_STATE_{ev.state}")
    if ev.kind not in ELIGIBLE_KINDS:
        reasons.append(f"RUN_KIND_{ev.kind}")
    if ev.write_count != 0:
        reasons.append("RUN_HAS_WRITES")
    if SPLIT_HOLDOUT not in env.get("splits", []):
        reasons.append("NO_HOLDOUT_EVIDENCE")  # holdout runs feed activation decisions (spec 3.3)
    declaration = env.get("threshold_declaration")
    if (
        config_hash_of(env) != ev.config_hash
        or threshold_hash(env["thresholds"]).hex() != env["threshold_hash"]
        or (declaration is not None and declaration.get("threshold_hash") != env["threshold_hash"])
    ):
        reasons.append("DECLARATION_CHANGED")  # EVAL-12
    if ev.dataset_hash != current_dataset_hash:
        reasons.append("DATASET_CHANGED")
    if ev.grader_hash != current_grader_hash:
        reasons.append("GRADER_CHANGED")
    if ev.requested_by == approver:
        reasons.append("ACTIVATOR_IS_EVALUATION_AUTHOR")  # STM-V-01
    verdict = evaluate_run(
        [ResultFacts.from_row(o, m) for o, m in ev.results],
        env["thresholds"],
        env.get("external_measurements"),
    )
    if verdict.verdict is not Verdict.PASS:
        reasons.append(f"VERDICT_{verdict.verdict.value}")
    if reasons:
        raise EvidenceNotEligible(reasons)
    return verdict

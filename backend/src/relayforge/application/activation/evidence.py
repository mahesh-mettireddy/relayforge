"""Eligibility of an evaluation run as activation evidence (EVAL-12, EVAL-23, EVAL-26, STM-V-01). Pure.

The verdict is recomputed from the stored case results and the thresholds frozen in the run, so a cached
summary
is never trusted. Agreement with the legacy baseline does not appear here: a run is eligible only when its
verdict is PASS against the independent expected outcomes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from relayforge.application.activation.errors import EvidenceNotEligible
from relayforge.application.evaluation.declaration import (
    ThresholdDeclarationError,
    declared_instant,
    parse,
    require_current,
)
from relayforge.application.evaluation.model import SPLIT_HOLDOUT, RunVerdict, Verdict
from relayforge.application.evaluation.service import config_hash_of
from relayforge.application.evaluation.verdict import (
    BUILTIN_METRICS,
    MANDATORY_GATES,
    ResultFacts,
    evaluate_run,
    threshold_hash,
    threshold_waivers,
)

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
    # Provenance and author of the dataset version, for the independent review rule (EVAL-04, B3-08).
    dataset_provenance: Mapping[str, Any] | None = None
    dataset_created_by: UUID | None = None
    # The earliest stored HOLDOUT result for this dataset in any run, to compare with the declaration (B3-02).
    earliest_holdout_at: datetime | None = None


def _independent_review(ev: RunEvidence) -> bool:
    """EVAL-04: a recorded reviewer who is not the dataset author, its creating principal or the requester.

    The record is `provenance.independent_review = {reviewer, recorded_at, decision_ref}`. It is part of the
    dataset content hash, so it can not be added to a dataset without making a new dataset version."""
    review = (ev.dataset_provenance or {}).get("independent_review")
    if not isinstance(review, dict):
        return False
    fields = [str(review.get(k) or "").strip() for k in ("reviewer", "recorded_at", "decision_ref")]
    if not all(fields):
        return False
    reviewer = fields[0]
    author = str((ev.dataset_provenance or {}).get("author") or "").strip().lower()
    barred = {author, str(ev.requested_by).lower()}
    if ev.dataset_created_by is not None:
        barred.add(str(ev.dataset_created_by).lower())
    return reviewer.lower() not in barred


def _measurement_problems(env: Mapping[str, Any]) -> list[str]:
    """The external metrics must come from a verified measurement set of a clean, matching commit (B3-04)."""
    external = env.get("external_measurements") or {}
    needed = [n for n in MANDATORY_GATES if n not in BUILTIN_METRICS]
    attestation = env.get("measurement_attestation")
    if not isinstance(attestation, dict) or not all(
        isinstance(external.get(n), dict) and external[n].get("report_hash") for n in needed
    ):
        return ["MEASUREMENTS_NOT_ATTESTED"]
    problems: list[str] = []
    if attestation.get("worktree_dirty") is not False:
        problems.append("MEASUREMENTS_FROM_DIRTY_TREE")
    if attestation.get("commit_bound") is not True:
        problems.append("MEASUREMENTS_COMMIT_UNBOUND")
    elif not str(attestation.get("commit_sha", "")).strip():
        problems.append("MEASUREMENTS_COMMIT_UNBOUND")
    return problems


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
    if declaration is None:
        reasons.append("DECLARATION_MISSING")  # a run with no declared thresholds is never evidence (B3-01)
    else:
        try:
            current = require_current(
                parse(declaration), thresholds=env["thresholds"], dataset_hash=ev.dataset_hash
            )
            declared = declared_instant(current.declared_at)
            if ev.earliest_holdout_at is not None and ev.earliest_holdout_at < declared:
                reasons.append("HOLDOUT_RUN_BEFORE_DECLARATION")  # EVAL-12, B3-02
        except ThresholdDeclarationError:
            reasons.append("DECLARATION_SUPERSEDED")  # schema 1 or another grader or dataset (B3-06)
    if threshold_waivers(env["thresholds"]):
        reasons.append("THRESHOLDS_WAIVE_MANDATORY_GATES")  # EVAL-28
    reasons.extend(_measurement_problems(env))
    if not _independent_review(ev):
        reasons.append("NO_INDEPENDENT_REVIEWER")  # EVAL-04, B3-08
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
        run_write_count=ev.write_count,
    )
    if verdict.verdict is not Verdict.PASS:
        reasons.append(f"VERDICT_{verdict.verdict.value}")
    if reasons:
        raise EvidenceNotEligible(reasons)
    return verdict

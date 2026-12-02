"""Activation manifest, dependency vector and evidence eligibility (TASK-37)."""

from relayforge.application.activation.errors import (
    ActivationDrift,
    ActivatorNotAuthorized,
    EvidenceNotEligible,
    IncompleteDependencyVector,
)
from relayforge.application.activation.evidence import RunEvidence, check_evidence
from relayforge.application.activation.model import (
    REQUIRED_DEP_TYPES,
    ActivationInputs,
    Bound,
    BuiltManifest,
    ContractFacts,
    DepRow,
    EvidenceFacts,
    build_manifest,
    diff_manifest,
)

__all__ = [
    "REQUIRED_DEP_TYPES",
    "ActivationDrift",
    "ActivationInputs",
    "ActivatorNotAuthorized",
    "Bound",
    "BuiltManifest",
    "ContractFacts",
    "DepRow",
    "EvidenceFacts",
    "EvidenceNotEligible",
    "IncompleteDependencyVector",
    "RunEvidence",
    "build_manifest",
    "check_evidence",
    "diff_manifest",
]

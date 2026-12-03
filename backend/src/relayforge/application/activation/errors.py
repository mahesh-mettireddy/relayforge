"""Activation errors (API_CONTRACTS ERR codes). They extend the domain errors, so the API maps them
already."""

from __future__ import annotations

from collections.abc import Sequence

from relayforge.domain.errors import ActivationStale, DomainError, EvidenceIncomplete


class IncompleteDependencyVector(EvidenceIncomplete):
    """A required dependency kind is missing, not current, or does not match the bound revision (EVAL-22)."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("dependency vector is incomplete: " + ", ".join(problems))
        self.problems = tuple(problems)


class EvidenceNotEligible(EvidenceIncomplete):
    """The evaluation run cannot support an activation (EVAL-23). `reasons` are stable codes."""

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__("evaluation evidence is not eligible: " + ", ".join(reasons))
        self.reasons = tuple(reasons)


class ActivatorNotAuthorized(DomainError):
    err_code = "FORBIDDEN"


class ActivationDrift(ActivationStale):
    """The recomputed manifest differs from the stored one. `changed` names the manifest fields."""

    def __init__(self, changed: Sequence[str]) -> None:
        super().__init__("manifest fields changed: " + ", ".join(changed))
        self.changed = tuple(changed)

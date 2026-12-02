"""Deterministic shadow comparison of a baseline against the candidate (TASK-27)."""

from relayforge.application.shadow.model import (
    BaselineFormat,
    CapabilityRef,
    Disagreement,
    Outcome,
    ShadowReport,
    ShadowSpec,
)
from relayforge.application.shadow.service import run_shadow

__all__ = [
    "BaselineFormat", "CapabilityRef", "Disagreement", "Outcome", "ShadowReport", "ShadowSpec", "run_shadow",
]

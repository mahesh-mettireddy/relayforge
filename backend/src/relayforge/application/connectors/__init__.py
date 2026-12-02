"""Connector application services (TASK-23): validation and the SHADOW_READY evidence rule."""

from relayforge.application.connectors.validation import (
    REQUIRED_CHECKS,
    SHADOW_READY_CHECKS,
    CapabilityRow,
    CheckFailed,
    CheckNotRun,
    RevisionSnapshot,
    Sample,
    ShadowDecision,
    TargetFactory,
    ValidationTarget,
    run_validation,
    shadow_ready_decision,
)

__all__ = [
    "REQUIRED_CHECKS",
    "SHADOW_READY_CHECKS",
    "CapabilityRow",
    "CheckFailed",
    "CheckNotRun",
    "RevisionSnapshot",
    "Sample",
    "ShadowDecision",
    "TargetFactory",
    "ValidationTarget",
    "run_validation",
    "shadow_ready_decision",
]

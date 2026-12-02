"""Dispatch executor (LLD section 11, DSP-01..15, REC-07). Framework-free: the executor talks to the
`DispatchStore` port and to the write adapter port, and holds no transaction around a network call."""

from relayforge.application.dispatch.errors import (
    DispatchError,
    RecoveryConditionsNotMet,
    RecoveryModeActive,
    RecoveryModeUnavailable,
)
from relayforge.application.dispatch.executor import DispatchExecutor
from relayforge.application.dispatch.model import (
    ActionRef,
    ClaimDecision,
    ClaimGrant,
    ClaimStatus,
    DispatchReport,
    DispatchStatus,
    ResolutionResult,
    derive_idempotency_key,
)
from relayforge.application.dispatch.ports import DispatchStore

__all__ = [
    "ActionRef",
    "ClaimDecision",
    "ClaimGrant",
    "ClaimStatus",
    "DispatchError",
    "DispatchExecutor",
    "DispatchReport",
    "DispatchStatus",
    "DispatchStore",
    "RecoveryConditionsNotMet",
    "RecoveryModeActive",
    "RecoveryModeUnavailable",
    "ResolutionResult",
    "derive_idempotency_key",
]

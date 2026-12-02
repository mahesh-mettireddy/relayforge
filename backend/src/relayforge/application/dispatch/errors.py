"""Typed dispatch errors. Each carries a stable `reason_code` that is safe to log and to return."""

from __future__ import annotations

from relayforge.domain.errors import DomainError


class DispatchError(DomainError):
    reason_code = "DISPATCH_ERROR"


class RecoveryModeActive(DispatchError):
    """RF-B09: the platform or the tenant is in reconcile-only mode. No write is claimed or sent."""

    err_code = "RECOVERY_MODE_ACTIVE"
    reason_code = "RECOVERY_MODE_ACTIVE"


class RecoveryModeUnavailable(DispatchError):
    """The recovery-mode flag cannot be read or has no platform row. Dispatch fails closed."""

    err_code = "RECOVERY_MODE_UNAVAILABLE"
    reason_code = "RECOVERY_MODE_UNAVAILABLE"


class RecoveryConditionsNotMet(DispatchError):
    """Leaving reconcile-only mode was refused. `failed` lists every condition that did not hold."""

    err_code = "RECOVERY_CONDITIONS_NOT_MET"
    reason_code = "RECOVERY_CONDITIONS_NOT_MET"

    def __init__(self, failed: list[str]) -> None:
        super().__init__("recovery conditions not met: " + ", ".join(failed))
        self.failed = tuple(failed)

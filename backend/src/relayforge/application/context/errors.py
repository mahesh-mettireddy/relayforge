"""Typed outcomes of a context build. Each extends the domain error that carries its ERR code."""

from __future__ import annotations

from collections.abc import Mapping

from relayforge.application.context.budget import ContextBudgetError
from relayforge.domain.errors import DomainError, PrivacyBlocked

__all__ = ["ContextBudgetError", "ContextBuildError", "MandatoryContextMissing", "PrivacyBlockedError"]


class PrivacyBlockedError(PrivacyBlocked):
    """The privacy filter blocked the data or could not run. Nothing unfiltered is ever used (INV-05)."""

    def __init__(self, reason: str, counters: Mapping[str, int] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.counters = dict(counters or {})


class MandatoryContextMissing(DomainError):
    """A mandatory item is absent, denied or unverifiable. The step cannot proceed (stage 1 and 10)."""

    err_code = "CONTEXT_BUDGET_EXCEEDED"

    def __init__(self, missing: tuple[str, ...]) -> None:
        super().__init__("mandatory context is missing: " + ", ".join(missing))
        self.missing = missing


class ContextBuildError(DomainError):
    """Projection, template or configuration failure. The build fails, nothing is sent (stages 6 and 9)."""

"""Shared enumerations and value objects (DATA_MODEL enums, API_CONTRACTS section 9.1)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class RunMode(StrEnum):
    LIVE = "live"
    SHADOW = "shadow"
    DRY_RUN = "dry_run"


class EffectClass(StrEnum):
    READ = "READ"
    WRITE = "WRITE"


class RiskClass(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class DataClassification(StrEnum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"


class CredentialClass(StrEnum):
    READ = "READ"
    WRITE = "WRITE"


class IdempotencySupport(StrEnum):
    NONE = "NONE"
    KEY = "KEY"
    NATURAL = "NATURAL"


class ReconcileSupport(StrEnum):
    NONE = "NONE"
    LOOKUP_BY_IDEMPOTENCY_KEY = "LOOKUP_BY_IDEMPOTENCY_KEY"
    LOOKUP_BY_MARKER = "LOOKUP_BY_MARKER"


class ExternalFencing(StrEnum):
    NONE = "NONE"
    VERSION_PRECONDITION = "VERSION_PRECONDITION"
    CONDITIONAL_UPDATE = "CONDITIONAL_UPDATE"


class VerificationGuarantee(StrEnum):
    INDEPENDENT_CREDENTIAL = "INDEPENDENT_CREDENTIAL"
    SAME_CREDENTIAL = "SAME_CREDENTIAL"
    NONE = "NONE"


class Freshness(StrEnum):
    SOURCE_CHECK = "SOURCE_CHECK"
    NONE = "NONE"


class ResolutionBasis(StrEnum):
    VERIFIED = "VERIFIED"
    MANUAL_ATTESTATION = "MANUAL_ATTESTATION"


class BudgetKind(StrEnum):
    TOKENS = "TOKENS"
    COST = "COST"
    WALL_TIME_MS = "WALL_TIME_MS"
    STEPS = "STEPS"
    MODEL_CALLS = "MODEL_CALLS"
    TOOL_CALLS = "TOOL_CALLS"
    RETRIES = "RETRIES"
    OUTPUT_BYTES = "OUTPUT_BYTES"


class UsageState(StrEnum):
    ESTIMATED = "ESTIMATED"
    ACTUAL = "ACTUAL"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Usage:
    """Unknown is None with state UNKNOWN, never zero (API_CONTRACTS 9.1)."""

    input_tokens: int | None
    input_state: UsageState
    output_tokens: int | None
    output_state: UsageState
    cost: Decimal | None
    cost_currency: str | None
    cost_state: UsageState

    def __post_init__(self) -> None:
        for value, state in (
            (self.input_tokens, self.input_state),
            (self.output_tokens, self.output_state),
            (self.cost, self.cost_state),
        ):
            if (value is None) != (state is UsageState.UNKNOWN):
                raise ValueError("a usage value is None exactly when its state is UNKNOWN")
        if (self.cost is None) != (self.cost_currency is None):
            raise ValueError("cost and cost_currency are set together (DATA-GEN-03)")
        if self.cost_currency is not None and not (
            len(self.cost_currency) == 3 and self.cost_currency.isascii() and self.cost_currency.isupper()
        ):
            raise ValueError("cost_currency must be an uppercase ISO 4217 code")
        if self.cost is not None and not self.cost.is_finite():
            raise ValueError("cost must be finite")

    @classmethod
    def unknown(cls) -> Usage:
        u = UsageState.UNKNOWN
        return cls(None, u, None, u, None, None, u)


@dataclass(frozen=True)
class BudgetState:
    """One budget kind of one run. `reserved + consumed + amount <= limit` is the admission rule (PORT-29)."""

    kind: BudgetKind
    limit: Decimal
    reserved: Decimal = Decimal(0)
    consumed: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if min(self.limit, self.reserved, self.consumed) < 0:
            raise ValueError("budget values are non-negative")

    def can_reserve(self, amount: Decimal) -> bool:
        return amount >= 0 and self.reserved + self.consumed + amount <= self.limit

    def reserve(self, amount: Decimal) -> BudgetState:
        if not self.can_reserve(amount):
            from relayforge.domain.errors import BudgetExhausted

            raise BudgetExhausted(f"{self.kind} budget cannot reserve {amount}")
        return BudgetState(self.kind, self.limit, self.reserved + amount, self.consumed)

    def settle(self, reserved_amount: Decimal, actual: Decimal) -> BudgetState:
        """Move a reservation to consumption. An overrun is recorded, not hidden."""
        if reserved_amount > self.reserved or actual < 0:
            raise ValueError("settle exceeds the reservation")
        return BudgetState(self.kind, self.limit, self.reserved - reserved_amount, self.consumed + actual)

    def with_limit(self, new_limit: Decimal, ceiling: Decimal) -> BudgetState:
        """adjust_budget: within the authorized ceiling, never below reserved plus consumed (OBX-I-09)."""
        if new_limit > ceiling or new_limit < self.reserved + self.consumed:
            raise ValueError("limit outside the allowed range")
        return BudgetState(self.kind, new_limit, self.reserved, self.consumed)

"""DTOs of the operations routes: the summary (API-093) and the health detail (API-003).

Every figure is measured or it says why it is not. An unknown value is `null` with state UNKNOWN, never zero.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from relayforge.api.schemas import Decimal_, HealthState, Strict
from relayforge.api.schemas_governance import Count


class HealthComponent(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    state: HealthState
    checked_at: datetime


class HealthDetail(Strict):
    components: Annotated[list[HealthComponent], Field(max_length=100)]


class OperationsMetric(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    value: Decimal_ | None
    state: Literal["MEASURED", "UNKNOWN", "UNAVAILABLE"]
    unit: Annotated[str, Field(max_length=20)]


class OperationsQueue(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    depth: Count
    oldest_age_seconds: Count


class OperationsConnector(Strict):
    connector_revision_id: UUID
    health_state: HealthState
    circuit_state: Literal["CLOSED", "OPEN", "HALF_OPEN"]


class OperationsRecovery(Strict):
    state: Literal["OK", "DEGRADED", "UNKNOWN"]
    pending_reconciliations: Count


class OperationsFreshness(Strict):
    computed_at: datetime
    max_age_seconds: Annotated[int, Field(ge=0)]


class Operations(Strict):
    window: Annotated[str, Field(min_length=2, max_length=8, pattern=r"^[0-9]{1,4}[mhd]$")]
    sample_count: Count
    metrics: Annotated[list[OperationsMetric], Field(max_length=200)]
    queues: Annotated[list[OperationsQueue], Field(max_length=50)]
    connectors: Annotated[list[OperationsConnector], Field(max_length=500)]
    recovery_status: OperationsRecovery
    freshness: OperationsFreshness

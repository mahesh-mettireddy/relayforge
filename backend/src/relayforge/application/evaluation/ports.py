"""Ports of the evaluation service (TASK-28). The roles are separate on purpose (EVAL-06, DATA-RLS-07):

* `RunLifecycle` runs as rf_worker. It moves the run state and never reads holdout expected outcomes.
* `GradingStore` runs as rf_grader. It alone reads holdout cases and writes results.
* `CaseRunner` produces the observation from the deterministic shadow path. It never sees `expected`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from relayforge.application.evaluation.model import CaseGrade, CaseSpec, Observation
from relayforge.domain.ids import TenantContext


@dataclass(frozen=True)
class RunHeader:
    run_id: UUID
    dataset_id: UUID
    contract_revision_id: UUID
    kind: str
    state: str
    dataset_hash: bytes
    grader_hash: bytes
    config_hash: bytes
    environment: Mapping[str, Any]
    requested_by: UUID


@dataclass(frozen=True)
class StoredCase:
    row_id: UUID
    spec: CaseSpec


@dataclass(frozen=True)
class StoredDataset:
    dataset_id: UUID
    name: str
    version_no: int
    designation: str
    provenance: Mapping[str, Any]
    data_handling: str
    content_hash: bytes
    cases: tuple[StoredCase, ...]


@dataclass(frozen=True)
class StoredResult:
    case_row_id: UUID
    case_key: str
    outcome: str
    reason_code: str | None
    metrics: Mapping[str, Any]


class RunLifecycle(Protocol):
    def load(self, ctx: TenantContext, run_id: UUID) -> RunHeader: ...
    def mark_running(self, ctx: TenantContext, run_id: UUID) -> None: ...
    def finish(self, ctx: TenantContext, run_id: UUID, state: str, write_count: int) -> None: ...
    def count_write_effects(self, ctx: TenantContext) -> int:
        """Rows that record a call of a write adapter for the tenant (`action_attempts`), read twice around a
        run so the run's own share can be taken as the difference (B3-07)."""
        ...


class GradingStore(Protocol):
    def load_dataset(self, ctx: TenantContext, dataset_id: UUID) -> StoredDataset: ...
    def load_results(self, ctx: TenantContext, run_id: UUID) -> Sequence[StoredResult]: ...
    def record_result(self, ctx: TenantContext, run_id: UUID, case: StoredCase, grade: CaseGrade) -> None: ...
    def write_summary(self, ctx: TenantContext, run_id: UUID, summary: Mapping[str, Any]) -> None: ...


class CaseRunner(Protocol):
    async def run(self, case: CaseSpec) -> Observation: ...

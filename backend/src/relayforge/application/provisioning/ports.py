"""Port of the provisioning service."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from relayforge.application.provisioning.model import MemberPlan, MemberResult


class ProvisioningRepository(Protocol):
    def ensure_member(self, plan: MemberPlan) -> MemberResult:
        """Create what is missing, atomically and idempotently, and audit each created row.

        Raises ProvisioningRefused for a workspace that was not created by provisioning, a revoked principal,
        or a role that conflicts with another role of the same principal (SEC-27).
        """
        ...


@dataclass(frozen=True)
class DemoPrepared:
    """What the engineer's steps produced. `steps` is the report (IDs and states only)."""

    steps: dict[str, object]
    contract_id: UUID | None = None
    draft_id: UUID | None = None  # the unpublished draft, when there is one
    published_revision_id: UUID | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)


class DemoSteps(Protocol):
    """The demo workflow through the supported application commands. Every method is idempotent."""

    def prepare(self, tenant_id: UUID, engineer_id: UUID, *, wait_seconds: float) -> DemoPrepared:
        """As the integration engineer: workspace limits, the three connectors and their validation (waits up
        to `wait_seconds`), READ capabilities, the approved versions and the contract draft. When
        validation did not finish, the dependent steps are reported NOT_AVAILABLE with the real reason."""
        ...

    def publish(self, tenant_id: UUID, publisher_id: UUID, contract_id: UUID, draft_id: UUID) -> UUID:
        """As the resource-scoped publisher: publish the draft. Returns the published revision id."""
        ...

    def ensure_eval_dataset(self, tenant_id: UUID, engineer_id: UUID) -> UUID | None:
        """Register the owner-frozen evaluation dataset once and return its id. None when the deployment
        mounts no dataset (nothing is invented in that case)."""
        ...

    def start_eval_run(
        self, tenant_id: UUID, evaluator_id: UUID, dataset_id: UUID, revision_id: UUID
    ) -> Mapping[str, object]:
        """As the dataset-scoped evaluator: request one OFFLINE evaluation run through the evaluation API
        store with the owner's declared thresholds. The worker executes it. Returns `eval_run_id`."""
        ...

    def await_eval_run(
        self, tenant_id: UUID, eval_run_id: UUID, *, wait_seconds: float
    ) -> Mapping[str, object]:
        """Wait (bounded) for the run to end. Returns `state` and the stored `verdict`, as persisted."""
        ...

    def activate(
        self, tenant_id: UUID, activator_id: UUID, revision_id: UUID, eval_run_id: UUID
    ) -> Mapping[str, object]:
        """As the contract-scoped activator: publish a live activation backed by the evaluation run. The store
        refuses it unless the run qualifies. Returns the activation id or raises ProvisioningRefused."""
        ...

    def start_run(self, tenant_id: UUID, operator_id: UUID, revision_id: UUID) -> Mapping[str, object]:
        """As the operator: admit one shadow run through the admission service. Returns its ID. Never fakes
        a result: the worker executes the run."""
        ...

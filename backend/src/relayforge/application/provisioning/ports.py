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

    def eval_dataset(self, tenant_id: UUID) -> UUID | None:
        """The newest evaluation dataset of the workspace, if the evaluation workflow created one."""
        ...

    def start_run(self, tenant_id: UUID, operator_id: UUID, revision_id: UUID) -> Mapping[str, object]:
        """As the operator: admit one shadow run through the admission service. Returns its ID. Never fakes
        a result: the worker executes the run."""
        ...

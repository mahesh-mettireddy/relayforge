"""The 15 ports of H§3 (PORT-01..15). Every method that touches tenant data takes TenantContext (PORT-24)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Protocol
from uuid import UUID

from relayforge.application.ports.types import (
    ActionBinding,
    ActivationRecord,
    ActivationRequest,
    AdmissionRequest,
    AdmissionResult,
    ApprovalRecord,
    ArtifactContent,
    ArtifactMeta,
    ArtifactRef,
    AuditEvent,
    CommandAcceptance,
    CommandOutcome,
    CommandRequest,
    ContextEnvelope,
    ContextRequest,
    Decision,
    DeletionBasis,
    DeliveryResult,
    DiscoveryScope,
    EffectiveActivationRecord,
    EffectiveApproval,
    EvaluationReport,
    EventPage,
    FilterRequest,
    FilterResult,
    FingerprintCheck,
    GradeRequest,
    GradeResult,
    ModelRequest,
    ModelResult,
    PlanDecision,
    PlanRequest,
    PolicyDecision,
    PolicyRequest,
    RunAggregate,
    RunRef,
    RunSnapshot,
    SignalRef,
    StartResult,
    TransitionRequest,
    TransitionResult,
    WorkflowStatus,
)
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import ActionId, CapabilityId, RunId, TenantContext
from relayforge.domain.values import Usage

Attributes = Mapping[str, str | int | bool]


class RunStore(Protocol):  # PORT-01 (superseded by PORT-33, PORT-36..38)
    async def admit_run(self, ctx: TenantContext, request: AdmissionRequest) -> AdmissionResult: ...
    async def load_run(self, ctx: TenantContext, run_id: RunId) -> RunAggregate: ...
    async def apply_transition(
        self, ctx: TenantContext, run_id: RunId, expected_revision: int, transition: TransitionRequest
    ) -> TransitionResult: ...
    async def accept_command(
        self, ctx: TenantContext, run_id: RunId, command: CommandRequest
    ) -> CommandAcceptance: ...
    async def apply_command(self, ctx: TenantContext, run_id: RunId, command_id: UUID) -> CommandOutcome: ...
    async def read_snapshot(self, ctx: TenantContext, run_id: RunId) -> RunSnapshot: ...
    async def list_events(
        self, ctx: TenantContext, run_id: RunId, after_sequence: int, limit: int
    ) -> EventPage: ...


class WorkflowScheduler(Protocol):  # PORT-02
    async def start_run(self, ref: RunRef) -> StartResult: ...
    async def deliver_signal(self, ref: RunRef, signal: SignalRef) -> DeliveryResult: ...
    async def query_status(self, ref: RunRef) -> WorkflowStatus: ...


class Planner(Protocol):  # PORT-03
    async def next_step(self, ctx: TenantContext, request: PlanRequest) -> PlanDecision: ...


class ModelGateway(Protocol):  # PORT-04
    async def propose(self, ctx: TenantContext, request: ModelRequest) -> ModelResult: ...


class ContextBuilder(Protocol):  # PORT-05
    async def build(self, ctx: TenantContext, request: ContextRequest) -> ContextEnvelope: ...


class PolicyEvaluator(Protocol):  # PORT-06
    async def evaluate(self, ctx: TenantContext, request: PolicyRequest) -> PolicyDecision: ...


class PrivacyFilter(Protocol):  # PORT-07
    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult: ...


class ApprovalStore(Protocol):  # PORT-08
    async def request(self, ctx: TenantContext, action: ActionBinding) -> ApprovalRecord: ...
    async def decide(
        self, ctx: TenantContext, approval_id: UUID, expected_revision: int, decision: Decision
    ) -> ApprovalRecord: ...
    async def expire(self, ctx: TenantContext, approval_id: UUID) -> ApprovalRecord: ...
    async def revoke(
        self, ctx: TenantContext, approval_id: UUID, expected_revision: int, reason: str
    ) -> ApprovalRecord: ...
    async def consume(
        self, ctx: TenantContext, approval_id: UUID, logical_action_id: ActionId, action_hash: bytes
    ) -> ApprovalRecord: ...
    async def effective_status(self, ctx: TenantContext, approval_id: UUID) -> EffectiveApproval: ...


class CapabilityRegistry(Protocol):  # PORT-09
    async def discover(self, ctx: TenantContext, scope: DiscoveryScope) -> Sequence[AdapterDescriptor]: ...
    async def get(
        self, ctx: TenantContext, capability_id: CapabilityId, version: int
    ) -> AdapterDescriptor: ...
    async def check_fingerprint(
        self, ctx: TenantContext, capability_id: CapabilityId, version: int
    ) -> FingerprintCheck: ...


class ArtifactStore(Protocol):  # PORT-12
    async def put(
        self, ctx: TenantContext, meta: ArtifactMeta, content: AsyncIterator[bytes]
    ) -> ArtifactRef: ...
    async def get(self, ctx: TenantContext, artifact_id: UUID) -> ArtifactContent: ...
    async def stat(self, ctx: TenantContext, artifact_id: UUID) -> ArtifactMeta: ...
    async def delete(self, ctx: TenantContext, artifact_id: UUID, basis: DeletionBasis) -> None: ...


class EvidenceEngine(Protocol):  # PORT-13
    async def grade(self, ctx: TenantContext, request: GradeRequest) -> GradeResult: ...
    async def build_report(self, ctx: TenantContext, eval_run_id: UUID) -> EvaluationReport: ...
    async def publish_activation(
        self, ctx: TenantContext, request: ActivationRequest
    ) -> ActivationRecord: ...
    async def revoke_activation(
        self, ctx: TenantContext, activation_id: UUID, expected_revision: int, reason: str
    ) -> ActivationRecord: ...
    async def effective_activation(
        self, ctx: TenantContext, activation_id: UUID
    ) -> EffectiveActivationRecord: ...


class AuditSink(Protocol):  # PORT-14
    async def record(self, ctx: TenantContext, event: AuditEvent) -> UUID:
        """Raises AuditUnavailable. Joins the UnitOfWork Tx when one is open (A2-14)."""
        ...


class SpanHandle(Protocol):
    def end(self) -> None: ...


class TelemetryPort(Protocol):  # PORT-15. Never raises into business code (PORT-25).
    def span(self, name: str, attributes: Attributes) -> SpanHandle: ...
    def counter(self, name: str, value: int, attributes: Attributes) -> None: ...
    def record_usage(self, usage: Usage, attributes: Attributes) -> None: ...

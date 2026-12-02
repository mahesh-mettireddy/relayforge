"""Adapter descriptor (PORT-16). Immutable, no secret values."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from relayforge.domain.ids import CapabilityId
from relayforge.domain.values import (
    CredentialClass,
    DataClassification,
    EffectClass,
    ExternalFencing,
    Freshness,
    IdempotencySupport,
    ReconcileSupport,
    VerificationGuarantee,
)

JsonObject = Mapping[str, Any]


@dataclass(frozen=True)
class AdapterDescriptor:
    adapter_id: str
    adapter_version: str
    capability_id: CapabilityId
    capability_key: str
    capability_version: int
    input_schema: JsonObject
    output_schema: JsonObject
    effect_class: EffectClass
    side_effect_semantics: str
    resource_resolver: str
    data_classification: DataClassification
    credential_requirements: JsonObject
    egress_requirements: JsonObject
    permission_scopes: Sequence[str]
    idempotency_support: IdempotencySupport
    reconcile_support: ReconcileSupport
    absence_is_authoritative: bool
    external_fencing: ExternalFencing
    verification_capability_id: CapabilityId | None
    verification_guarantee: VerificationGuarantee
    expected_invariant: JsonObject
    credential_class: CredentialClass
    freshness: Freshness
    concurrency_limit: int
    timeout_ms: int
    retry_policy: JsonObject
    health_method: str
    validation_method: str
    signature: str | None = None

    def __post_init__(self) -> None:
        if self.capability_version < 1 or self.concurrency_limit < 1 or self.timeout_ms < 1:
            raise ValueError("version, concurrency_limit and timeout_ms are positive")
        if self.effect_class is EffectClass.READ and self.credential_class is not CredentialClass.READ:
            raise ValueError("a READ capability never resolves the write credential (D-A11)")
        if self.verification_capability_id == self.capability_id:
            raise ValueError("a write capability never verifies itself (A2-15, D-A21)")
        if self.effect_class is EffectClass.WRITE and self.verification_capability_id is None:
            raise ValueError("a WRITE capability names a separate READ verification capability")
        if self.absence_is_authoritative and self.reconcile_support is ReconcileSupport.NONE:
            raise ValueError("absence cannot be authoritative without reconcile support")

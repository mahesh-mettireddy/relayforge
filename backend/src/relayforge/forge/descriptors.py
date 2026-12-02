"""Builder for READ adapter descriptors. The write capability stays unregistered (ADR-22)."""

from __future__ import annotations

from relayforge.domain.descriptor import AdapterDescriptor, JsonObject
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


def read_descriptor(
    *,
    adapter_id: str,
    capability_id: CapabilityId,
    capability_key: str,
    data_classification: DataClassification,
    input_schema: JsonObject,
    output_schema: JsonObject,
    egress_requirements: JsonObject,
    resource_resolver: str,
    adapter_version: str = "1",
    capability_version: int = 1,
    timeout_ms: int = 5000,
    concurrency_limit: int = 4,
) -> AdapterDescriptor:
    return AdapterDescriptor(
        adapter_id=adapter_id,
        adapter_version=adapter_version,
        capability_id=capability_id,
        capability_key=capability_key,
        capability_version=capability_version,
        input_schema=input_schema,
        output_schema=output_schema,
        effect_class=EffectClass.READ,
        side_effect_semantics="none",
        resource_resolver=resource_resolver,
        data_classification=data_classification,
        credential_requirements={"class": "READ"},
        egress_requirements=egress_requirements,
        permission_scopes=("read",),
        idempotency_support=IdempotencySupport.NONE,
        reconcile_support=ReconcileSupport.NONE,
        absence_is_authoritative=False,
        external_fencing=ExternalFencing.NONE,
        verification_capability_id=None,
        verification_guarantee=VerificationGuarantee.NONE,
        expected_invariant={},
        credential_class=CredentialClass.READ,
        freshness=Freshness.SOURCE_CHECK,
        concurrency_limit=concurrency_limit,
        timeout_ms=timeout_ms,
        retry_policy={"max_attempts": 1},
        health_method="none",
        validation_method="none",
    )

"""Connector lifecycle (STM-C) and health (STM-H) state machines."""

from __future__ import annotations

from enum import StrEnum

from relayforge.domain.statemachine import TransitionTable, rule


class ConnectorState(StrEnum):
    DISCONNECTED = "DISCONNECTED"
    REGISTERED = "REGISTERED"
    VALIDATING = "VALIDATING"
    VALIDATED = "VALIDATED"
    FAILED = "FAILED"
    SHADOW_READY = "SHADOW_READY"
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    STALE = "STALE"


class ConnectorEvent(StrEnum):
    REVISION_REGISTERED = "revision_registered"
    VALIDATE_REQUESTED = "validate_requested"
    VALIDATION_PASSED = "validation_passed"
    VALIDATION_FAILED = "validation_failed"
    SHADOW_READY = "shadow_ready"
    ACTIVATION_PUBLISHED = "activation_published"
    DRIFT_DETECTED = "drift_detected"
    LAST_ACTIVATION_ENDED = "last_activation_ended"
    REVOKED = "revoked"


C = ConnectorState
CE = ConnectorEvent

CONNECTOR_TABLE: TransitionTable[ConnectorState, ConnectorEvent] = TransitionTable(
    "connector",
    [
        rule("STM-C-01", [C.DISCONNECTED], CE.REVISION_REGISTERED, [C.REGISTERED]),
        rule("STM-C-02", [C.REGISTERED, C.FAILED, C.STALE], CE.VALIDATE_REQUESTED, [C.VALIDATING]),
        rule("STM-C-03", [C.VALIDATING], CE.VALIDATION_PASSED, [C.VALIDATED]),
        rule("STM-C-04", [C.VALIDATING], CE.VALIDATION_FAILED, [C.FAILED]),
        rule("STM-C-05", [C.VALIDATED], CE.SHADOW_READY, [C.SHADOW_READY]),
        rule("STM-C-06", [C.SHADOW_READY], CE.ACTIVATION_PUBLISHED, [C.ACTIVE]),
        rule("STM-C-07", [C.ACTIVE], CE.DRIFT_DETECTED, [C.STALE]),
        rule("STM-C-08", [C.ACTIVE], CE.LAST_ACTIVATION_ENDED, [C.SHADOW_READY]),
        rule("STM-C-09", [C.VALIDATED, C.SHADOW_READY, C.ACTIVE, C.STALE], CE.REVOKED, [C.REVOKED]),
    ],
    [C.REVOKED],
)


class HealthState(StrEnum):
    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class HealthEvent(StrEnum):
    PROBE_OK = "probe_ok"
    PROBE_FAILED = "probe_failed"
    PROBE_PARTIAL = "probe_partial"
    PROBE_STALE = "probe_stale"


H = HealthState
HE = HealthEvent

HEALTH_TABLE: TransitionTable[HealthState, HealthEvent] = TransitionTable(
    "health",
    [
        rule("STM-H-01", [H.UNKNOWN], HE.PROBE_OK, [H.HEALTHY]),
        rule("STM-H-02", [H.UNKNOWN, H.HEALTHY, H.DEGRADED], HE.PROBE_FAILED, [H.UNAVAILABLE]),
        rule("STM-H-03", [H.HEALTHY], HE.PROBE_PARTIAL, [H.DEGRADED]),
        rule("STM-H-04", [H.DEGRADED, H.UNAVAILABLE], HE.PROBE_OK, [H.HEALTHY]),
        rule("STM-H-05", [H.UNAVAILABLE], HE.PROBE_PARTIAL, [H.DEGRADED]),
        rule("STM-H-06", [H.HEALTHY, H.DEGRADED, H.UNAVAILABLE], HE.PROBE_STALE, [H.UNKNOWN]),
    ],
    [],
)


def health_satisfies_required(state: HealthState) -> bool:
    """`unknown` never satisfies a required-health guard (STM-H-06)."""
    return state in (HealthState.HEALTHY, HealthState.DEGRADED)

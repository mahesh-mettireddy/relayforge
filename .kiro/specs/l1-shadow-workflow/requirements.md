# L1 Shadow workflow: Connect, Validate, Shadow

Scope: ADR-22 level L1. Derived from the engineering documents, which stay authoritative. Acceptance criteria use stable IDs from `docs/REQUIREMENTS_TRACEABILITY.md`.

References:
#[[file:docs/FRD.md]]
#[[file:docs/DATA_MODEL.md]]
#[[file:docs/TEST_STRATEGY.md]]

## Requirement 1: Connect and validate a connector (RF-01)

**User story:** As an integration engineer, I want to register a connector with secret references and validate it, so that it can be used for shadow runs without write access.

1. WHEN a connector is registered THEN the system SHALL store secret references only and SHALL NOT enable the connector (RF-01, SEC-50).
2. WHEN validation runs THEN the system SHALL resolve only `read_secret_ref` and SHALL reject a write probe made with it (D-A11, STM-C-05, INV-14).
3. WHEN validation finishes THEN the system SHALL store a report that lists what was not tested (STM-C-03).
4. IF a required validation check fails THEN the connector SHALL move to FAILED and SHALL NOT reach SHADOW_READY (STM-C-04).
5. WHEN a connector revision is revoked THEN the system SHALL make it terminal and revoke dependent activations (API-016, STM-C-09).

## Requirement 2: Shadow run without writes (RF-03, INV-14)

1. WHEN a shadow or dry-run run is admitted THEN the system SHALL expose no write capability to it (STM-G-06).
2. WHEN the baseline and candidate inputs differ THEN the system SHALL mark the result inconclusive (RF-03).
3. WHEN the unmatched set is computed THEN the system SHALL use deterministic decimal arithmetic outside any model call (ADR-21).
4. WHEN no model provider is configured THEN the system SHALL report `MODEL_UNAVAILABLE` and SHALL NOT fabricate output (D-A10).

## Requirement 3: Tenant isolation (INV-18, T06)

1. WHEN tenant A requests any tenant B object by ID THEN the system SHALL return no data (SEC-12, SEC-13).
2. The outbox relay role SHALL have no privilege on runs, approvals, action arguments or activations (DATA-RLS-04, OBX-13).
3. WHEN a pooled connection is reused THEN it SHALL carry no tenant setting (DATA-RLS-03).

## Requirement 4: Privacy before inference (SEC-33..SEC-39, T08)

1. WHEN context is built THEN the privacy filter SHALL minimize and sanitize it before it reaches the gateway.
2. IF the Presidio model is missing THEN the worker SHALL fail closed at startup (D-A05).

## Requirement 5: Minimum authorization on every read (INV-04, SEC-19, SEC-21)

1. WHEN any read capability is invoked THEN the system SHALL evaluate identity, tenant scope, capability, destination and data class with default deny before the adapter runs (TASK-31).
2. IF the policy denies THEN the system SHALL not resolve any credential (INV-11).

## Requirement 6: Context Inspector (RF-A09, UI-M09)

1. The Context Inspector SHALL display the actual context composition, source provenance, dependency revisions, token budget allocation, estimated and actual token usage, compaction and retrieval decisions, sanitization counters and stale-context invalidation, from stored run data (TASK-57).
2. WHERE a value is unknown THEN the Inspector SHALL show it as unknown and SHALL NOT show zero or an invented saving.

## Test oracle

T01, T02, T03, T06, T08, T11, T16, T21, T23. Expected values come from these documents, not from observed behaviour.

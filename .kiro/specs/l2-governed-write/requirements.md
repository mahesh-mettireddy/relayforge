# L2 Governed write: Activate, Execute, Verify

Scope: ADR-22 level L2. The write capability stays unregistered in every deployment until T09, T12, T13, T14, T16, T17 and T22 are VERIFIED.

References:
#[[file:docs/FRD.md]]
#[[file:docs/SECURITY.md]]
#[[file:docs/LLD.md]]

## Requirement 1: Approval bound to the exact action (RF-06, INV-09, INV-10)

1. WHEN an approval is requested THEN the system SHALL bind a canonical action hash, resource versions and expiry (SEC-26).
2. IF the requester equals the reviewer THEN the system SHALL reject the decision with `SELF_APPROVAL_FORBIDDEN` (SEC-27).
3. IF any bound field, resource version or dependency changes THEN the approval SHALL become unusable before dispatch (SEC-30, STM-P-07).
4. WHEN two reviewers decide at once THEN exactly one decision SHALL be valid (SEC-29, T10).

## Requirement 2: Dispatch (RF-07, INV-04, INV-12, INV-13, INV-19)

1. WHEN dispatch is claimed THEN the system SHALL reload current authorization and consume the approval in one transaction, and SHALL write the audit event in that transaction (DSP-03, DATA-AUD-02).
2. IF the audit write fails THEN the write SHALL be blocked (INV-19).
3. IF the outcome is unknown THEN the action SHALL enter OUTCOME_UNKNOWN and SHALL NOT be retried unless the capability is idempotent and absence is authoritative (STM-X-07, INV-13).
4. A reservation SHALL be released only by an explicit release basis, never by lease expiry (DSP-10).

## Requirement 3: Independent verification (D-A21, D-A23)

1. WHEN an action is dispatched THEN the Verifier SHALL read actual state through a separately approved read capability.
2. A run SHALL be COMPLETED only when every required outcome has `resolution_basis = VERIFIED` (STM-R-21).
3. IF the attester is the requester or the action maker THEN the system SHALL reject with `SELF_ATTESTATION_FORBIDDEN` (A2-18).

## Requirement 4: Activation (RF-04, INV-15)

1. WHEN a manifest dependency changes THEN the activation SHALL become STALE before the next admission or write (STM-V-02).
2. Activation SHALL NOT replace per-action approval (SEC-24).

## Requirement 5: Recovery (T05, T12, T14, T15)

1. WHEN a worker is killed THEN the workflow SHALL resume and SHALL NOT re-dispatch a verified action (REC-07).
2. WHEN the relay crashes after send THEN redelivery SHALL be deduplicated by command ID (OBX-07).

## Test oracle

T05, T09, T10, T12, T13, T14, T15, T17, T22. Run in `ci-reliability`, `ci-security` and `ci-integration`.

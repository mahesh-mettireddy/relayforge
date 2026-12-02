# Design: L2 Governed write

The design is the LLD dispatch protocol and the security document. This file links them.

#[[file:docs/LLD.md]]
#[[file:docs/SECURITY.md]]
#[[file:docs/DATA_MODEL.md]]
#[[file:docs/API_CONTRACTS.md]]

## Slice boundary

- In: policy evaluator, approval store, executor, claim transaction, reservations, receipts, Verifier, reconciliation, activation, audit, chaos suite, write adapter for the isolated ticket service.
- Gate: ADR-22. The write capability is registered only after the gate tests are VERIFIED. `ci-release` fails otherwise.

## Map

| Concern | Source |
|---|---|
| Action and approval state machines | LLD sections 3 and 4 (STM-A, STM-P) |
| Dispatch and failure windows | LLD section 11 (DSP-01..14, DSP-F) |
| Reconciliation | LLD section 12 (REC-01..07) |
| Approval hash | DATA_MODEL DATA-HSH-01 |
| Ports | API_CONTRACTS PORT-08, PORT-11, PORT-26..34 |

## Review gate

Policy, approval, executor and adapter modules are security-sensitive. They are not promoted to `main` until an independent review is recorded in `docs/reviews/REVIEWS.md` and their gate tests are VERIFIED.

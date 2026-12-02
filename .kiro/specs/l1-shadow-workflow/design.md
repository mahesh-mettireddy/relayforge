# Design: L1 Shadow workflow

The design is the HLD and LLD. This file links them and records the slice boundary. It does not restate them.

#[[file:docs/HLD.md]]
#[[file:docs/LLD.md]]
#[[file:docs/DATA_MODEL.md]]
#[[file:docs/API_CONTRACTS.md]]
#[[file:docs/CI_STRATEGY.md]]

## Slice boundary

- In: registry and read adapters (SQL, file, REST read, MCP read), validation workflow, privacy filter, context engine, Pi gateway proposal path, `compute.match_records`, evidence engine, read views.
- Out: dispatch, approvals, executor, activation. The write capability stays unregistered (ADR-22).

## Component and decision map

| Concern | Source |
|---|---|
| Process layout and trust zones | HLD COMP-03, COMP-07, COMP-11, section 4 |
| Run states, commands, outbox | LLD sections 2, 7, 9, 10 |
| Roles, grants, RLS | DATA_MODEL sections 6 and 7 (DATA-RLS-01..09) |
| Ports | API_CONTRACTS section 9 (PORT-01..38) |
| Verification environment | ADR-23, CI_STRATEGY |

## Isolation rules for this slice

- `domain` is pure Python. `application` imports only `domain`, the standard library, `pydantic` and `typing_extensions`.
- The API process holds no connector credentials and never calls Temporal (SEC-96).
- Fakes exist only under `tests/` behind ports (INV-20).

# Menu status

Base SHA: **b690bdd** (origin/chore/ci-strategy, merged). Combined candidate SHA: **NONE yet**. Vocabulary: IMPLEMENTED (code and unit tests), INTEGRATION_VERIFIED (a browser run against a real backend, none exists), REVIEW_PENDING (awaiting independent review), BLOCKED (cannot be verified for the stated reason).

No menu is INTEGRATION_VERIFIED. A browser run needs a cookie session, which needs an OIDC provider, which is not available (`real-backend-contract-capture.md`). "HTTP evidence" below means recorded responses from the real API replayed in vitest.

| Menu | Status | Real-backend evidence | Operations that the integration SHA does not serve (view shows UNAVAILABLE) |
|---|---|---|---|
| UI-M01 Overview | IMPLEMENTED, REVIEW_PENDING, browser run BLOCKED | HTTP: api_041 list shape (`realBackendContract.test.ts`) | api_093, api_050, api_010 |
| UI-M02 Mission Control | IMPLEMENTED, REVIEW_PENDING, browser run BLOCKED | HTTP: api_042 snapshot, api_045 stream frames (in order, duplicates, reorder, keepalive), api_043 and api_044 acceptance shown as stored, api_049 list | api_046 (graph beyond Plan and Context, Evidence), api_048, api_051, api_052, api_055 |
| UI-M03 Workflow Studio | IMPLEMENTED, REVIEW_PENDING, browser run BLOCKED | HTTP: api_040 admission, replay header, validation errors | api_020 to api_026, api_030 to api_037, api_070 (so run start cannot be offered for a real revision) |
| UI-M04 Forge Registry | IMPLEMENTED, REVIEW_PENDING, BLOCKED | none | api_010 to api_016 |
| UI-M05 Agent Profiles | IMPLEMENTED, REVIEW_PENDING, BLOCKED | none | api_030 to api_033 |
| UI-M06 Governance Center | IMPLEMENTED, REVIEW_PENDING, BLOCKED | none | api_034 to api_037, api_070 to api_072, api_110 to api_114 |
| UI-M07 Approval Inbox | IMPLEMENTED, REVIEW_PENDING, BLOCKED | none | api_050 to api_053 |
| UI-M08 Run Explorer | IMPLEMENTED, REVIEW_PENDING, browser run BLOCKED | HTTP: api_041, api_042, api_049 | api_046, api_048, api_090, api_100 |
| UI-M09 Context Inspector | IMPLEMENTED, REVIEW_PENDING, BLOCKED | none | api_047 (labels actual, estimated, unknown, unavailable are exercised only with fixtures) |
| UI-M10 Evaluation Lab | IMPLEMENTED, REVIEW_PENDING, BLOCKED | none | api_060 to api_064, api_080 to api_082 |
| UI-M11 Operations | IMPLEMENTED, REVIEW_PENDING, browser run BLOCKED | Source (not a recorded response): api_002 503 is an ErrorEnvelope, handled and tested | api_003, api_093 |
| UI-M12 Documentation | IMPLEMENTED, REVIEW_PENDING | not applicable (bundled markdown) | none |
| UI-M13 Settings | IMPLEMENTED, REVIEW_PENDING, BLOCKED | none | api_005, api_091, api_092, api_110 to api_112, api_115, api_116; no cookie-session workspace switch |

Cross-cutting contract gaps (see `pr28-final-integration-comments.md`): `Activation`, `Capability` and `Me` are untyped or narrower than the contract, `GET /v1/workspaces` has no route, no cookie-session workspace switch, no run admission preflight.

Checks that need a real backend and are therefore BLOCKED: Playwright `stack` and `stack-auth`, populated screenshots with real demo data, axe on populated, error and dialog states with real data, and runtime performance measurement. Checks that ran: typecheck, lint, vitest, build and Playwright shell (see the FEAT-004 feature file for results).

## TASK-29, TASK-38, TASK-43, TASK-57

| Task | Status |
|---|---|
| TASK-29 Shell, generated client, auth, read views | IMPLEMENTED, REVIEW_PENDING, real-backend verification BLOCKED |
| TASK-38 Approval Inbox and Mission Control | IMPLEMENTED, REVIEW_PENDING, real-backend verification BLOCKED |
| TASK-43 Remaining menu slices | IMPLEMENTED, REVIEW_PENDING, real-backend verification BLOCKED |
| TASK-57 Context Inspector | IMPLEMENTED, REVIEW_PENDING, real-backend verification BLOCKED |

- Candidate SHA: NONE yet. No combined candidate branch exists (requested in Comment B of `pr28-acceptance-comments.md`).
- Tests executed in the latest real local run (fixture based, no real backend): vitest 394 executed, 394 passed, 0 failed, 0 skipped. Playwright shell and csp projects 37 executed, 37 passed, 0 failed, 0 skipped. `gen:api` no drift, typecheck, lint and build pass. Playwright `stack` and `stack-auth` projects were not run.
- Remaining mandatory dependencies: combined candidate with `frontend` service; Dex disposable identity with tenant membership; seeded synthetic reconciliation demo records; typed Activation and Capability schemas; `APP_READY=true` and `HAS_LOGIN=true` browser CI; the operations listed above as not served.
- Elephant-Goldfish review: REVIEW_PENDING. No official review artifact exists. Semantic review artifacts will be written to `.agents/tasks/task-frontend-final-integration/<date>-<time>-review.md`; none has been written.

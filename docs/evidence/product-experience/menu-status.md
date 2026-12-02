# Menu status

Base SHA: **b690bdd** (origin/chore/ci-strategy, merged). Combined candidate SHA: **not published** (checked with `git fetch` at FEAT-002 of task-frontend-finalization: no combined candidate branch exists; `origin/feat/operational-readiness` is 2a5774f, the SRE branch, and `contracts/` is unchanged against b690bdd). Local head with the live specs: unpushed commits on `feat/product-experience` above published 522f596. Vocabulary: IMPLEMENTED (code and unit tests), INTEGRATION_VERIFIED (a browser run against a real backend, none exists), REVIEW_PENDING (awaiting independent review), BLOCKED (cannot be verified for the stated reason).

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
- Test counts change per commit and are not tracked here. See the CI output, or the measured line below for the commit it names. `gen:api` no drift, typecheck, lint and build pass locally. Playwright `stack` and `stack-auth` projects were not run.
- Remaining mandatory dependencies: combined candidate with `frontend` service; Dex disposable identity with tenant membership; seeded synthetic reconciliation demo records; typed Activation and Capability schemas; `APP_READY=true` and `HAS_LOGIN=true` browser CI; the operations listed above as not served.
- Elephant-Goldfish review: REVIEW_PENDING. No official review artifact exists. Semantic review artifacts will be written to `.agents/tasks/task-frontend-final-integration/<date>-<time>-review.md`; none has been written.

## Live acceptance preparation (task-frontend-finalization FEAT-002)

Status of every menu is unchanged: none is INTEGRATION_VERIFIED, because no live stack ran. Specs now exist that will prove it once a candidate runs, see `live-acceptance-runbook.md`.

| Menu | Status | Live specs (enumerated, NOT RUN, no stack) | Blocking operations |
|---|---|---|---|
| UI-M01 Overview | IMPLEMENTED, REVIEW_PENDING; live BLOCKED | `auth.screenshots`, `auth.a11y` (populated reads) | api_093, api_050, api_010 |
| UI-M02 Mission Control | IMPLEMENTED, REVIEW_PENDING; live BLOCKED | `auth.runs` Mission Control, SSE, commands, cancel; `auth.perf` | api_046, api_048, api_051, api_052, api_055 |
| UI-M03 Workflow Studio | IMPLEMENTED, REVIEW_PENDING; live BLOCKED | `auth.config` workflows | api_020 to api_026, api_070 |
| UI-M04 Forge Registry | IMPLEMENTED, REVIEW_PENDING; BLOCKED | `auth.config` connectors | api_010 to api_016 |
| UI-M05 Agent Profiles | IMPLEMENTED, REVIEW_PENDING; BLOCKED | `auth.screenshots` only | api_030 to api_033 |
| UI-M06 Governance Center | IMPLEMENTED, REVIEW_PENDING; BLOCKED | `auth.config` activations and capabilities | api_070 to api_072, api_015, api_110 to api_114 |
| UI-M07 Approval Inbox | IMPLEMENTED, REVIEW_PENDING; BLOCKED | `auth.runs` approvals | api_050 to api_053 |
| UI-M08 Run Explorer | IMPLEMENTED, REVIEW_PENDING; live BLOCKED | `auth.session`, `auth.runs` shadow, execution, verification, reconcile, audit | api_046, api_048, api_090, api_100 |
| UI-M09 Context Inspector | IMPLEMENTED, REVIEW_PENDING; BLOCKED | `auth.runs` context | api_047 |
| UI-M10 Evaluation Lab | IMPLEMENTED, REVIEW_PENDING; BLOCKED | `auth.runs` evaluation evidence | api_060 to api_064, api_080 to api_082 |
| UI-M11 Operations | IMPLEMENTED, REVIEW_PENDING; live BLOCKED | `auth.a11y`, `auth.screenshots` | api_003, api_093 |
| UI-M12 Documentation | IMPLEMENTED, REVIEW_PENDING | `auth.screenshots` (bundled content, no backend) | none |
| UI-M13 Settings | IMPLEMENTED, REVIEW_PENDING; BLOCKED | `auth.session-lifecycle` workspace switch | api_005, api_091, api_092, api_110 to api_112, api_115, api_116 |

Test counts measured at this commit (local, no backend): vitest 33 files, 403 tests passed. Playwright `chromium` (shell, csp, a11y) 218 passed. `gen:api` no drift, typecheck, lint, build pass. Playwright `--list` with `E2E_BASE_URL` and `E2E_USER` set enumerates 72 `stack-auth` tests in 7 files (`auth.config` 6, `auth.perf` 1, `auth.runs` 14, `auth.screenshots` 26, `auth.session-lifecycle` 4, `auth.session` 1, `auth.a11y` 20) and 4 `stack` anonymous tests in 1 file. The earlier "76 stack-auth tests in 8 files" mixed the two projects. Many are parameterized, so the literal `test(` call count is lower. They were not run against a stack. With `E2E_BASE_URL=https://127.0.0.1:1`, the `auth.session-lifecycle` and `auth.config` specs failed at sign-in as designed (none passed or skipped vacuously).

Missing operations by exact id: api_070, api_071 and api_015 (empty response schemas in the contract), api_072, api_046, api_047, api_050 to api_055, api_063, api_090, api_005, api_010 to api_014, api_020 to api_026. CI identity provisioning entry point: not provided (`docs/operations/INTEGRATION_FINDINGS.md` on `origin/feat/operational-readiness`, section "CI identity provisioning"), so `stack-auth` cannot run in CI.

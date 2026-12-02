# Endpoint coverage matrix

Source of truth: `contracts/openapi.json` (every operation). Frontend status is computed from `frontend/src` (non-test files) by searching for the literal path. Browser test evidence means a vitest/jsdom test that calls the path through the fake backend. **Integration SHA: b690bdd** (`origin/chore/ci-strategy`, merged into `feat/product-experience`). Backend status was read from `backend/src/relayforge/api/**` at that SHA. Routes served there: `GET /v1/me`, `GET /health/live`, `GET /health/ready`, `POST /v1/runs`, `GET /v1/runs`, `GET /v1/runs/{id}`, `POST /v1/runs/{id}/commands`, `POST /v1/runs/{id}/cancel`, `GET /v1/runs/{id}/commands`, `GET /v1/runs/{id}/events`. Every other contract operation is still NOT SERVED.

**Real-backend evidence.** The run group (api_040 to api_045, api_049) and api_002 were exercised against the real API over HTTP (PostgreSQL 16 with Alembic 0001 to 0003, no Temporal) and the recorded responses are replayed through the frontend in `frontend/src/testing/realBackend/realBackendContract.test.ts`. This is contract evidence at the HTTP layer. No browser ran against a real backend (no OIDC provider), so no menu is INTEGRATION_VERIFIED. See `real-backend-contract-capture.md` and `menu-status.md`.

Typed binding: every USED operation is called through the generated openapi-fetch client (`client.GET/POST/PUT/PATCH`) or through `src/api/operations.ts`, which switches over literal contract paths. `raw()` was removed.

| Menu | Operation | Method and path | Request schema | Response | Auth | Backend status (read-only check) | Backend source | Frontend | Unit tests referencing it |
|---|---|---|---|---|---|---|---|---|---|
| Agent Profiles, Shell, Workflow Studio | api_030 | `GET /v1/model-profiles` | - | 200 Page_ModelProfile | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Agent Profiles, Shell, Workflow Studio | api_031 | `POST /v1/model-profiles` | ModelProfileCreate | 201 ModelProfile | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Agent Profiles, Shell, Workflow Studio | api_032 | `GET /v1/prompt-versions` | - | 200 Page_PromptVersion | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Agent Profiles, Shell, Workflow Studio | api_033 | `POST /v1/prompt-versions` | PromptVersionCreate | 201 PromptVersion | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Approval Inbox, Mission Control, Overview, Shell | api_050 | `GET /v1/approvals` | - | 200 Page_ApprovalView | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 4 files |
| Approval Inbox, Mission Control, Shell | api_051 | `GET /v1/approvals/{id}` | - | 200 ApprovalView | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 4 files |
| Approval Inbox, Mission Control | api_052 | `POST /v1/approvals/{id}/decision` | ApprovalDecisionRequest | 200 ApprovalView | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Approval Inbox | api_053 | `POST /v1/approvals/{id}/revoke` | ApprovalRevokeRequest | 200 ApprovalView | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Context Inspector, Shell | api_047 | `GET /v1/runs/{id}/context` | - | 200 inline | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 8 files |
| Evaluation Lab, Governance Center, Shell, Workflow Studio | api_070 | `GET /v1/activations` | - | 200 Page_Activation | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Evaluation Lab, Governance Center, Shell, Workflow Studio | api_071 | `POST /v1/activations` | inline | 201 Activation | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Evaluation Lab, Governance Center | api_072 | `POST /v1/activations/{id}/revoke` | inline | 200 Activation | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Evaluation Lab | api_060 | `GET /v1/eval-datasets` | - | 200 Page_EvalDataset | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Evaluation Lab | api_061 | `POST /v1/eval-datasets` | inline | 201 EvalDataset | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Evaluation Lab, Shell | api_063 | `GET /v1/eval-runs` | - | 200 Page_EvalRunSummary | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Evaluation Lab, Shell | api_062 | `POST /v1/eval-runs` | inline | 202 inline | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Evaluation Lab | api_064 | `GET /v1/eval-runs/{id}` | - | 200 EvalRun | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Evaluation Lab | api_081 | `GET /v1/feedback` | - | 200 Page_Feedback | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Evaluation Lab | api_080 | `POST /v1/feedback` | inline | 201 Feedback | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Evaluation Lab | api_082 | `POST /v1/feedback/{id}/review` | inline | 200 Feedback | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Forge Registry, Governance Center, Shell | api_015 | `GET /v1/capabilities` | - | 200 Page_Capability | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Forge Registry, Overview, Shell | api_010 | `GET /v1/connectors` | - | 200 Page_Connector | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Forge Registry, Overview, Shell | api_011 | `POST /v1/connectors` | inline | 201 Connector | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Forge Registry, Shell | api_012 | `GET /v1/connectors/{id}` | - | 200 Connector | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Forge Registry | api_013 | `POST /v1/connectors/{id}/revisions` | inline | 201 ConnectorRevision | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Forge Registry | api_016 | `POST /v1/connectors/{id}/revisions/{revision_id}/revoke` | inline | 200 ConnectorRevision | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Forge Registry | api_014 | `POST /v1/connectors/{id}/validate` | inline | 202 inline | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Governance Center, Shell | api_113 | `GET /v1/grants` | - | 200 Page_Grant | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Governance Center, Shell | api_114 | `POST /v1/grants` | inline | 201 Grant | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Governance Center, Settings, Shell | api_110 | `GET /v1/memberships` | - | 200 Page_Membership | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Governance Center, Settings, Shell | api_111 | `POST /v1/memberships` | inline | 201 Membership | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Governance Center, Settings | api_112 | `PATCH /v1/memberships/{id}` | inline | 200 Membership | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Governance Center, Shell, Workflow Studio | api_034 | `GET /v1/policies` | - | 200 Page_Policy | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 3 files |
| Governance Center, Shell, Workflow Studio | api_035 | `POST /v1/policies` | PolicyCreate | 201 Policy | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Governance Center, Shell, Workflow Studio | api_036 | `GET /v1/privacy-policies` | - | 200 Page_PrivacyPolicy | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Governance Center, Shell, Workflow Studio | api_037 | `POST /v1/privacy-policies` | PrivacyPolicyCreate | 201 PrivacyPolicy | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Mission Control, Run Explorer, Shell | api_042 | `GET /v1/runs/{id}` | - | 200 Run | session cookie (CSRF on unsafe) | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/runs.py:290 | USED | 8 files |
| Mission Control, Run Explorer, Shell | api_046 | `GET /v1/runs/{id}/actions` | - | 200 Page_ActionView | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 8 files |
| Mission Control | api_044 | `POST /v1/runs/{id}/cancel` | inline | 202 Command | session cookie (CSRF on unsafe) | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/runs.py:332 | USED | 5 files |
| Mission Control, Run Explorer, Shell | api_049 | `GET /v1/runs/{id}/commands` | - | 200 Page_Command | session cookie (CSRF on unsafe) | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/runs.py:360 | USED | 8 files |
| Mission Control, Run Explorer, Shell | api_043 | `POST /v1/runs/{id}/commands` | CommandCreate | 202 Command | session cookie (CSRF on unsafe) | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/runs.py:304 | USED | 5 files |
| Operations | api_003 | `GET /health/detail` | - | 200 inline | public | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Operations | api_002 | `GET /health/ready` | - | 200 inline | public | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/health.py:19 | USED | 1 files |
| Operations, Overview, Shell | api_093 | `GET /v1/operations` | - | 200 Operations | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Overview, Run Explorer, Shell, Workflow Studio | api_041 | `GET /v1/runs` | - | 200 Page_Run | session cookie (CSRF on unsafe) | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/runs.py:246 | USED | 8 files |
| Overview, Run Explorer, Shell, Workflow Studio | api_040 | `POST /v1/runs` | RunCreate | 202 inline | session cookie (CSRF on unsafe) | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/runs.py:228 | USED | 5 files |
| Run Explorer | api_055 | `POST /v1/actions/{id}/reconcile` | ReconcileRequest | 202 Reconciliation | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Run Explorer | api_090 | `GET /v1/audit` | - | 200 Page_AuditEvent | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Run Explorer, Settings | api_091 | `POST /v1/audit/exports` | inline | 202 AuditExport | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Run Explorer, Settings | api_092 | `GET /v1/audit/exports/{id}` | - | 200 AuditExport | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 2 files |
| Run Explorer | api_048 | `GET /v1/runs/{id}/artifacts` | - | 200 Page_Artifact | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 8 files |
| Settings | api_115 | `GET /v1/workspace-settings` | - | 200 WorkspaceSettings | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Settings | api_116 | `PATCH /v1/workspace-settings` | inline | 200 WorkspaceSettings | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Shell, Workflow Studio | api_020 | `GET /v1/contracts` | - | 200 Page_Contract | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Shell, Workflow Studio | api_021 | `POST /v1/contracts` | inline | 201 Contract | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Shell, Workflow Studio | api_025 | `GET /v1/contracts/{id}/diff` | - | 200 inline | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Shell, Workflow Studio | api_023 | `GET /v1/contracts/{id}/revisions` | - | 200 Page_ContractRevisionSummary | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Shell, Workflow Studio | api_024 | `GET /v1/contracts/{id}/revisions/{revision_id}` | - | 200 ContractRevision | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Shell, Shell/session | api_004 | `GET /v1/me` | - | 200 Me | session cookie (CSRF on unsafe) | SERVED here | backend/src/relayforge/api/auth/router.py:144 | USED | 4 files |
| Shell, Shell/session | api_005 | `GET /v1/workspaces` | - | 200 Page_Workspace | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Workflow Studio | api_022 | `PUT /v1/contracts/{id}/draft` | ContractDraft | 200 ContractRevision | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| Workflow Studio | api_026 | `POST /v1/contracts/{id}/publish` | inline | 201 ContractRevision | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | USED | 1 files |
| - | api_001 | `GET /health/live` | - | 200 inline | public | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/health.py:14 | UNUSED | 0 files |
| - | api_101 | `POST /v1/artifacts` | - | 201 Artifact | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | UNUSED | 1 files |
| Run Explorer | api_100 | `GET /v1/artifacts/{id}` | - | 200 Artifact | session cookie (CSRF on unsafe) | NOT SERVED (no route in any inspected backend branch) | - | LINK ONLY (download href in `src/pages/runs/runModel.tsx:167`, no fetch) | 2 files |
| Mission Control | api_045 | `GET /v1/runs/{id}/events` | - | 200 text/event-stream | session cookie (CSRF on unsafe) | SERVED here (integration SHA b690bdd) | backend/src/relayforge/api/runs.py:389 | STREAM (`src/sse/runStream.ts`, URL in `src/pages/mission/index.tsx`) | 8 files |

## Non-contract routes used by the frontend

| Route | Use | Backend status | Source |
|---|---|---|---|
| `POST /auth/logout` | Sign out (204, CSRF header required, cookies cleared). Not in `contracts/openapi.json`. | SERVED here | `backend/src/relayforge/api/auth/router.py:130` |
| `GET /auth/login` | Sign-in redirect (browser navigation). | SERVED here | `backend/src/relayforge/api/auth/router.py:97` |
| `GET /v1/runs/{id}/events` (SSE) | Read with `fetch`, not openapi-fetch, because the body is a stream. Path is in the contract. | SERVED here (b690bdd) | `backend/src/relayforge/api/runs.py:389` |

## Operations not used by the frontend

- `GET /health/live` (api_001). Health probe, not a console feature.
- `POST /v1/artifacts` (api_101). No upload UI exists.

## Live spec coverage (task-frontend-finalization FEAT-002)

Live Playwright specs (`frontend/e2e/stack/auth.*.spec.ts`) reference these operations: api_004, api_005, api_010, api_011, api_014, api_015, api_020, api_023, api_026, api_040 to api_047, api_049 to api_052, api_055, api_063, api_070, api_090. None ran against a live stack. Each skips with the operation id when its operation answers 404, 405 or 501. api_070, api_071 and api_015 have empty response schemas, so no spec builds an activation or capability payload. See `live-acceptance-runbook.md`.

## PR #39 typed contract (feat/contract-typed-v2 at 1154a8d): binding impact

Read-only assessment of `git show origin/feat/contract-typed-v2:contracts/openapi.json` against the contract this branch is generated from (`origin/chore/ci-strategy` b690bdd). PR #39 is unmerged and owned by the principal, so `feat/product-experience` stays on the b690bdd contract and `npm run gen:api` shows no drift here. The binding changes are prepared on the local branch `feat/product-experience-typed-v2` (this branch merged with `origin/feat/contract-typed-v2`, one binding commit on top, nothing pushed).

Totals: 66 operations became 72, schemas 89 became 177. No operation was removed or moved. 59 existing operations changed in their description or schema, 6 are new, 7 are unchanged. Every mutation declares `Idempotency-Key` and `x-csrf`, which the client already sends. Backend handlers for the new operations are not implemented at any inspected head, so no new operation is served.

Type check on the merged tree failed with 29 errors in 14 files. The type checker cannot see one further break: the contract diff query takes revision numbers, and loose query values compiled. Both classes are fixed on the v2 branch (api_025 below). The full local suite passes on that branch (see `menu-status.md` for the SHA and results).

NOT_IN_SPEC (API_CONTRACTS section 5.9, GAP-07, GAP-08, GAP-13): model compatibility runner, policy outcome preview, run steps list, tenant event stream, global search and capability enablement. The UI keeps each of these absent or unavailable. None is bound.

| Operation | Method and path | Change in #39 | Frontend | Impact and action on the v2 branch |
|---|---|---|---|---|
| api_001 | `GET /health/live` | UNCHANGED | NOT USED |  |
| api_002 | `GET /health/ready` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_003 | `GET /health/detail` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_004 | `GET /v1/me` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_005 | `GET /v1/workspaces` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_006 | `POST /v1/session/workspace` | NEW | NOT USED | NEW. Select workspace for the session. The frontend switches through an X-Workspace probe on GET /v1/me. Binding it is optional and not done. NOT bound. |
| api_007 | `POST /auth/logout` | NEW | USED | NEW. Logout. SessionProvider.signOut already posts /auth/logout with the CSRF header outside the generated client. No change needed. |
| api_010 | `GET /v1/connectors` | CHANGED | USED | protocol and lifecycle_state queries are enums. |
| api_011 | `POST /v1/connectors` | CHANGED | USED | Typed body: protocol enum, SecretRef typed as {provider, ref, version}. The protocol list is validated before sending. |
| api_012 | `GET /v1/connectors/{id}` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_013 | `POST /v1/connectors/{id}/revisions` | CHANGED | USED | Typed body: SecretRef typed as {provider, ref, version}. |
| api_014 | `POST /v1/connectors/{id}/validate` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_015 | `GET /v1/capabilities` | CHANGED | USED | effect_class query is an enum (READ, WRITE). |
| api_016 | `POST /v1/connectors/{id}/revisions/{revision_id}/revoke` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_017 | `GET /v1/connectors/{id}/validations/{validation_id}` | NEW | NOT USED | NEW. Connector validation status read. Not bound. Registry shows validation state from the connector reads. |
| api_020 | `GET /v1/contracts` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_021 | `POST /v1/contracts` | CHANGED | USED | Typed ContractCreate.draft (ContractDraft). The form edits JSON, so members are validated by the server. |
| api_022 | `PUT /v1/contracts/{id}/draft` | CHANGED | USED | Typed ContractDraft body. The form edits JSON, so members are validated by the server. |
| api_023 | `GET /v1/contracts/{id}/revisions` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_024 | `GET /v1/contracts/{id}/revisions/{revision_id}` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_025 | `GET /v1/contracts/{id}/diff` | CHANGED | USED | Query takes revision NUMBERS (from and to are integers). The Compare tab sent revision ids. Fixed to send revision_no. Runtime break that the type checker could not see (query values were loose). |
| api_026 | `POST /v1/contracts/{id}/publish` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_027 | `GET /v1/contracts/{id}` | NEW | NOT USED | NEW. Contract detail read. Not bound. Studio uses the revisions list and revision reads. |
| api_028 | `POST /v1/contracts/{id}/draft` | NEW | NOT USED | NEW. Create a draft from a published revision. Not bound. Studio edits the existing draft only. |
| api_030 | `GET /v1/model-profiles` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_031 | `POST /v1/model-profiles` | CHANGED | USED | Typed ModelProfileCreate. The form edits JSON, so members are validated by the server. |
| api_032 | `GET /v1/prompt-versions` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_033 | `POST /v1/prompt-versions` | CHANGED | USED | Typed PromptVersionCreate. The form edits JSON, so members are validated by the server. |
| api_034 | `GET /v1/policies` | CHANGED | USED | diff_from query is an integer version number. |
| api_035 | `POST /v1/policies` | CHANGED | USED | Typed PolicyCreate (PolicyRule[]). The form edits JSON, so members are validated by the server. |
| api_036 | `GET /v1/privacy-policies` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_037 | `POST /v1/privacy-policies` | CHANGED | USED | Typed PrivacyPolicyCreate. The form edits JSON, so members are validated by the server. |
| api_040 | `POST /v1/runs` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_041 | `GET /v1/runs` | UNCHANGED | USED |  |
| api_042 | `GET /v1/runs/{id}` | UNCHANGED | USED |  |
| api_043 | `POST /v1/runs/{id}/commands` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_044 | `POST /v1/runs/{id}/cancel` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_045 | `GET /v1/runs/{id}/events` | UNCHANGED | NOT USED |  |
| api_046 | `GET /v1/runs/{id}/actions` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_047 | `GET /v1/runs/{id}/context` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_048 | `GET /v1/runs/{id}/artifacts` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_049 | `GET /v1/runs/{id}/commands` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_050 | `GET /v1/approvals` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_051 | `GET /v1/approvals/{id}` | UNCHANGED | USED |  |
| api_052 | `POST /v1/approvals/{id}/decision` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_053 | `POST /v1/approvals/{id}/revoke` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_055 | `POST /v1/actions/{id}/reconcile` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_060 | `GET /v1/eval-datasets` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_061 | `POST /v1/eval-datasets` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_062 | `POST /v1/eval-runs` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_063 | `GET /v1/eval-runs` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_064 | `GET /v1/eval-runs/{id}` | UNCHANGED | USED |  |
| api_070 | `GET /v1/activations` | CHANGED | USED | status query is an enum (ACTIVE, STALE, REVOKED, EXPIRED). |
| api_071 | `POST /v1/activations` | CHANGED | USED | scope is {modes: RunMode[]}. Both publish forms now validate modes (live, shadow, dry_run). Default scope is shadow. |
| api_072 | `POST /v1/activations/{id}/revoke` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_080 | `POST /v1/feedback` | CHANGED | USED | kind is an enum (PLAN, INCORRECT_RESULT, FAILURE, OTHER). The feedback form uses a select. |
| api_081 | `GET /v1/feedback` | CHANGED | USED | review_state query is an enum (PENDING, ACCEPTED, REJECTED). |
| api_082 | `POST /v1/feedback/{id}/review` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_090 | `GET /v1/audit` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_091 | `POST /v1/audit/exports` | CHANGED | USED | filter.from and filter.to are required. Settings and Run Explorer export controls now require both ends of the window. |
| api_092 | `GET /v1/audit/exports/{id}` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_093 | `GET /v1/operations` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_100 | `GET /v1/artifacts/{id}` | CHANGED | NOT USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_101 | `POST /v1/artifacts` | CHANGED | NOT USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_110 | `GET /v1/memberships` | CHANGED | USED | status query is an enum (ACTIVE, REVOKED). |
| api_111 | `POST /v1/memberships` | CHANGED | USED | principal_ref is typed {issuer, subject}. The old cast was removed. |
| api_112 | `PATCH /v1/memberships/{id}` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_113 | `GET /v1/grants` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_114 | `POST /v1/grants` | CHANGED | USED | Description or schema detail changed. Compiles and tests pass with no code change. |
| api_115 | `GET /v1/workspace-settings` | UNCHANGED | USED | WorkspaceSettings.run_budget_ceilings are Dec strings. parseSettings now reads decimal strings, which it previously showed as NOT SET. |
| api_116 | `PATCH /v1/workspace-settings` | CHANGED | USED | Quotas typed (4 nullable fields), budgets are Dec strings. The Quotas tab sends only the four quota fields and budgets as decimal strings. |
| api_117 | `POST /v1/grants/{id}/revoke` | NEW | NOT USED | NEW. Grant revoke. Not bound. Governance lists and creates grants only. |

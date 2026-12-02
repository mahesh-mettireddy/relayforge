# Drafted contract-gap comments for PR #28

Status: **drafted, not posted.** Posting is done by the caller (`gh api repos/mahesh-mettireddy/relayforge/issues/28/comments -f body=@<file>` or `-f body="$(cat ...)"`). Each section below is one comment body. Source references were read from this branch (`feat/product-experience` at 696eb4e) and, where noted, from `origin/feat/task-20-api` with `git show`. Line numbers are for those revisions.

Evidence for the matrix behind these comments: `endpoint-coverage-matrix.md`.

## Comment 1: no workspace switch for cookie sessions, and X-Workspace takes a slug

The console sends `X-Workspace` on every request (`frontend/src/api/client.ts`, `WORKSPACE_HEADER`) and clears caches, cancels queries and closes SSE when the user picks another workspace (`frontend/src/session/sessionScope.ts` `reset()`). The backend cannot complete the switch for a browser session:

- `backend/src/relayforge/api/auth/router.py:27` defines `WORKSPACE_HEADER = "X-Workspace"`. It is read only in the bearer branch of `authenticate`, `router.py:55-65` (`self.sessions.select_workspace(..., request.headers.get(WORKSPACE_HEADER))`). The cookie branch at `router.py:66-74` ignores it, so a cookie session stays in the workspace chosen at login.
- `backend/src/relayforge/infrastructure/identity/sessions.py:102` `select_workspace(issuer, subject, requested_slug)` matches on `w.slug`, not on the workspace id. The frontend therefore sends the slug from `GET /v1/workspaces`.
- `GET /auth/login` (`router.py:97-106`) takes no `workspace` parameter. Only `GET /auth/callback` (`router.py:108-115`) accepts `?workspace=<slug>`, and the browser never controls the callback query.
- `contracts/openapi.json` has no switch operation, and `docs/API_CONTRACTS.md` API-004 and API-005 (lines 234-235) describe none.

Frontend behavior until this is resolved: the switcher requests the slug, then compares `Me.workspace_id` from the next `GET /v1/me`. If it differs, the shell shows "The server did not switch workspace" (`frontend/src/layout/AppShell.tsx`, `frontend/src/pages/settings/ProfileTab.tsx`) and the profile tab explains that signing out and in is required. Nothing is faked.

Question: should the contract add a session workspace switch (for example `POST /v1/session/workspace { slug }` that rotates the session) or accept `?workspace=` on `/auth/login`?

## Comment 2: `GET /v1/workspaces` is in the contract but no route serves it

- Contract: `contracts/openapi.json:14186` (`/v1/workspaces`, api_005), `docs/API_CONTRACTS.md:235`.
- Backend: the data exists (`backend/src/relayforge/infrastructure/identity/sessions.py:88` `SessionService.workspaces`), but `backend/src/relayforge/api/auth/router.py` registers only `/auth/login` (97), `/auth/callback` (108), `/auth/logout` (130), `/auth/session/rotate` (137) and `/v1/me` (144). No branch checked (`origin/feat/task-20-api`, `task-33-run-workflow`, `task-44-mcp-demo`, `task-27-shadow`) adds the route.

Frontend behavior: the workspace list shows "Unavailable" and the switcher is disabled when the call fails with 404, 501 or 503.

## Comment 3: `GET /v1/me` body is narrower than `Me` and `PrincipalRef`

- Contract: `contracts/openapi.json:15355` (`Me`), `PrincipalRef` at `contracts/openapi.json:15925` requires `id`, `display_name`, `kind`.
- Backend: `backend/src/relayforge/api/auth/router.py:149-154` returns `principal: {"id": ...}` only.

Frontend behavior: `parseMe` (`frontend/src/session/SessionProvider.tsx`) treats `display_name` as null and `kind` as `HUMAN` when absent, and the header shows the id. Please either return the declared fields or relax the contract.

## Comment 4: `ContractDraft` declares no properties, so the draft capability set has no wire field

- Contract: `contracts/openapi.json:15116` (`ContractDraft`, `properties: {}`, `x-relayforge-skeleton: true`). `PUT /v1/contracts/{id}/draft` (API-022, `docs/API_CONTRACTS.md:255`) and `POST /v1/contracts` (API-021, line 254) take it.
- `docs/DATA_MODEL.md` DATA-T14 (`contract_revisions`) lists `input_schema`, `output_schema`, `business_assertions`, `budgets`, `default_mode`, `approval_policy`, `evaluation_requirements`, `step_graph` and the four `*_version_id` references. The capability set is the separate table DATA-T15 `contract_revision_capabilities`. No document names the request field.

Frontend behavior: the draft form sends the DATA-T14 column names and no longer sends `capability_ids` (an invented key). The form shows "UNAVAILABLE: the capability set of a draft has no field in the public contract". Publish validation of the capability set (API-026, `docs/API_CONTRACTS.md:259`) therefore cannot be exercised from the console. Please define the field (name and shape) in `ContractDraft`.

## Comment 5: other skeleton schemas that block typed request bodies

openapi-typescript renders `type: object` without properties as an empty record, so these request fields are narrowed through one helper (`objectField` in `frontend/src/api/operations.ts`) instead of typed fields:

| Operation | Skeleton | Contract line |
|---|---|---|
| `POST /v1/model-profiles` | `ModelProfileCreate` | `contracts/openapi.json:15391` |
| `POST /v1/privacy-policies` | `PrivacyPolicyCreate` | `contracts/openapi.json:15960` |
| `POST /v1/prompt-versions` | `PromptVersionCreate` | `contracts/openapi.json` (`PromptVersionCreate`) |
| `POST /v1/connectors`, `POST /v1/connectors/{id}/revisions` | `read_secret_ref`, `write_secret_ref` are bare `object` | `contracts/openapi.json` (`/v1/connectors`) |
| `POST /v1/activations` | `scope` has no schema | `contracts/openapi.json` (`/v1/activations`) |
| `POST /v1/memberships` | `principal_ref` is bare `object` (`PrincipalRef` exists) | `contracts/openapi.json` (`/v1/memberships`) |
| `POST /v1/runs` | `RunCreate.inputs` is `Record<string, never>` while the backend DTO is `dict[str, Any]` | `contracts/openapi.json:16361`, `origin/feat/task-20-api:backend/src/relayforge/api/runs.py:57-63` |

`model_profiles.secret_ref` is backed by `docs/DATA_MODEL.md` DATA-T17 (line 372), and `read_secret_ref` and `write_secret_ref` by DATA-T09 `connector_revisions` (lines 270-271), so those names are kept. Response schemas for the same entities are also skeletons, so pages read fields defensively and show UNKNOWN for anything missing.

## Comment 6: operations in the contract that no backend branch serves

Only these routes exist in any inspected backend: on this branch `/v1/me` plus `/auth/*`; on `origin/feat/task-20-api` additionally `/health/live`, `/health/ready` (`backend/src/relayforge/api/health.py:14,19`) and `POST /v1/runs` (`runs.py:228`), `GET /v1/runs` (246), `GET /v1/runs/{id}` (290), `POST /v1/runs/{id}/commands` (304), `POST /v1/runs/{id}/cancel` (332), `GET /v1/runs/{id}/commands` (360), `GET /v1/runs/{id}/events` (389).

Contract operations with no route in any inspected branch include `GET /v1/runs/{id}/actions` (`contracts/openapi.json:12276`), `/artifacts`, `/context`, `POST /v1/actions/{id}/reconcile`, all approvals, contracts, connectors, capabilities, profiles, policies, activations, evaluation, feedback, audit, memberships, grants, workspace-settings and operations. The full per-operation list is `docs/evidence/product-experience/endpoint-coverage-matrix.md`. The console shows an Unavailable state for each of them on 404, 501 or 503; it does not substitute data.

## Comment 7: `POST /auth/logout` is not in the OpenAPI document

`backend/src/relayforge/api/auth/router.py:130` serves it (204, requires a valid session and the CSRF header, revokes the session and clears cookies). `contracts/openapi.json` has no `/auth/*` path. The console calls it directly with `fetch` (`frontend/src/session/SessionProvider.tsx` `signOut`) and treats only 204 as signed out, so it is outside the generated typed client. Please add the auth routes to the contract or document them as out of contract.

## Comment 8: no grant revoke, connector validation status, contract detail or policy preview operations

Not in `contracts/openapi.json`: a grant revoke (only `GET /v1/grants` at api_113 and `POST /v1/grants` at api_114), a validation status read for `POST /v1/connectors/{id}/validate` (returns `validation_id` and `status_link` but no operation reads it), `GET /v1/contracts/{id}`, a model compatibility test, a policy outcome preview, and a start-draft-from-published operation. The console shows each as Unavailable.

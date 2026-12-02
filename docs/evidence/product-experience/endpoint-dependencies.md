# Endpoint dependencies and contract discrepancies

Status of every row: frontend code exists and passes fixture-based unit tests; **end-to-end verification against a real backend has not been done** (FRONTEND_CODE_COMPLETE_INTEGRATION_UNVERIFIED). "Missing verification" below therefore always includes a real-server run (T27 `ci-browser` / Compose) in addition to the item named.

## Cross-cutting

| Req | Endpoint | Backend dependency | Expected behavior | Frontend | Missing verification |
| --- | --- | --- | --- | --- | --- |
| UI-38 | all | ErrorEnvelope bodies | Show code, retryable, request id only | `src/api/client.ts` `toDisplayError` | real error bodies |
| UI-49 | `GET /v1/me`, `GET /v1/workspaces` | cookie session, tenant in identity | Query keys carry tenant and principal, cache purged on switch | `src/session`, `src/api/queryKeys.ts` | real cookie session, real switch |
| UI-91 | any 4xx with `field_errors` | server validation | Show field errors | `DisplayError.fieldErrors` (field and code only), not yet rendered per field | forms using it, real validation responses |
| UI-31 | none | none | Shortcuts, palette | `src/layout` | browser run with real app |

## Per menu

| Menu | Endpoints used | Backend dependency | Expected behavior | Frontend implementation | Missing end-to-end verification |
| --- | --- | --- | --- | --- | --- |
| UI-M01 Overview | `GET /v1/operations`, `/v1/runs`, `/v1/approvals`, `/v1/connectors` | list and ops endpoints served | Tiles show server counts, UNKNOWN or UNAVAILABLE otherwise | `src/pages/overview` | real counts, polling load |
| UI-M02 Mission Control | `GET /v1/runs/{id}`, `/actions`, `/commands`, `/artifacts`, `GET /v1/runs/{id}/events` (SSE), `POST /v1/runs/{id}/commands`, `POST /v1/runs/{id}/cancel`, `POST /v1/actions/{id}/reconcile`, approval endpoints | SSE with cursor, command ack vs applied state | Live graph; stored command shown as acknowledged until server reports applied | `src/pages/mission`, `src/sse` | real SSE (spk-06 workflow only covers the spike), reconnect, cursor expiry |
| UI-M03 Workflow Studio | `GET/POST /v1/contracts`, `PUT /v1/contracts/{id}/draft`, `GET /v1/contracts/{id}/diff`, `/revisions`, `/revisions/{revision_id}`, `POST /v1/contracts/{id}/publish`, `POST /v1/runs` | ETag/If-Match on drafts, server diff, publish eligibility | Draft and published are separate; diff is server-computed | `src/pages/studio` | real ETag conflicts, publish and start-run flow |
| UI-M04 Forge Registry | `GET/POST /v1/connectors`, `GET /v1/connectors/{id}`, `/revisions`, `POST .../validate`, `POST .../revisions/{id}/revoke`, `GET /v1/capabilities` | secret references resolved server side | Only `secret_ref` names sent or shown | `src/pages/registry` | real validation evidence, revoke |
| UI-M05 Agent Profiles | `GET/POST /v1/model-profiles`, `GET/POST /v1/prompt-versions` | immutable versions | New version instead of edit | `src/pages/agents` | real create, credential reference handling |
| UI-M06 Governance Center | `GET/POST /v1/policies`, `GET /v1/grants`, `GET/POST /v1/activations`, `POST /v1/activations/{id}/revoke`, `GET /v1/privacy-policies` | policy versions, activation scope | Diffs, confirmed revocation | `src/pages/governance` | real policy publish and revoke, activation scope values |
| UI-M07 Approval Inbox | `GET /v1/approvals`, `GET /v1/approvals/{id}`, `POST .../decision`, `POST .../revoke` | maker-checker, action hash binding | Exact review, decision confirmed by read-back, 409 handled | `src/pages/approvals` | real decisions, self-attestation rejection |
| UI-M08 Run Explorer | `GET /v1/runs`, `/v1/runs/{id}`, `/actions`, `/commands`, `/artifacts`, `/v1/artifacts/{id}`, `GET /v1/audit` | cursor paging, server filters | Filters and paging on the server | `src/pages/runs` | real paging, audit access |
| UI-M09 Context Inspector | `GET /v1/runs/{id}/context` | sanitized context metadata | Unknown values shown as UNKNOWN | `src/pages/context` | real context payload (TASK-25 dependency) |
| UI-M10 Evaluation Lab | `GET/POST /v1/eval-datasets`, `GET/POST /v1/eval-runs`, `GET /v1/eval-runs/{id}`, `GET /v1/feedback`, `POST /v1/feedback/{id}/review`, `POST /v1/activations` | report counts and gate fields | Counts with denominator, never zero for unknown | `src/pages/evaluations` | real report shape, activation gate |
| UI-M11 Operations | `GET /v1/operations` | measured metrics with window and sample size | UNKNOWN when unmeasured | `src/pages/operations` | real metrics |
| UI-M12 Documentation | none | none | Bundled markdown | `src/pages/docs` | none beyond content freshness |
| UI-M13 Settings | `GET /v1/me`, `GET /v1/memberships`, `PATCH /v1/memberships/{id}`, `GET/PATCH /v1/workspace-settings`, `POST /v1/audit/exports`, `GET /v1/audit/exports/{id}` | membership and quota enforcement | Edit quotas and retention, request audit export | `src/pages/settings` | real writes, export download |

## Contract discrepancies found

1. Most response and create-body schemas in `contracts/openapi.json` are skeletons without `properties`. Pages read fields by the names in `docs/DATA_MODEL.md` through defensive parsers (`lib.ts` or `kit.tsx` per page). Any naming difference in the real backend shows as UNKNOWN, not as a crash or a zero.
2. Request body key names are assumed, because the schemas do not define them: `capability_ids`, `input_schema`, `secret_ref`, the activation scope string, and the audit export filter `{from, to, event_type}`. These need confirming against the backend.
3. No workspace switch endpoint exists for cookie sessions. The client sends `X-Workspace`, which the server honours for bearer auth only. The UI shows "switch not applied" when `Me.workspace_id` differs from the request.
4. No `GET /v1/contracts/{id}`. Studio uses the list, `/revisions` and `/diff` instead.
5. No grant revoke endpoint, so Governance shows grants read and create only.
6. No connector validation status polling endpoint. The result of `POST .../validate` is the only evidence shown.
7. No model compatibility test endpoint for Agent Profiles.
8. No policy outcome preview endpoint in Governance.
9. No start-draft-from-published endpoint in Studio.
10. No logout endpoint (no `/auth` paths in the contract), so Settings has no sign-out control. The session provider also has no logout. Not added.
11. The `ErrorFieldError` schema includes a `message`. The UI does not display it (it may carry internal text); only `field` and `code` are exposed.

# Endpoint dependencies and contract discrepancies

Integration SHA: **b690bdd**. Status of every row: frontend code exists and passes fixture-based unit tests; **no browser run against a real backend has been done** (FRONTEND_CODE_COMPLETE_INTEGRATION_UNVERIFIED). The run endpoint group (api_040 to api_045, api_049) and api_002 additionally have HTTP-level evidence from the real API, replayed in `frontend/src/testing/realBackend/realBackendContract.test.ts` (see `real-backend-contract-capture.md`). "Missing verification" below therefore always includes a real-server run (T27 `ci-browser` / Compose) in addition to the item named.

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
| UI-M04 Forge Registry | `GET/POST /v1/connectors`, `GET /v1/connectors/{id}`, `/revisions`, `POST .../validate`, `POST .../revisions/{id}/revoke`, `GET /v1/capabilities` | secret references resolved server side | Only secret reference names sent or shown | `src/pages/registry` | real validation evidence, revoke |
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
2. Request body key names that are not in the schema are no longer assumed. `capability_ids` was removed from the contract draft body (no field exists, see gap comment 4). `input_schema` and the other draft keys follow DATA-T14 column names, `secret_ref` follows DATA-T17 and `read_secret_ref` and `write_secret_ref` are declared in the OpenAPI connector bodies. The activation scope and the audit export filter `{from, to, event_type}` remain unconfirmed by the schema. Where the schema is a bare object, one helper (`objectField` in `src/api/operations.ts`) narrows the value.
3. No workspace switch exists for cookie sessions. The backend reads `X-Workspace` only for bearer calls and matches it against the workspace slug (`backend/src/relayforge/api/auth/router.py:55-66`, `infrastructure/identity/sessions.py:102`). The console sends the slug, cancels queries, closes SSE and clears the cache, then shows "switch not applied" if `Me.workspace_id` is unchanged.
4. No `GET /v1/contracts/{id}`. Studio uses the list, `/revisions` and `/diff` instead.
5. No grant revoke endpoint, so Governance shows grants read and create only.
6. No connector validation status polling endpoint. The result of `POST .../validate` is the only evidence shown.
7. No model compatibility test endpoint for Agent Profiles.
8. No policy outcome preview endpoint in Governance.
9. No start-draft-from-published endpoint in Studio.
10. `POST /auth/logout` exists (`backend/src/relayforge/api/auth/router.py:130`) but is not in `contracts/openapi.json`. Settings and the header sign out through it, and only a 204 signs the user out.
11. The `ErrorFieldError` schema includes a `message`. The UI does not display it (it may carry internal text); only `field` and `code` are exposed.
12. `GET /v1/workspaces` is in the contract but no backend route serves it, and `GET /v1/me` returns a narrower principal than `Me`. See `pr28-contract-gap-comments.md`.
13. The full per-operation list with backend and frontend status is `endpoint-coverage-matrix.md`. Drafted PR #28 comments with source references are in `pr28-contract-gap-comments.md`.
14. `raw()` was removed. All reads and writes go through the generated client, and list or by-id reads go through `src/api/operations.ts`, which switches over literal contract paths. A path that is not in the contract does not compile.

## Added after integration at b690bdd (FEAT-004)

15. Served and recorded: api_040 `POST /v1/runs` answers 202 `{run_id, status, status_link, events_link, revision}` and an idempotent replay adds `Idempotent-Replayed: true`. Studio reads `run_id`. No request preflight exists, so Studio gating stays derived from published revision, mode and permission.
16. Served and recorded: `GET /v1/runs/{id}` returns the `Run` shape with an ETag, `budgets` as an array of `RunBudget`, and `last_event_sequence`, which the stream uses as its resume watermark.
17. Served and recorded: command and cancel acceptance returns `state: PERSISTED, delivery: PENDING`. With no worker, the run `status` stays unchanged while `pause_requested` is true and `pending_command_count` rises. The console shows these as stored, not applied.
18. Served and recorded: `GET /v1/runs/{id}/events` sends `retry: 3000`, frames `id/event/data`, `: keepalive` comments, `stream.snapshot_required` and `stream.closing`. A cursor past the head answers 409 `STREAM_CURSOR_AHEAD`, an expired cursor 410 `STREAM_CURSOR_EXPIRED`. The client resyncs on both.
19. `GET /health/ready` answers 503 with an ErrorEnvelope (`SERVICE_UNAVAILABLE`), not `{status: "not_ready"}`. The Operations page now treats any 503 from readiness as "Not ready". `GET /health/live` stays unused: it is a process probe with no console meaning.
20. Still not served, so these views show UNAVAILABLE and nothing else: `GET /v1/runs/{id}/actions` (api_046, Mission Control graph nodes beyond Plan and Context, Evidence tab), `GET /v1/runs/{id}/context` (api_047, Context Inspector), `GET /v1/runs/{id}/artifacts` (api_048), every approval, connector, contract, policy, evaluation, governance, settings, audit and operations endpoint, `GET /v1/workspaces`.
21. The recorded run events carry `data` payloads with run internals (for example `plan.revised {revision}`). The console reads `data` only for `clarification.requested.clarification_id` and never renders event data.

## Added for final integration review (FEAT-001)

22. Backend dependency, typed response schemas: `contracts/openapi.json` declares `Activation` and `Capability` as empty skeletons (`x-relayforge-skeleton`), so `api_070` (`GET /v1/activations`), `api_071` (`POST /v1/activations`) and `api_015` (`GET /v1/capabilities`) have no typed response schema. The frontend therefore parses them strictly against `docs/API_CONTRACTS.md` API-070/071 and `docs/DATA_MODEL.md` DATA-T47/T48 in `frontend/src/pages/studio/activationDto.ts`. Required: `id`, `contract_revision_id`, `effective_status` in ACTIVE, STALE, REVOKED, EXPIRED (no fallback to `status`), parseable `expires_at`, `stale_reason` null or string, `capability_ids` array of strings (absent means scope unknown). Capability descriptors need `id` and `effect_class` exactly READ or WRITE. Anything else keeps live runs disabled with an explicit reason. The backend should publish these schemas in the OpenAPI document so the generated types can replace the hand-written parser.

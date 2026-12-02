# RelayForge API Contracts

Status: design baseline for review. No endpoint has been implemented or tested.
Source of truth: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md) (cited as H§n). Map and invariants: [README.md](README.md).
Owned ID prefixes: `API` (conventions, endpoints, streams, internal gateway API), `ERR` (error codes), `PORT` (typed port signatures).
Sub-families: `API-C` conventions, `API-nnn` endpoints, `API-S` event stream rules, `API-G` internal reasoning gateway, `API-P` proposal schema rules.
State machines and dispatch semantics: [LLD.md](LLD.md). Tables and constraints: [DATA_MODEL.md](DATA_MODEL.md).

Scope notes:

- The REST API is the only public interface. There is no public tool-execution endpoint (H§10). The UI and any SDK call the same application use cases, with no admin bypass.
- The HTTP examples are schemas. They contain no secrets and no production seed data.
- Permission names in this file are the identifiers checked by the API. Role-to-permission mapping and resource-level rules belong to SECURITY.md. A role never replaces a resource check (H§1).
- If an endpoint is not implemented for a release, it returns `501 NOT_IMPLEMENTED` and the UI action must be absent or explicitly unavailable, never simulated (H§10).

## 1. Conventions

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| API-C-01 | Versioning. All business endpoints are under `/v1`. Health endpoints are unversioned (`/health/*`). The internal reasoning gateway uses `/internal/v1` and is never exposed publicly. Additive changes stay in `/v1`. A breaking change needs `/v2` and an ADR. | H§10 | T01, T26 | Backend |
| API-C-02 | OpenAPI. The OpenAPI document is generated from Pydantic models. Models use strict mode and `extra = forbid`. The generated document is committed as a snapshot, and CI fails when code and snapshot differ. The UI uses a client generated from the snapshot. Hand-written duplicate DTOs need a recorded reason. | H§3, H§10 | T01, T27 | Backend, Frontend |
| API-C-03 | Tenant resolution. The tenant is resolved from the authenticated identity plus the permitted workspace (session selection or a workspace claim verified against memberships). No request body, query or path field supplies a tenant ID. A request that names a tenant in a body field is rejected with 422 for the unknown field. The resolved tenant is set as transaction-local database context (DATA-RLS-03). | H§7, H§10 | T06 | Backend |
| API-C-04 | Authentication. Bearer OIDC or verified JWT for API clients, same-origin session cookie for the browser. Details (issuer, audience, algorithms, rotation, CSRF) are in SECURITY.md. Mutations authenticated by cookie require the CSRF mechanism defined there. Bearer tokens are never accepted in a URL, including for SSE. | H§9, H§10 | T06, T22 | Backend, Security |
| API-C-05 | Representations. IDs are UUID strings (lowercase, hyphenated). Timestamps are RFC 3339 UTC with `Z`. Money is `{ "amount": "<decimal string>", "currency": "<ISO 4217 uppercase>" }`. A decimal is always a JSON string, never a JSON number (DATA-HSH-01). Unknown values are `null` with a companion `state` field where it matters (for example `{ "value": null, "state": "UNKNOWN" }`). Unknown is never `0`. Enumerations are uppercase strings, except health states (`healthy`, `degraded`, `unavailable`, `unknown`) and run modes (`live`, `shadow`, `dry_run`), which follow H§8 and H§10. | H§7, H§10 | T03, T19, T24 | Backend |
| API-C-06 | Pagination. List endpoints use cursor pagination: `limit` (default 50, maximum 200, proposed defaults) and opaque `cursor`. Response is `{ "items": [...], "next_cursor": "<opaque>|null" }`. Order is `(created_at DESC, id DESC)` unless stated. A cursor is signed, bound to the tenant, the endpoint and the filter set, and a modified or foreign cursor returns 400 `CURSOR_INVALID`. Filters are applied on the server. No total count is promised. | H§10 | T06, T24 | Backend |
| API-C-07 | Limits. Maximum JSON body 1 MiB (proposed default). Artifact upload uses the per-artifact quota (DATA-ART-02) and returns 413 above it. Strings, arrays and object depth are bounded by the Pydantic models. Request header size and URL length are bounded at the proxy. Limits are configuration, and each limit has a test. | H§10 | T19, T21 | Backend |
| API-C-08 | Idempotency. Every `POST`, `PUT` and `PATCH` that creates or changes state requires an `Idempotency-Key` header (8 to 200 printable ASCII characters). Missing key returns 400 `IDEMPOTENCY_KEY_REQUIRED`. The key is scoped to actor, tenant and operation (DATA-T07). Same key and same request hash returns the stored response with the original status and `Idempotent-Replayed: true`. Same key and a different hash returns 409 `IDEMPOTENCY_KEY_REUSED`. A request still running returns 409 `IDEMPOTENCY_IN_PROGRESS` with `Retry-After`. Concurrent requests with one key produce one effect (T11). | H§10, INV-16 | T11 | Backend |
| API-C-09 | Compare-and-swap. A revisioned resource returns `ETag: "<revision>"`. A change request sends `If-Match: "<revision>"`. Missing header where required returns 428 `PRECONDITION_REQUIRED`. A stale value returns 412 `PRECONDITION_FAILED`. Where the contract uses an explicit body field (`expected_control_revision`, `expected_goal_revision`), a stale value returns 409 `REVISION_CONFLICT`. `expected_control_revision` is optional for the dominating, idempotent commands PAUSE, CANCEL and REVOKE_CAPABILITY and is recorded when present (D-A20). A stale approval or activation dependency returns 409 with its specific code (`APPROVAL_STALE`, `ACTIVATION_STALE`). The response of every conflict carries the current `ETag` when the caller may see it. The client must refetch and, for approvals, review again. | H§10, INV-08 | T09, T10 | Backend |
| API-C-10 | Asynchronous work. Endpoints that accept work and finish later return `202 Accepted` with a status link and never claim completion. Applies to run creation, commands, connector validation, evaluation runs, audit exports and reconciliation requests. The response is returned only after the durable commit (RF-05). | H§4 RF-05, H§10 | T05, T11, T14 | Backend |
| API-C-11 | Overload and availability. Rate limits return 429 `RATE_LIMITED` with `Retry-After` in seconds. Admission limits and quotas return 429 with a quota code. An unavailable dependency or a full bounded queue returns 503 with `Retry-After` and retry advice in the envelope. Invalid input returns 422. | H§7, H§10 | T19, T24 | Backend |
| API-C-12 | Safe errors. Responses never contain stack traces, SQL, provider error payloads, secrets or raw sensitive values. Messages are safe and stable. Cross-tenant or unauthorized resource IDs return 404 where revealing existence would leak, otherwise 403 (H§9). | H§9, H§10 | T06, T22 | Backend |
| API-C-13 | Request IDs. The server accepts an `X-Request-ID` of up to 64 characters from `[A-Za-z0-9._-]`, otherwise generates one, returns it in the header and in every error body, and records it in audit and traces. | H§13 | T22 | Backend |
| API-C-14 | Authorization order. For every request: authenticate, resolve tenant, check the permission, load the resource under tenant RLS, check resource-level authorization, then evaluate state and CAS. A denied privileged attempt writes an audit event (H§9). Approval, activation, evaluation, operations and administration use distinct permissions. | H§9 | T06, T09, T22 | Backend |
| API-C-15 | Audit. Every mutation, and every denied attempt at a privileged mutation, emits the audit event named in the endpoint table. Audit persistence failure blocks consequential writes with 503 `AUDIT_UNAVAILABLE`. Telemetry failure does not change the response. | H§13, INV-19 | T22 | Backend |
| API-C-16 | Secrets. No endpoint returns a raw secret. Connector, model profile and credential fields carry secret references (`{provider, ref, version}`) only. | H§4 RF-09, H§8 | T22, T28 | Backend |
| API-C-17 | Caching. Responses with tenant data set `Cache-Control: no-store`. Static documentation is public and carries no tenant data. | H§9 | T22 | Backend |
| API-C-18 | Webhooks and SDK. Signed completion webhooks are P1 and are not exposed until tested (H§10). A minimal Python client example is a P0 deliverable and a packaged SDK is P1. The client example uses only the endpoints in this file. | H§10 | T26 | Backend |

## 2. Error envelope and catalogue

### 2.1 Envelope

Every non-2xx response uses `Content-Type: application/json` and this body:

```json
{
  "code": "REVISION_CONFLICT",
  "message": "The resource changed since you read it.",
  "request_id": "<id>",
  "retryable": false,
  "field_errors": [ { "field": "inputs.business_date", "code": "invalid_date", "message": "Expected YYYY-MM-DD." } ],
  "details": { "current_revision": 8 }
}
```

`code`, `message`, `request_id` and `retryable` are always present. `field_errors` is present for 422 and 400 validation failures. `details` is optional, bounded, and contains only safe values (rule IDs, current revision, retry advice). `message` is safe to show to a user.

### 2.2 Error code catalogue

`Retryable` states whether the same request may succeed later without change. "Dynamic" means the server sets the flag per occurrence.

| ID | Code | HTTP | Retryable | Meaning and client action |
|---|---|---|---|---|
| ERR-001 | `AUTH_REQUIRED` | 401 | false | No credentials. Authenticate. |
| ERR-002 | `AUTH_INVALID` | 401 | false | Signature, issuer, audience or algorithm check failed. |
| ERR-003 | `AUTH_EXPIRED` | 401 | false | Token or session expired. Re-authenticate. |
| ERR-004 | `SESSION_REVOKED` | 401 | false | Session or membership revoked. Sign in again. |
| ERR-005 | `CSRF_FAILED` | 403 | false | CSRF check failed. |
| ERR-006 | `ORIGIN_NOT_ALLOWED` | 403 | false | Origin not in the configured list. |
| ERR-010 | `FORBIDDEN` | 403 | false | The caller lacks the permission or resource right. |
| ERR-011 | `NOT_FOUND` | 404 | false | Resource does not exist or is not visible to the caller's tenant. |
| ERR-012 | `SELF_APPROVAL_FORBIDDEN` | 403 | false | Maker and checker must differ (H§9). |
| ERR-013 | `WORKSPACE_NOT_PERMITTED` | 403 | false | The caller has no membership in the requested workspace. |
| ERR-014 | `SERVICE_AUTH_FAILED` | 401 | false | Internal service credential rejected (gateway API). |
| ERR-020 | `VALIDATION_FAILED` | 422 | false | Body or query failed schema validation. See `field_errors`. |
| ERR-021 | `BAD_REQUEST` | 400 | false | Malformed JSON, header or path. |
| ERR-022 | `UNSUPPORTED_MEDIA_TYPE` | 415 | false | Content type not accepted. |
| ERR-023 | `PAYLOAD_TOO_LARGE` | 413 | false | Body or artifact exceeds the limit. |
| ERR-024 | `IDEMPOTENCY_KEY_REQUIRED` | 400 | false | Mutation without `Idempotency-Key`. |
| ERR-025 | `CURSOR_INVALID` | 400 | false | Cursor malformed, tampered or from another filter set. |
| ERR-030 | `IDEMPOTENCY_KEY_REUSED` | 409 | false | Same key with a different request hash. |
| ERR-031 | `IDEMPOTENCY_IN_PROGRESS` | 409 | true | The first request with this key is still running. |
| ERR-032 | `REVISION_CONFLICT` | 409 | false | Explicit expected revision field is stale. Refetch. |
| ERR-033 | `PRECONDITION_FAILED` | 412 | false | `If-Match` is stale. Refetch. |
| ERR-034 | `PRECONDITION_REQUIRED` | 428 | false | `If-Match` is required. |
| ERR-035 | `STATE_CONFLICT` | 409 | false | The transition is not allowed in the current state (see LLD forbidden transitions). |
| ERR-036 | `RUN_TERMINAL` | 409 | false | The run is terminal. A late command is rejected, nothing is resurrected. |
| ERR-037 | `RESOURCE_CONFLICT` | 409 | Dynamic | Another run holds or has quarantined the resource key (LLD DSP-12). |
| ERR-038 | `DUPLICATE_NAME` | 409 | false | Unique name already used in the tenant. |
| ERR-040 | `BUDGET_EXHAUSTED` | 409 | false | A run budget cannot cover the request. |
| ERR-041 | `BUDGET_CEILING_EXCEEDED` | 422 | false | Requested limit above the authorized ceiling, or below reserved plus consumed. |
| ERR-042 | `QUOTA_EXCEEDED` | 429 | Dynamic | Tenant quota (concurrent runs, runs per period, storage) reached. |
| ERR-050 | `POLICY_DENIED` | 403 | false | Deterministic policy denied. Rule IDs in `details`. Hard deny wins. |
| ERR-051 | `PRIVACY_BLOCKED` | 403 | false | Privacy filter blocked the data or destination. Fails closed. |
| ERR-052 | `CAPABILITY_NOT_ALLOWED` | 403 | false | Capability is unknown, not enabled, not in the contract, or revoked. |
| ERR-053 | `MODE_FORBIDS_WRITE` | 403 | false | Shadow or dry-run mode has no write capability. |
| ERR-060 | `APPROVAL_STALE` | 409 | false | A bound field, resource version or dependency changed. The approval is invalid. Review the new request. |
| ERR-061 | `APPROVAL_EXPIRED` | 409 | false | Approval expired before the decision or dispatch. |
| ERR-062 | `APPROVAL_NOT_PENDING` | 409 | false | The approval is already decided, revoked or consumed. |
| ERR-063 | `APPROVAL_HASH_MISMATCH` | 409 | false | The hash sent by the reviewer differs from the bound action hash. |
| ERR-070 | `ACTIVATION_STALE` | 409 | false | The activation manifest no longer matches current dependencies. Revalidate. |
| ERR-071 | `ACTIVATION_REQUIRED` | 409 | false | The contract requires a current activation and none exists. |
| ERR-072 | `ACTIVATION_EXPIRED` | 409 | false | Activation passed its expiry. |
| ERR-073 | `EVIDENCE_INCOMPLETE` | 422 | false | Required evidence is missing, stale, or has critical failed or unknown checks. |
| ERR-080 | `MODEL_UNSUPPORTED` | 422 | false | The profile or provider cannot return acceptable structured output. No silent switch or looser parsing (H§5). |
| ERR-081 | `MODEL_UNAVAILABLE` | 503 | true | Model provider or gateway unavailable. |
| ERR-082 | `MODEL_OUTPUT_INVALID` | 502 | true | Output failed strict schema validation. Bounded repair may follow. |
| ERR-083 | `MODEL_TIMEOUT` | 504 | true | Model call exceeded its deadline. Usage is treated as unknown, not zero. |
| ERR-084 | `CONTEXT_BUDGET_EXCEEDED` | 422 | false | Mandatory context does not fit the token budget. Decompose or raise the profile. Mandatory facts are never truncated silently. |
| ERR-090 | `CONNECTOR_UNAVAILABLE` | 503 | true | Connector health or circuit state blocks the call. |
| ERR-091 | `CONNECTOR_NOT_VALIDATED` | 409 | false | Revision is not VALIDATED or later. |
| ERR-092 | `CAPABILITY_VERSION_MISMATCH` | 409 | false | The pinned capability version or adapter fingerprint differs from the deployed one. |
| ERR-100 | `OUTCOME_UNKNOWN` | 409 | false | The action outcome is unknown. No automatic retry. Use the reconcile endpoint. |
| ERR-101 | `RECONCILIATION_NOT_ALLOWED` | 409 | false | The action is not in a reconcilable state, or the evidence is insufficient. |
| ERR-110 | `RATE_LIMITED` | 429 | true | Rate limit. Wait for `Retry-After`. |
| ERR-111 | `OVERLOADED` | 503 | true | Bounded queue or admission limit reached. Wait for `Retry-After`. |
| ERR-112 | `SERVICE_UNAVAILABLE` | 503 | true | A required dependency is unavailable. |
| ERR-114 | `SELF_ATTESTATION_FORBIDDEN` | 403 | false | The attester is the run requester or the maker of the action. Another authorized principal must attest (A2-18). |
| ERR-113 | `AUDIT_UNAVAILABLE` | 503 | true | Audit could not be persisted, so the write was blocked (INV-19). |
| ERR-120 | `STREAM_CURSOR_EXPIRED` | 410 | false | Replay cursor is before the retention boundary. Take a new snapshot. |
| ERR-121 | `STREAM_CURSOR_AHEAD` | 409 | false | Replay cursor is beyond the last committed sequence. Take a new snapshot. |
| ERR-122 | `STREAM_LIMIT_EXCEEDED` | 429 | true | Too many open streams for the client or tenant. |
| ERR-130 | `INTERNAL_ERROR` | 500 | false | Unexpected server error. The request ID identifies it in logs. |
| ERR-131 | `NOT_IMPLEMENTED` | 501 | false | The endpoint is not part of this release. |

Mapping to run and action `reason_code` values: `APPROVAL_STALE`, `APPROVAL_EXPIRED`, `ACTIVATION_STALE`, `BUDGET_EXHAUSTED`, `POLICY_DENIED`, `PRIVACY_BLOCKED`, `MODEL_UNSUPPORTED`, `CONTEXT_BUDGET_EXCEEDED`, `CONNECTOR_UNAVAILABLE`, `OUTCOME_UNKNOWN`, `RUN_TERMINAL` and `RESOURCE_CONFLICT` appear in LLD.md as `reason_code` and use the same strings.

### 2.3 Reason code catalogue

`reason_code`, `status_reason`, `reject_reason_code` and `stale_reason` values come only from this list (A2-23). API_CONTRACTS owns the list. DATA_MODEL declares a CHECK on each column from it, and a test fails when a column accepts a value that is not listed. Values are uppercase.

| Group | Values |
|---|---|
| Command rejection | `RUN_TERMINAL`, `SEQUENCE_REGRESSION`, `SUPERSEDED_GOAL_REVISION`, `CLARIFICATION_CLOSED`, `BUDGET_CEILING_EXCEEDED`, `FORBIDDEN_TRANSITION`, `CANCEL_IN_PROGRESS` |
| Run outcome | `POLICY_DENIED`, `PRIVACY_BLOCKED`, `REPAIR_EXHAUSTED`, `BUDGET_EXHAUSTED`, `DEADLINE_ELAPSED`, `UNRECOVERABLE_ERROR`, `ATTESTED_UNVERIFIED`, `CLARIFICATION_REQUESTED`, `USER_PAUSE`, `USER_CANCEL` |
| Approval | `DEPENDENCY_CHANGED`, `APPROVAL_REJECTED`, `APPROVAL_REVOKED`, `APPROVAL_EXPIRED`, `HASH_VERSION_RETIRED` |
| Activation and connector | `ACTIVATION_STALE`, `ACTIVATION_EXPIRED`, `EVIDENCE_OUTDATED`, `CONNECTOR_REVOKED`, `CONNECTOR_DRIFT` |
| Action and reconciliation | `OUTCOME_UNKNOWN`, `RESOURCE_CONFLICT`, `ABORTED_PRE_SEND`, `MANUAL_ATTESTATION`, `SELF_ATTESTATION_FORBIDDEN` |

## 3. Permissions

Names used in the endpoint table. SECURITY.md maps roles to these names and defines resource scoping.

| Group | Permissions |
|---|---|
| Identity | `identity:read` (any authenticated principal) |
| Connectors | `connector:read`, `connector:write`, `connector:validate`, `connector:revoke`, `capability:read` |
| Contracts and profiles | `contract:read`, `contract:write`, `contract:publish`, `profile:read`, `profile:write` |
| Governance | `policy:read`, `policy:write`, `privacy:read`, `privacy:write` |
| Runs | `run:read`, `run:create`, `run:steer` (pause, resume, clarify, replan, revise_goal), `run:cancel`, `run:revoke_capability`, `run:adjust_budget` |
| Artifacts | `artifact:read`, `artifact:write` |
| Approvals and actions | `approval:read`, `approval:decide`, `approval:revoke`, `action:reconcile` |
| Evaluation and activation | `eval:read`, `eval:write`, `eval:run`, `activation:read`, `activation:publish`, `activation:revoke` |
| Feedback | `feedback:write`, `feedback:read`, `feedback:review` |
| Audit and operations | `audit:read`, `audit:export`, `ops:read`, `ops:health_detail` |
| Administration | `membership:read`, `membership:write`, `grant:read`, `grant:write`, `workspace:read`, `workspace:write` |

## 4. Shared schemas

Notation: `field: type` with `?` for optional and `|null` for nullable. All object schemas forbid extra fields. `Id` is a UUID string. `Ts` is an RFC 3339 UTC timestamp. `Dec` is a decimal string.

```text
Money        { amount: Dec, currency: string(3, A-Z) }
Usage        { input_tokens: Count, output_tokens: Count, cached_tokens: Count?, reasoning_tokens: Count?,
               cost: { amount: Dec|null, currency: string|null, state: "ESTIMATED"|"ACTUAL"|"UNKNOWN" }, latency_ms: int|null }
Count        { value: int|null, state: "ESTIMATED"|"ACTUAL"|"UNKNOWN" }       // value is null iff state is UNKNOWN
Page<T>      { items: T[], next_cursor: string|null }
Link         { href: string }

RunCreate    { contract_revision: Id, mode: "live"|"shadow"|"dry_run", goal: string(1..4000),
               inputs: object (bounded; artifact IDs, scalar parameters), budgets?: { <kind>: number } within ceilings }
Run          { id: Id, contract_revision_id: Id, mode, status: RunStatus, status_reason: string|null,
               pause_requested: bool, pause_reason: string|null, goal: string, goal_revision: int,
               current_plan_revision: int|null, active_step_id: Id|null,
               pending_command_count: int, unresolved_effect_count: int, applied_command_seq: int,
               last_event_sequence: int, revision: int, budgets: RunBudget[],
               created_at: Ts, updated_at: Ts, terminal_at: Ts|null, projected_at: Ts,
               links: { self, events, actions, context, artifacts, commands: Link } }
RunStatus    one of the 17 statuses in LLD section 2
RunBudget    { kind: "TOKENS"|"COST"|"WALL_TIME_MS"|"STEPS"|"MODEL_CALLS"|"TOOL_CALLS"|"RETRIES"|"OUTPUT_BYTES",
               limit: Dec, reserved: Dec, consumed: Dec, unknown_usage_charged: Dec, currency: string|null }

CommandCreate  { type: CommandType, expected_control_revision?: int (required except for PAUSE, CANCEL, REVOKE_CAPABILITY), payload: CommandPayload }
CommandType    "PAUSE"|"RESUME"|"CANCEL"|"CLARIFY"|"REVISE_GOAL"|"REPLAN"|"REVOKE_CAPABILITY"|"ADJUST_BUDGET"
CommandPayload by type:
  PAUSE { reason?: string(..500) }                 RESUME { }
  CANCEL { reason?: string(..500) }                REPLAN { reason?: string(..500) }
  CLARIFY { clarification_id: Id, answer: string(1..4000) | answer_artifact_id: Id }
  REVISE_GOAL { expected_goal_revision: int, goal: string(1..4000) }
  REVOKE_CAPABILITY { capability_id: Id, reason: string(1..500) }
  ADJUST_BUDGET { kind: RunBudget.kind, new_limit: Dec, currency?: string }
Command        { command_id: Id, command_seq: int, type: CommandType, state: "PERSISTED"|"DELIVERED"|"APPLIED"|"REJECTED",
                 reject_reason_code: string|null, created_at: Ts, delivered_at: Ts|null, resolved_at: Ts|null,
                 delivery: "PENDING"|"DELIVERED", links: { run: Link } }

ActionView   { id: Id, run_id: Id, step_id: Id, capability: { id: Id, key: string, version: int }, effect_class: "READ"|"WRITE",
               status: ActionStatus, status_reason: string|null, resolution_basis: "VERIFIED"|"MANUAL_ATTESTATION"|null,
               risk_class, desired_outcome: string, destination: string, canonical_hash: hex(64), resource_versions: ResourceVersion[],
               attempts: AttemptView[], receipt: ReceiptView|null, revision: int, created_at: Ts, updated_at: Ts }
ResourceVersion { entity_id: Id, revision_no: int }
AttemptView  { attempt_no: int, state: string, started_at: Ts, finished_at: Ts|null, error_code: string|null, retryable: bool|null }
ReceiptView  { external_reference: string|null, verification_state: "PENDING"|"VERIFIED_SUCCESS"|"VERIFIED_NO_EFFECT"|"DISCREPANCY"|"UNKNOWN",
               verified_at: Ts|null, attested: bool }       // an attested resolution is never shown as a verified receipt

ApprovalView { id: Id, action_id: Id, run_id: Id, status: ApprovalStatus, effective_status: ApprovalStatus, stale_reason: string|null,
               action_hash: hex(64), hash_version: int, review: ReviewPayload, bound_resources: ResourceVersion[],
               dependency_vector_hash: hex(64), maker: PrincipalRef, expires_at: Ts, revision: int, created_at: Ts,
               decisions: { decision, actor: PrincipalRef|"system", reason: string|null, at: Ts }[] }
ReviewPayload { operation: string, destination: string, risk_class, material_arguments: object (redacted but reviewable, no concealed material field),
                desired_outcome: string, justification: string, evidence: EvidenceRef[] }
ApprovalDecisionRequest { decision: "APPROVE"|"REJECT", action_hash: hex(64), reason: string(1..2000) }     // plus If-Match
ApprovalRevokeRequest   { reason: string(1..2000) }                                                          // plus If-Match

ReconcileRequest { resolution: "VERIFY_NOW"|"CONFIRM_SUCCESS"|"CONFIRM_NO_EFFECT"|"MARK_FAILED",
                   reason: string(1..2000), evidence_refs: EvidenceRef[] (required for CONFIRM_*) }          // plus If-Match on the action
Reconciliation   { id: Id, action_id: Id, resolution, resolution_basis, state: "PERSISTED"|"DELIVERED"|"APPLIED"|"REJECTED", created_at: Ts }
EvidenceRef      { artifact_id: Id, locator: string(..200)|null, revision: int|null }
PrincipalRef     { id: Id, display_name: string|null, kind: "HUMAN"|"SERVICE" }
```

Further resource schemas (`Connector`, `ConnectorRevision`, `Capability`, `Contract`, `ContractRevision`, `ModelProfile`, `PromptVersion`, `Policy`, `PrivacyPolicy`, `EvalDataset`, `EvalRun`, `Activation`, `Feedback`, `AuditEvent`, `AuditExport`, `Artifact`, `Membership`, `Grant`, `WorkspaceSettings`, `Operations`, `Me`, `Workspace`) follow the columns of the matching tables in DATA_MODEL.md, minus tenant ID, secret material and internal lease fields. Secret references are shown as `{provider, ref, version}`. Pydantic models are the source of truth and the generated OpenAPI is the published form.

## 5. Endpoints

Legend. IK: `Idempotency-Key` required (API-C-08). IM: `If-Match` required, 428 if missing, 412 if stale (API-C-09). Reads return `ETag` for revisioned resources. Every endpoint resolves the tenant from identity only (API-C-03) and may also return the generic codes ERR-001 to ERR-006, ERR-010, ERR-011, ERR-110, ERR-111, ERR-112 and ERR-130. The status column lists the specific codes beyond those. Tests: T06 (tenant isolation) applies to every row, T22 (audit, scoped errors) applies to every mutation. Rows marked (A) are routes added to H§10 to make a stated behavior possible (see Open issues).

### 5.1 Health and identity

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-001 | `GET /health/live` | none | none | `{ status: "ok" }` | 200 | none | none | L1 |
| API-002 | `GET /health/ready` | none | none | `{ status: "ready"|"not_ready" }`, no dependency detail, no secrets | 200, 503 | none | none | L1 |
| API-003 | `GET /health/detail` | `ops:health_detail` | none | `{ components: [{ name, state: healthy|degraded|unavailable|unknown, checked_at }] }`, no host or credential data | 200 | none | `ops.health_detail_read` | L1 |
| API-004 | `GET /v1/me` | `identity:read` | none | `Me { principal: PrincipalRef, workspace_id, roles: string[], permissions: string[] }` | 200 | none | none | L1 |
| API-005 | `GET /v1/workspaces` | `identity:read` | none | `Page<Workspace { id, slug, display_name }>` limited to caller memberships | 200, 403 `WORKSPACE_NOT_PERMITTED` | none | none | L1 |

### 5.2 Connectors and capabilities

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-010 | `GET /v1/connectors` | `connector:read` | `limit`, `cursor`, `protocol?`, `lifecycle_state?` | `Page<Connector>` with latest revision summary and health | 200 | none | none | L1 |
| API-011 | `POST /v1/connectors` | `connector:write` | `{ name, protocol, config: object (safe config), read_secret_ref: {provider, ref, version}, write_secret_ref?: {provider, ref, version}, network_scopes }` | `201 Connector`, first `ConnectorRevision` in REGISTERED. Not enabled automatically. | 201, 409 `DUPLICATE_NAME`, 422 | IK | `connector.registered` | L1 |
| API-012 | `GET /v1/connectors/{id}` | `connector:read` | none | `Connector` with revisions list, capabilities, health, validation summary, safe config, secret reference names only (never values) | 200, 404 | ETag | none | L1 |
| API-013 | `POST /v1/connectors/{id}/revisions` | `connector:write` | `{ config, read_secret_ref, write_secret_ref?, network_scopes, base_revision_no }` | `201 ConnectorRevision` (new immutable revision in REGISTERED). An active revision is never mutated. | 201, 409 `STATE_CONFLICT`, 422 | IK, IM on connector | `connector.revision_created` | L1 |
| API-014 | `POST /v1/connectors/{id}/validate` | `connector:validate` | `{ revision_id }` | `202 { validation_id, status_link }`, runs LLD STM-C-02 | 202, 409 `STATE_CONFLICT`, 429 `QUOTA_EXCEEDED` (validation admission limit) | IK | `connector.validation_requested` | L1 |
| API-016 | `POST /v1/connectors/{id}/revisions/{revision_id}/revoke` | `connector:revoke` | `{ reason }` | `200 ConnectorRevision` in REVOKED (LLD STM-C-09). Activations that reference the revision are revoked (STM-V-03). REVOKED is terminal for the revision. | 200, 404, 409 `STATE_CONFLICT` (already REVOKED), 422 | IK, IM on the revision | `connector.revoked` | L1 |
| API-015 | `GET /v1/capabilities` | `capability:read` | `limit`, `cursor`, `connector_id?`, `effect_class?` | `Page<Capability>` limited to allowed scoped descriptors with current validation state and health. Unconfigured or unknown capabilities do not appear. | 200 | none | none | L1 |

### 5.3 Contracts, profiles, policies

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-020 | `GET /v1/contracts` | `contract:read` | `limit`, `cursor`, `q?` | `Page<Contract>` | 200 | none | none | L1 |
| API-021 | `POST /v1/contracts` | `contract:write` | `{ name, draft: ContractDraft }` | `201 Contract` with a DRAFT revision | 201, 409 `DUPLICATE_NAME`, 422 | IK | `contract.created` | L1 |
| API-022 (A) | `PUT /v1/contracts/{id}/draft` | `contract:write` | `ContractDraft` | `200 ContractRevision` (DRAFT) | 200, 409 `STATE_CONFLICT` (published), 412, 422 | IK, IM on draft | `contract.draft_updated` |
| API-023 | `GET /v1/contracts/{id}/revisions` | `contract:read` | `limit`, `cursor` | `Page<ContractRevisionSummary>` | 200, 404 | none | none | L1 |
| API-024 (A) | `GET /v1/contracts/{id}/revisions/{revision_id}` | `contract:read` | none | `ContractRevision` (inspect) | 200, 404 | ETag | none |
| API-025 (A) | `GET /v1/contracts/{id}/diff?from={rev}&to={rev}` | `contract:read` | query | `{ changes: [{ path, before, after }] }` (compare) | 200, 404, 422 | none | none |
| API-026 | `POST /v1/contracts/{id}/publish` | `contract:publish` | `{ draft_revision_id, expected_content_hash }` | `201 ContractRevision` PUBLISHED and immutable. Validates schema, references, DAG, budgets, capability set. Unsafe changes revoke or stale dependent activations. | 201, 409 `REVISION_CONFLICT`, 422 | IK, IM on draft | `contract.published` | L1 |
| API-030 | `GET /v1/model-profiles` | `profile:read` | `limit`, `cursor` | `Page<ModelProfile>` safe metadata only | 200 | none | none | L1 |
| API-031 | `POST /v1/model-profiles` | `profile:write` | `ModelProfileCreate` (provider, model ID, capabilities, region, context limit, temperature, output cap, tokenizer strategy, cost metadata, destination class, fallback profile, secret ref) | `201 ModelProfile` immutable version | 201, 409 `DUPLICATE_NAME`, 422 `MODEL_UNSUPPORTED` when structured output is not supported | IK | `model_profile.created` | L1 |
| API-032 | `GET /v1/prompt-versions` | `profile:read` | `limit`, `cursor` | `Page<PromptVersion>` safe metadata | 200 | none | none | L1 |
| API-033 | `POST /v1/prompt-versions` | `profile:write` | `PromptVersionCreate` | `201 PromptVersion` immutable | 201, 422 | IK | `prompt_version.created` | L1 |
| API-034 | `GET /v1/policies` | `policy:read` | `limit`, `cursor`, `diff_from?` | `Page<Policy>` with revision diffs | 200 | none | none | L1 |
| API-035 | `POST /v1/policies` | `policy:write` | `PolicyCreate { name, rules, base_version_no }` | `201 Policy` immutable version, bumps the revocation epoch (DATA-CAS-03) | 201, 409 `REVISION_CONFLICT`, 422 | IK, base version as explicit field | `policy.created` with diff summary | L1 |
| API-036 | `GET /v1/privacy-policies` | `privacy:read` | `limit`, `cursor` | `Page<PrivacyPolicy>` | 200 | none | none | L1 |
| API-037 | `POST /v1/privacy-policies` | `privacy:write` | `PrivacyPolicyCreate` | `201 PrivacyPolicy` immutable version, bumps the revocation epoch | 201, 409, 422 | IK, base version as explicit field | `privacy_policy.created` | L1 |

### 5.4 Runs and steering

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-040 | `POST /v1/runs` | `run:create` | `RunCreate` | `202 { run_id, status: "QUEUED", status_link, events_link, revision }` after the durable commit (LLD 14.1). Checks tenant, permission, quotas, mode, activation, schema, idempotency. | 202, 403 `MODE_FORBIDS_WRITE`, 409 `ACTIVATION_REQUIRED`/`ACTIVATION_STALE`/`IDEMPOTENCY_KEY_REUSED`, 422, 429 `QUOTA_EXCEEDED`, 503 `OVERLOADED` | IK (stored as run submission key, DATA-T24) | `run.admitted` | L1 |
| API-041 | `GET /v1/runs` | `run:read` | `limit`, `cursor`, `status?`, `contract_id?`, `created_from?`, `created_to?`, `q?` | `Page<Run>` with freshness timestamp | 200 | none | none | L1 |
| API-042 | `GET /v1/runs/{id}` | `run:read` | none | `Run` authoritative projection with `revision` and `last_event_sequence` from one consistent view (DATA-CAS-04) | 200, 404 | ETag = run revision | none | L1 |
| API-043 | `POST /v1/runs/{id}/commands` | per type: `run:steer`, `run:cancel`, `run:revoke_capability`, `run:adjust_budget` | `CommandCreate` | `202 Command` in state PERSISTED with `command_id`, `command_seq`. Durable acknowledgement after commit. Application is asynchronous and reported by state `APPLIED` or `REJECTED`. | 202, 409 `REVISION_CONFLICT`/`RUN_TERMINAL`/`STATE_CONFLICT`, 422, 422 `BUDGET_CEILING_EXCEEDED` | IK, explicit `expected_control_revision` (409), optional for PAUSE, CANCEL, REVOKE_CAPABILITY | `command.accepted` | L1 |
| API-044 | `POST /v1/runs/{id}/cancel` | `run:cancel` | `{ expected_control_revision?, reason? }` | Same handler and same semantics as API-043 with `type = CANCEL`. Returns `202 Command`. Not a separate code path. | same as API-043 | IK, optional `expected_control_revision` | `command.accepted` | L1 |
| API-045 | `GET /v1/runs/{id}/events` | `run:read` | `after?` (sequence), header `Last-Event-ID` | `text/event-stream` (section 6) | 200, 404, 410 `STREAM_CURSOR_EXPIRED`, 409 `STREAM_CURSOR_AHEAD`, 429 `STREAM_LIMIT_EXCEEDED` | none | none | L1 |
| API-046 | `GET /v1/runs/{id}/actions` | `run:read` | `limit`, `cursor`, `status?` | `Page<ActionView>` execution evidence, attempts, receipts, reconciliation status. No raw sensitive arguments. | 200, 404 | none | none | L1 |
| API-047 | `GET /v1/runs/{id}/context` | `run:read` | `step_id?` | Sanitized context metadata only: composition, token estimates versus actual (`Count` objects), budget, selected capabilities, fact revisions and provenance, compaction and invalidation notes. No raw prompt by default. | 200, 404 | none | none | L1 |
| API-048 | `GET /v1/runs/{id}/artifacts` | `artifact:read` | `limit`, `cursor` | `Page<Artifact>` (metadata) the caller may access | 200, 404 | none | none | L1 |
| API-049 (A) | `GET /v1/runs/{id}/commands` | `run:read` | `limit`, `cursor`, `state?` | `Page<Command>` exposing delivery and application state separately (LLD OBX-I-08) | 200, 404 | none | none |

### 5.5 Approvals and reconciliation

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-050 | `GET /v1/approvals` | `approval:read` | `limit`, `cursor`, `status?`, `run_id?`, `from?`, `to?` | `Page<ApprovalView>` (inbox). `effective_status` is computed from expiry and current dependency versions. | 200 | none | none | L2 |
| API-051 | `GET /v1/approvals/{id}` | `approval:read` | none | `ApprovalView` with exact reviewable payload through an authorized view. If a material field cannot be shown safely, the approval is rejected at request time, not shown redacted. | 200, 404 | ETag = approval revision | `approval.review_viewed` | L2 |
| API-052 | `POST /v1/approvals/{id}/decision` | `approval:decide` | `ApprovalDecisionRequest` | `200 ApprovalView` after the decision is committed. The action is not dispatched by this response. Run progress is asynchronous. | 200, 403 `SELF_APPROVAL_FORBIDDEN`, 409 `APPROVAL_STALE`/`APPROVAL_EXPIRED`/`APPROVAL_NOT_PENDING`/`APPROVAL_HASH_MISMATCH`, 412, 422 | IK, IM on approval revision. Concurrent decisions yield one valid transition (LLD STM-P-02). | `approval.approved` or `approval.rejected` | L2 |
| API-053 | `POST /v1/approvals/{id}/revoke` | `approval:revoke` | `ApprovalRevokeRequest` | `200 ApprovalView` (status REVOKED). Does not stop an attempt already in flight (LLD DSP-14). | 200, 409 `APPROVAL_NOT_PENDING`, 412 | IK, IM | `approval.revoked` | L2 |
| API-055 | `POST /v1/actions/{id}/reconcile` | `action:reconcile` | `ReconcileRequest` | `202 Reconciliation`. Authorized verification or resolution. Cannot force success without evidence. A manual attestation is stored with `resolution_basis = MANUAL_ATTESTATION` (LLD REC-03). | 202, 409 `RECONCILIATION_NOT_ALLOWED`/`STATE_CONFLICT`, 412, 422 | IK, IM on action revision | `reconciliation.requested` | L2 |

### 5.6 Evaluation, activation, feedback

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-060 | `GET /v1/eval-datasets` | `eval:read` | `limit`, `cursor` | `Page<EvalDataset>`. Holdout cases are not listed (DATA-RLS-07). | 200 | none | none | L1 |
| API-061 | `POST /v1/eval-datasets` | `eval:write` | `{ name, designation, cases: [...] | artifact_id, provenance, data_handling }` | `201 EvalDataset` immutable version | 201, 422 | IK | `eval_dataset.created` | L1 |
| API-062 | `POST /v1/eval-runs` | `eval:run` | `{ dataset_id, contract_revision_id, kind: OFFLINE|SHADOW|REGRESSION|ADVERSARIAL|REPLAY, baseline_run_id?, snapshot_ref? }` | `202 { eval_run_id, status_link }`. Shadow and replay runs use read-only credentials and cannot call historical write routes (INV-14). | 202, 409 `CONNECTOR_NOT_VALIDATED`, 422, 429 `QUOTA_EXCEEDED` | IK | `eval_run.requested` | L1 |
| API-063 (A) | `GET /v1/eval-runs` | `eval:read` | `limit`, `cursor`, `dataset_id?`, `state?` | `Page<EvalRunSummary>` | 200 | none | none |
| API-064 | `GET /v1/eval-runs/{id}` | `eval:read` | none | `EvalRun` measured report: denominator, pass, fail, inconclusive counts, case failures, baseline comparison, provenance hashes, environment, known limitations, `Usage` values with unknown states | 200, 404 | ETag | none | L1 |
| API-070 | `GET /v1/activations` | `activation:read` | `limit`, `cursor`, `status?`, `contract_id?` | `Page<Activation>` with `effective_status` and stale reason | 200 | none | none | L1 |
| API-071 | `POST /v1/activations` | `activation:publish` | `{ contract_revision_id, eval_run_id, capability_ids, expires_at, scope }` | `201 Activation` ACTIVE with manifest hash. Requires complete current evidence and no critical failed or unknown checks. The activator is not the evaluation author. | 201, 422 `EVIDENCE_INCOMPLETE`, 409 `ACTIVATION_STALE`, 403 | IK | `activation.published` | L2 |
| API-072 | `POST /v1/activations/{id}/revoke` | `activation:revoke` | `{ reason: string(1..2000) }` | `200 Activation` REVOKED, revocation epoch bumped | 200, 409 `STATE_CONFLICT`, 412 | IK, IM | `activation.revoked` | L2 |
| API-080 | `POST /v1/feedback` | `feedback:write` | `{ run_id?, action_id?, kind, annotation: string(1..4000) }` | `201 Feedback` in review state PENDING (sanitized before storage) | 201, 422 `PRIVACY_BLOCKED` | IK | `feedback.submitted` | L3 |
| API-081 | `GET /v1/feedback` | `feedback:read` | `limit`, `cursor`, `review_state?` | `Page<Feedback>` | 200 | none | none | L3 |
| API-082 | `POST /v1/feedback/{id}/review` | `feedback:review` | `{ decision: "ACCEPT"|"REJECT", sanitized_annotation?, reason }` | `200 Feedback` | 200, 409 `STATE_CONFLICT`, 412 | IK, IM | `feedback.reviewed` | L3 |

### 5.7 Audit, operations, artifacts

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-090 | `GET /v1/audit` | `audit:read` | `limit`, `cursor`, `run_id?`, `action_id?`, `event_type?`, `from?`, `to?` | `Page<AuditEvent>` (sanitized fields only) | 200 | none | `audit.queried` | L1 |
| API-091 | `POST /v1/audit/exports` | `audit:export` | `{ filter, format: "ndjson"|"csv" }` | `202 AuditExport { id, state: REQUESTED, status_link }`. CSV applies formula-injection protection. | 202, 422 | IK | `audit.export_requested` | L3 |
| API-092 (A) | `GET /v1/audit/exports/{id}` | `audit:export` | none | `AuditExport` with a link to the artifact when READY | 200, 404 | none | none |
| API-093 | `GET /v1/operations` | `ops:read` | `window?` | `Operations { window, sample_count, metrics: { name, value|null, state: "MEASURED"|"UNKNOWN"|"UNAVAILABLE", unit }[], queues, circuit_states, connector_health, recovery_status, freshness }`. Only sanitized projected metadata. Unknown is not zero. | 200 | none | none | L3 |
| API-100 | `GET /v1/artifacts/{id}` | `artifact:read` | `download?` | Metadata, or bytes with `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, checksum, size limit. No storage URL. | 200, 404, 413 | none | `artifact.downloaded` | L1 |
| API-101 (A) | `POST /v1/artifacts` | `artifact:write` | multipart or raw body with `Content-Type`, optional `X-Checksum-SHA256` | `201 Artifact` metadata. Allowlisted content types only. | 201, 413, 415, 422, 429 `QUOTA_EXCEEDED` | IK | `artifact.uploaded` |

### 5.8 Administration

| ID | Method and path | Permission | Request | Response | Status codes | Idempotency and CAS | Audit event | Tier |
|---|---|---|---|---|---|---|---|---|
| API-110 | `GET /v1/memberships` | `membership:read` | `limit`, `cursor`, `status?` | `Page<Membership>` | 200 | none | none | L1 |
| API-111 | `POST /v1/memberships` | `membership:write` | `{ principal_ref: { issuer, subject }, role_key }` | `201 Membership`. Bumps the revocation epoch. | 201, 409 `DUPLICATE_NAME`, 422 | IK | `membership.created` | L1 |
| API-112 | `PATCH /v1/memberships/{id}` | `membership:write` | `{ status?: "REVOKED", role_key?, reason }` | `200 Membership`. Revoke or role revision. Sessions and grants are enforced before each sensitive read or dispatch. | 200, 412, 422 | IK, IM | `membership.updated` | L1 |
| API-113 | `GET /v1/grants` | `grant:read` | `limit`, `cursor`, `principal_id?` | `Page<Grant>` | 200 | none | none | L1 |
| API-114 | `POST /v1/grants` | `grant:write` | `{ principal_id, permission, resource_type, resource_id?, expires_at? }` | `201 Grant`. Bumps the revocation epoch. | 201, 422 | IK | `grant.created` | L1 |
| API-115 | `GET /v1/workspace-settings` | `workspace:read` | none | `WorkspaceSettings` with `revision` | 200 | ETag | none | L3 |
| API-116 | `PATCH /v1/workspace-settings` | `workspace:write` | `{ quotas?, retention_days?, run_budget_ceilings? }` | `200 WorkspaceSettings` | 200, 412, 422 | IK, IM | `workspace_settings.updated` | L3 |

A denied attempt at any privileged mutation writes `<audit event>.denied` with actor, rule or permission and request ID, and no payload content (H§9).

## 6. Event stream (SSE)

The stream is a projection of `run_events` (DATA-T49). The UI and SDKs treat it as a cache, never as authority (H§10).

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| API-S-01 | Envelope. Each SSE message has `id: <sequence>`, `event: <type>` and `data: <JSON>`. The JSON fields are: `event_id`, `run_id`, `sequence`, `type`, `occurred_at`, `control_revision`, `step_id?`, `action_id?`, `attempt_id?`, `trace_id?`, and either sanitized `data` (bounded) or `data_ref` (a scoped artifact reference). No raw prompt, secret, hidden reasoning or unsanitized result appears in an event. | H§10 | T20, T22 | Backend |
| API-S-02 | Event type catalogue. `run.created`, `run.status_changed`, `plan.revised`, `proposal.received`, `proposal.rejected`, `clarification.requested`, `action.status_changed`, `approval.requested`, `approval.decided`, `approval.invalidated`, `attempt.started`, `attempt.finished`, `receipt.recorded`, `command.accepted`, `command.delivered`, `command.applied`, `command.rejected`, `reconciliation.required`, `reconciliation.resolved`, `budget.updated`, `context.built`, `connector.health_changed`, `activation.changed`, `activation.invalidated`. Control messages (not stored): `stream.snapshot_required`, `stream.closing`. The `data` shape of each type is part of the OpenAPI schema. Adding a type is additive. | H§10, LLD | T20 | Backend |
| API-S-03 | Snapshot plus cursor. A client reads `GET /v1/runs/{id}` and gets `last_event_sequence`. It then opens the stream with `Last-Event-ID: <that value>` (or `after`). The snapshot and its sequence come from one `REPEATABLE READ` view, so every event with a sequence up to the cursor is already in the snapshot and every later committed event is replayed (DATA-CAS-04). | H§7, H§10 | T20 | Backend |
| API-S-04 | Replay. The server replays committed events with `sequence > cursor` in order from `run_events`, then follows new commits. New commits are detected by polling the table at a configured interval. A PostgreSQL `LISTEN/NOTIFY` wake-up may shorten the delay, but it is only a hint and correctness never depends on it (SPK-06 confirms behavior). There is no Redis or broker (ADR-04). | H§10, H§2 | T20 | Backend |
| API-S-05 | Ordering and duplicates. Sequences per run are contiguous with no gaps (DATA-CAS-04). The client reducer applies only events for the current tenant and run with a sequence greater than the last applied one, ignores duplicates and out-of-order older events, and on a skipped sequence buffers within a bound or requests a new snapshot and resumes at its watermark. | H§10, H§11 | T20, T27 | Frontend |
| API-S-06 | Retention boundary. If the requested cursor is older than the earliest retained sequence for the run, the server returns `410 STREAM_CURSOR_EXPIRED` before streaming. If a cursor is greater than the last committed sequence, it returns `409 STREAM_CURSOR_AHEAD`. If retention advances during an open stream and the client falls behind it, the server sends `stream.snapshot_required` and closes. In all three cases the client takes a new snapshot. | H§10 | T20 | Backend |
| API-S-07 | Heartbeat and keepalive. The server sends an SSE comment line (`: keepalive`) at a configured interval and sets the `retry:` reconnect hint. The interval is shorter than the proxy idle timeout. Response headers: `Content-Type: text/event-stream`, `Cache-Control: no-store`, `X-Accel-Buffering: no`. Proxy buffering is disabled in the deployment profile. | H§10 | T20, T26 | Backend, DevOps |
| API-S-08 | Authentication and recheck. Each stream is authenticated at connect. The server re-checks session validity, membership, the `run:read` permission and revocation at a configured interval and on a revocation epoch change. On failure it sends `stream.closing` with `reason` (`AUTH_EXPIRED`, `PERMISSION_REVOKED`, `SESSION_REVOKED`) and closes. It also closes at token or session expiry. Browser clients use the same-origin session cookie, so no bearer value is in a URL. SDK clients use a fetch-based stream with an `Authorization` header. | H§10, H§9 | T20, T22 | Backend |
| API-S-09 | Bounds. The server limits open streams per principal and per tenant (429 `STREAM_LIMIT_EXCEEDED` at connect) and bounds the per-client send buffer. A client that cannot keep up gets `stream.closing` with `reason = SLOW_CLIENT` and reconnects with `Last-Event-ID`. A closing stream releases its database resources. | H§10 | T19, T20 | Backend |
| API-S-10 | Tenant isolation. A stream carries only the events of one run in the caller's tenant. The run is loaded under RLS before any event is sent. A guessed run ID returns 404. | H§9, INV-18 | T06, T20 | Backend |
| API-S-11 | Freshness. The snapshot response carries `projected_at`. When the stream is disconnected the UI shows the last event time and a stale warning. Pending commands appear as PERSISTED or DELIVERED until APPLIED. | H§7, H§11 | T20, T27 | Frontend |
| API-S-12 | No WebSocket. The stream is server-to-client SSE. Commands go through REST. | H§2 ADR-01, H§10 | T20 | Backend |

## 7. Internal reasoning gateway API

Direction: trusted Python worker to the isolated Node and TypeScript gateway. Not routable from browsers or public networks. The gateway has no database, Temporal, connector or arbitrary URL access (H§9). It holds only the model provider credential through deployment-supplied secret configuration. This credential is not a connector credential.

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| API-G-01 | Service authentication. Every request is authenticated with mutually authenticated TLS or a scoped, short-lived signed service token (audience = gateway, subject = worker service identity, expiry, unique ID, rotation). A private network is not authentication. Authorization is per operation: the worker identity may call `proposals:generate` only. Failure returns 401 `SERVICE_AUTH_FAILED` or 403 `FORBIDDEN`. The choice between the two mechanisms is a deployment decision (SECURITY.md). | H§9 | T04, T06, T28 | Security, Backend |
| API-G-02 | Operation. `POST /internal/v1/proposals`. One call produces one proposal or one typed failure. The gateway runs no tool loop, no adapter and no persistent state. | H§5, INV-01 | T04 | Backend |
| API-G-03 | Request schema (all objects forbid extra fields): see below. The gateway accepts only a sanitized context envelope (bounded payload, not a reference, because the gateway cannot reach any store to dereference one) and a permitted model profile. It validates size and schema and rejects anything else with 422. | H§9 | T04, T08, T21 | Backend |
| API-G-04 | Response schema: see below. Model-level outcomes (proposal, typed failure) return 200 with a status field, so usage is always reported. Transport and validation problems use HTTP errors (401, 403, 413, 422, 429, 503). | H§5, H§6 | T04, T19 | Backend |
| API-G-05 | Usage accounting. `usage` reports estimated, actual or unknown for each count. Unknown is never reported as zero. The worker settles the reserved budget conservatively when a value is unknown (LLD DSP-13). | H§6 | T19, T24 | Backend |
| API-G-06 | The worker trusts nothing from the gateway. The proposal is re-validated with the strict Pydantic schema, step eligibility, capability schema and policy before any use (INV-01, H§5). The gateway never receives or returns tenant IDs as authority, actor, scope, risk, authority, action ID or budget values. | H§5 | T04, T07 | Backend |
| API-G-07 | No silent model switch. The request names one model profile ID and its fingerprint. If the profile or provider cannot return acceptable structured output, the gateway returns `MODEL_UNSUPPORTED`. It does not change model or loosen parsing. A fallback is a separate request with another approved profile. | H§5, H§6 | T04, T19 | Backend |
| API-G-08 | Logging. The gateway logs request ID, profile ID, sizes, timings, status and usage. It never logs context content, proposals, provider payloads or keys. | H§9, H§13 | T08, T22 | Backend |
| API-G-09 | Limits. Maximum request size, maximum output tokens and deadline come from the request budget and are clamped by gateway configuration. Concurrency is bounded and over-limit calls return 429 or 503 with `Retry-After`. | H§7 | T19, T24 | Backend |

Request (`POST /internal/v1/proposals`):

```text
ProposalRequest {
  request_id:   Id,                                     // echoed in the response, used for correlation only
  correlation:  { run_id: Id, step_id: Id, plan_revision: int, trace_id: string(32 hex)|null },
  schema_id:    "relayforge.proposal", schema_version: 1,
  model_profile:{ profile_id: Id, fingerprint: hex(64) },
  context: {
    envelope_id: Id, envelope_hash: hex(64), dependency_vector_hash: hex(64),
    destination_class: "PUBLIC"|"INTERNAL"|"CONFIDENTIAL"|"RESTRICTED",
    allowed_capabilities: [ { capability_id: Id, capability_version: int, name: string, input_schema: JsonSchema } ]  (bounded count),
    sections: [ { kind: "TRUSTED_INSTRUCTIONS"|"TASK_STATE"|"TOOL_SCHEMAS"|"EVIDENCE"|"HISTORY", untrusted: bool, text: string } ]   // content layout is defined in CONTEXT_ENGINE.md
  },
  budget: { max_input_tokens: int, max_output_tokens: int, deadline_ms: int }
}
```

Response, success or typed failure:

```text
ProposalResponse {
  request_id: Id,
  status: "OK" | "FAILED",
  proposal: Proposal | null,                            // present iff status is OK, validated against the schema in section 8
  failure: { code: "MODEL_UNSUPPORTED"|"MODEL_OUTPUT_INVALID"|"CONTEXT_BUDGET_EXCEEDED"|"MODEL_TIMEOUT"|"MODEL_UNAVAILABLE"|"MODEL_RATE_LIMITED"|"PROVIDER_ERROR",
             retryable: bool, safe_message: string(..300) } | null,       // present iff status is FAILED, no provider payload
  usage: Usage,                                         // present in both cases; unknown values use state UNKNOWN
  provider: { model_id_reported: string|null }
}
```

## 8. Proposal schema

The proposal is the only model output that crosses the gateway boundary (H§5, INV-01). It is data. It causes no transition by itself (LLD STM-G-07).

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| API-P-01 | Four response kinds: `propose_action`, `clarify`, `finish`, `replan`. Any other value is invalid. `finish` triggers verifier checks and is not a completion claim. | H§5 | T04, T07 | Backend |
| API-P-02 | Strict validation. `additionalProperties: false` at every object level. Bounded strings, arrays and numbers. Identifiers are strings in UUID format and are not coerced from numbers or free text. Nothing is parsed leniently, repaired by guessing, or executed as free-form text. The schema is validated twice: by the gateway (structured output where the provider supports it) and independently by the Python worker with a strict Pydantic model. | H§5, INV-01 | T04 | Backend |
| API-P-03 | Server-supplied fields are excluded from the schema and rejected if present: `tenant_id`, actor, scope, `risk`, authority, `action_id`, budgets, policy decisions, approval data, idempotency key and canonical hash. The server supplies and validates them. `run_id`, `plan_revision` and `step_id` are echoes and must equal the values of the request. | H§5 | T04, T07 | Backend |
| API-P-04 | `arguments` is validated twice more by the server: against the capability's input JSON Schema (extra fields forbidden, decimals as strings, no coercion of sensitive identifiers) and against the resource resolver. Arbitrary URLs, hosts, ports, SQL strings, shell commands and file paths are not accepted as arguments (H§8). | H§5, H§8 | T04, T07, T21 | Backend |
| API-P-05 | Bounds in this schema are proposed defaults, owned by AGENT_HARNESS.md. Object depth and total serialized size of `arguments` are enforced by the validator, because JSON Schema cannot bound depth. | H§5 | T04 | Backend |

JSON Schema (draft 2020-12):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "relayforge.proposal.v1",
  "$defs": {
    "uuid": { "type": "string", "format": "uuid", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$" },
    "short_text": { "type": "string", "minLength": 1, "maxLength": 1000 },
    "evidence_ref": {
      "type": "object", "additionalProperties": false, "required": ["artifact_id"],
      "properties": {
        "artifact_id": { "$ref": "#/$defs/uuid" },
        "locator": { "type": ["string", "null"], "maxLength": 200 },
        "revision": { "type": ["integer", "null"], "minimum": 1 }
      }
    },
    "evidence_refs": { "type": "array", "maxItems": 20, "items": { "$ref": "#/$defs/evidence_ref" } },
    "common": {
      "type": "object",
      "required": ["schema_version", "kind", "proposal_id", "run_id", "plan_revision", "step_id"],
      "properties": {
        "schema_version": { "const": 1 },
        "proposal_id": { "$ref": "#/$defs/uuid" },
        "run_id": { "$ref": "#/$defs/uuid" },
        "plan_revision": { "type": "integer", "minimum": 1 },
        "step_id": { "$ref": "#/$defs/uuid" }
      }
    }
  },
  "oneOf": [
    {
      "type": "object", "additionalProperties": false,
      "required": ["schema_version", "kind", "proposal_id", "run_id", "plan_revision", "step_id",
                   "capability_id", "capability_version", "arguments", "expected_resource_revision",
                   "desired_outcome", "justification", "evidence_refs"],
      "properties": {
        "schema_version": { "const": 1 }, "kind": { "const": "propose_action" },
        "proposal_id": { "$ref": "#/$defs/uuid" }, "run_id": { "$ref": "#/$defs/uuid" },
        "plan_revision": { "type": "integer", "minimum": 1 }, "step_id": { "$ref": "#/$defs/uuid" },
        "capability_id": { "$ref": "#/$defs/uuid" }, "capability_version": { "type": "integer", "minimum": 1 },
        "arguments": { "type": "object", "maxProperties": 50 },
        "expected_resource_revision": { "type": ["string", "null"], "maxLength": 200 },
        "desired_outcome": { "$ref": "#/$defs/short_text" },
        "justification": { "$ref": "#/$defs/short_text" },
        "evidence_refs": { "$ref": "#/$defs/evidence_refs" }
      }
    },
    {
      "type": "object", "additionalProperties": false,
      "required": ["schema_version", "kind", "proposal_id", "run_id", "plan_revision", "step_id", "question", "options", "justification"],
      "properties": {
        "schema_version": { "const": 1 }, "kind": { "const": "clarify" },
        "proposal_id": { "$ref": "#/$defs/uuid" }, "run_id": { "$ref": "#/$defs/uuid" },
        "plan_revision": { "type": "integer", "minimum": 1 }, "step_id": { "$ref": "#/$defs/uuid" },
        "question": { "$ref": "#/$defs/short_text" },
        "options": { "type": "array", "maxItems": 10, "items": { "type": "string", "minLength": 1, "maxLength": 200 } },
        "justification": { "$ref": "#/$defs/short_text" }
      }
    },
    {
      "type": "object", "additionalProperties": false,
      "required": ["schema_version", "kind", "proposal_id", "run_id", "plan_revision", "step_id", "summary", "claimed_outcomes", "evidence_refs"],
      "properties": {
        "schema_version": { "const": 1 }, "kind": { "const": "finish" },
        "proposal_id": { "$ref": "#/$defs/uuid" }, "run_id": { "$ref": "#/$defs/uuid" },
        "plan_revision": { "type": "integer", "minimum": 1 }, "step_id": { "$ref": "#/$defs/uuid" },
        "summary": { "type": "string", "minLength": 1, "maxLength": 2000 },
        "claimed_outcomes": { "type": "array", "maxItems": 50, "items": {
          "type": "object", "additionalProperties": false, "required": ["assertion_id"],
          "properties": { "assertion_id": { "type": "string", "minLength": 1, "maxLength": 100 } } } },
        "evidence_refs": { "$ref": "#/$defs/evidence_refs" }
      }
    },
    {
      "type": "object", "additionalProperties": false,
      "required": ["schema_version", "kind", "proposal_id", "run_id", "plan_revision", "step_id", "reason", "requested_changes"],
      "properties": {
        "schema_version": { "const": 1 }, "kind": { "const": "replan" },
        "proposal_id": { "$ref": "#/$defs/uuid" }, "run_id": { "$ref": "#/$defs/uuid" },
        "plan_revision": { "type": "integer", "minimum": 1 }, "step_id": { "$ref": "#/$defs/uuid" },
        "reason": { "$ref": "#/$defs/short_text" },
        "requested_changes": { "type": "array", "maxItems": 10, "items": { "type": "string", "minLength": 1, "maxLength": 300 } }
      }
    }
  ]
}
```

The `common` definition documents the shared fields. Each `oneOf` branch repeats them because `additionalProperties: false` does not compose across `allOf` in JSON Schema. A schema test checks that the four branches stay consistent with `common`.

Model-supplied versus server-supplied fields:

| Supplied by the model | Supplied or derived by the server (never accepted from the model) |
|---|---|
| `proposal_id`, `run_id` (echo), `plan_revision`, `step_id`, `capability_id`, `capability_version`, `arguments`, `expected_resource_revision`, `desired_outcome`, `justification`, `evidence_refs`, and for the other kinds `question`, `options`, `summary`, `claimed_outcomes`, `reason`, `requested_changes` | tenant, actor, scope, risk class, authority, logical action ID, idempotency key, canonical hash, resource key, destination, budgets and limits, policy decision, approval state, activation state |

## 9. Port signatures (PORT)

Typed Python signatures for the 15 ports of H§3, the adapter descriptor, and the separated adapter ports of H§8. They are signatures only. Names of parameters and result types are this project's own. No third-party SDK method appears here. Every port is async, tenant-scoped through an explicit `TenantContext`, and lives in `application/ports` with no framework imports (H§3). Contract tests check behavioral substitutability. Errors are typed exceptions from section 9.4 and map to the ERR codes.

### 9.1 Shared types

```python
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol, Sequence, Mapping, AsyncIterator, Literal, NewType, Any
from uuid import UUID

TenantId = NewType("TenantId", UUID); RunId = NewType("RunId", UUID); ActionId = NewType("ActionId", UUID)
PrincipalId = NewType("PrincipalId", UUID); CapabilityId = NewType("CapabilityId", UUID)
JsonObject = Mapping[str, Any]

@dataclass(frozen=True)
class TenantContext:                 # built only from verified identity and workspace, never from a request body
    tenant_id: TenantId
    principal_id: PrincipalId | None
    request_id: str
    trace_id: str | None

@dataclass(frozen=True)
class Usage:                         # unknown is None with state UNKNOWN, never zero
    input_tokens: int | None; input_state: Literal["ESTIMATED", "ACTUAL", "UNKNOWN"]
    output_tokens: int | None; output_state: Literal["ESTIMATED", "ACTUAL", "UNKNOWN"]
    cost: Decimal | None; cost_currency: str | None; cost_state: Literal["ESTIMATED", "ACTUAL", "UNKNOWN"]
```

### 9.2 The 15 ports of H§3

```python
class RunStore(Protocol):                                                   # PORT-01
    async def admit_run(self, ctx: TenantContext, request: AdmissionRequest) -> AdmissionResult: ...        # run, event, outbox in one Tx
    async def load_run(self, ctx: TenantContext, run_id: RunId) -> RunAggregate: ...                       # scoped aggregate
    async def apply_transition(self, ctx: TenantContext, run_id: RunId, expected_revision: int,
                               transition: TransitionRequest) -> TransitionResult: ...                     # superseded by PORT-36 to PORT-38 and PORT-33 (section 9.6). For runs the CAS value is control_revision (D-A20)
    async def accept_command(self, ctx: TenantContext, run_id: RunId, command: CommandRequest) -> CommandAcceptance: ...
    async def apply_command(self, ctx: TenantContext, run_id: RunId, command_id: UUID) -> CommandOutcome: ...   # inbox dedupe, sequence order
    async def read_snapshot(self, ctx: TenantContext, run_id: RunId) -> RunSnapshot: ...                   # snapshot and cursor from one view
    async def list_events(self, ctx: TenantContext, run_id: RunId, after_sequence: int, limit: int) -> EventPage: ...

class WorkflowScheduler(Protocol):                                          # PORT-02
    async def start_run(self, ref: RunRef) -> StartResult: ...             # STARTED | ALREADY_EXISTS, workflow ID from tenant and run
    async def deliver_signal(self, ref: RunRef, signal: SignalRef) -> DeliveryResult: ...   # ACCEPTED | WORKFLOW_ABSENT
    async def query_status(self, ref: RunRef) -> WorkflowStatus: ...       # RUNNING | CLOSED | ABSENT. Never business authority.

class Planner(Protocol):                                                    # PORT-03
    async def next_step(self, ctx: TenantContext, request: PlanRequest) -> PlanDecision: ...   # goal, facts, permitted capability descriptors -> bounded plan or next step

class ModelGateway(Protocol):                                               # PORT-04
    async def propose(self, ctx: TenantContext, request: ModelRequest) -> ModelResult: ...     # Proposal | ModelFailure, always with Usage. No execution.

class ContextBuilder(Protocol):                                             # PORT-05
    async def build(self, ctx: TenantContext, request: ContextRequest) -> ContextEnvelope: ... # tenant, actor, run revision, task, token budget -> envelope and provenance

class PolicyEvaluator(Protocol):                                            # PORT-06
    async def evaluate(self, ctx: TenantContext, request: PolicyRequest) -> PolicyDecision: ...   # ALLOW | DENY | APPROVAL_REQUIRED, rule IDs, policy version. Hard deny wins.

class PrivacyFilter(Protocol):                                              # PORT-07
    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult: ...    # sanitized result or deny, safe counters. Fails closed.

class ApprovalStore(Protocol):                                              # PORT-08
    async def request(self, ctx: TenantContext, action: ActionBinding) -> ApprovalRecord: ...
    async def decide(self, ctx: TenantContext, approval_id: UUID, expected_revision: int, decision: Decision) -> ApprovalRecord: ...
    async def expire(self, ctx: TenantContext, approval_id: UUID) -> ApprovalRecord: ...
    async def revoke(self, ctx: TenantContext, approval_id: UUID, expected_revision: int, reason: str) -> ApprovalRecord: ...
    async def consume(self, ctx: TenantContext, approval_id: UUID, logical_action_id: ActionId, action_hash: bytes) -> ApprovalRecord: ...   # atomic, one logical action
    async def effective_status(self, ctx: TenantContext, approval_id: UUID) -> EffectiveApproval: ...   # status, expiry and dependency vector combined

class CapabilityRegistry(Protocol):                                         # PORT-09
    async def discover(self, ctx: TenantContext, scope: DiscoveryScope) -> Sequence[CapabilityDescriptor]: ...   # only allowed capabilities
    async def get(self, ctx: TenantContext, capability_id: CapabilityId, version: int) -> CapabilityDescriptor: ...   # immutable, with config fingerprint and health
    async def check_fingerprint(self, ctx: TenantContext, capability_id: CapabilityId, version: int) -> FingerprintCheck: ...

class ReadAdapter(Protocol):                                                # PORT-10
    async def validate_input(self, call: ReadCall) -> ValidationOutcome: ...
    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult: ...    # bounded, schema, provenance, resource version, explicit truncation flag

class WriteAdapter(Protocol):                                               # PORT-11
    def guarantees(self) -> WriteGuarantees: ...                           # explicit unsupported guarantees: idempotency, fencing, reconcile
    async def validate(self, call: WriteCall) -> ValidationOutcome: ...
    async def dispatch(self, ctx: TenantContext, call: WriteCall) -> DispatchResult: ...   # SUCCESS_REPORTED | DEFINITIVE_FAILURE | NOT_SENT | UNKNOWN (LLD DSP-07)

class ArtifactStore(Protocol):                                              # PORT-12
    async def put(self, ctx: TenantContext, meta: ArtifactMeta, content: AsyncIterator[bytes]) -> ArtifactRef: ...   # checksum, quota, sensitivity, retention
    async def get(self, ctx: TenantContext, artifact_id: UUID) -> ArtifactContent: ...      # authorized per access, verifies checksum
    async def stat(self, ctx: TenantContext, artifact_id: UUID) -> ArtifactMeta: ...
    async def delete(self, ctx: TenantContext, artifact_id: UUID, basis: DeletionBasis) -> None: ...   # retention policy only

class EvidenceEngine(Protocol):                                             # PORT-13
    async def grade(self, ctx: TenantContext, request: GradeRequest) -> GradeResult: ...          # deterministic graders, denominators, INCONCLUSIVE on input mismatch
    async def build_report(self, ctx: TenantContext, eval_run_id: UUID) -> EvaluationReport: ...  # version-bound
    async def publish_activation(self, ctx: TenantContext, request: ActivationRequest) -> Activation: ...
    async def revoke_activation(self, ctx: TenantContext, activation_id: UUID, expected_revision: int, reason: str) -> Activation: ...
    async def effective_activation(self, ctx: TenantContext, activation_id: UUID) -> EffectiveActivation: ...   # recomputes manifest hash from current dependencies

class AuditSink(Protocol):                                                  # PORT-14
    async def record(self, ctx: TenantContext, event: AuditEvent) -> UUID: ...   # raises AuditUnavailable. Inside a UnitOfWork (PORT-26) it joins that Tx. Outside one it is its own Tx. There is no tx parameter (A2-14).

class TelemetryPort(Protocol):                                              # PORT-15
    def span(self, name: str, attributes: Mapping[str, str | int | bool]) -> SpanHandle: ...      # safe attributes only
    def counter(self, name: str, value: int, attributes: Mapping[str, str | int | bool]) -> None: ...
    def record_usage(self, usage: Usage, attributes: Mapping[str, str | int | bool]) -> None: ...   # best effort. Exporter failure never raises into business code.
```

### 9.3 Adapter descriptor and adapter ports

PORT-16, adapter descriptor. The fields are the H§8 list. The descriptor is immutable once registered and pinned to workflow revisions. Deployed code and configuration are fingerprinted at validation and at dispatch. Secret values are not part of it.

```python
@dataclass(frozen=True)
class AdapterDescriptor:                                                    # PORT-16
    adapter_id: str
    adapter_version: str
    capability_id: CapabilityId
    capability_key: str
    capability_version: int
    input_schema: JsonObject                         # JSON Schema, bounded sizes, extra forbidden
    output_schema: JsonObject
    effect_class: Literal["READ", "WRITE"]
    side_effect_semantics: str                       # what changes and how it is visible
    resource_resolver: str                           # name of the deterministic resolver that derives the resource key from normalized arguments
    data_classification: Literal["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"]
    credential_requirements: JsonObject              # secret reference shape and scopes. No secret value.
    egress_requirements: JsonObject                  # fixed host, path and method templates, private address policy
    permission_scopes: Sequence[str]
    idempotency_support: Literal["NONE", "KEY", "NATURAL"]
    reconcile_support: Literal["NONE", "LOOKUP_BY_IDEMPOTENCY_KEY", "LOOKUP_BY_MARKER"]
    absence_is_authoritative: bool
    external_fencing: Literal["NONE", "VERSION_PRECONDITION", "CONDITIONAL_UPDATE"]
    verification_capability_id: CapabilityId | None  # separately approved READ capability with its own read-only credential (D-A21). Registration rejects the write capability itself.
    verification_guarantee: Literal["INDEPENDENT_CREDENTIAL", "SAME_CREDENTIAL", "NONE"]   # SAME_CREDENTIAL is a weaker guarantee that the UI and evaluation report show
    expected_invariant: JsonObject                   # deterministic comparison the Verifier applies to the read result
    credential_class: Literal["READ", "WRITE"]       # a READ capability never resolves write_secret_ref (D-A11)
    freshness: Literal["SOURCE_CHECK", "NONE"]       # SOURCE_CHECK lets DSP-02b re-read the bound resource version (D-A22)
    concurrency_limit: int
    timeout_ms: int
    retry_policy: JsonObject
    health_method: str
    validation_method: str
    signature: str | None                            # verified against configured trust at registration
```

The read and write ports are PORT-10 and PORT-11 above. The remaining adapter ports are separate (H§8: "discovery, validation, health, read, write and reconcile as separate ports where appropriate"). An adapter implements only the ports it supports. A read-only adapter has no write port.

```python
class DiscoveryPort(Protocol):                                              # PORT-17
    async def list_descriptors(self, ctx: TenantContext, connector_revision_id: UUID) -> Sequence[AdapterDescriptor]: ...

class ValidationPort(Protocol):                                             # PORT-18
    async def validate(self, ctx: TenantContext, request: ConnectorValidationRequest) -> ValidationReport: ...   # connectivity, auth, schema, least privilege, timeout, invalid input, privacy filtering, side effects, receipt verification, limits and not-tested list

class HealthPort(Protocol):                                                 # PORT-19
    async def probe(self, ctx: TenantContext, connector_revision_id: UUID) -> HealthResult: ...   # healthy | degraded | unavailable | unknown. Not proof of semantic readiness.

class ReconcilePort(Protocol):                                              # PORT-20
    async def lookup(self, ctx: TenantContext, request: ReconcileLookup) -> ReconcileResult: ...  # FOUND | ABSENT | INCONCLUSIVE by idempotency key or marker
```
Verification is not a method of the write connector (A2-15, D-A21). It is the `Verifier` domain service (PORT-34, section 9.6).

H§3 lists "verify/reconcile" under WriteAdapter. This document places `lookup` on the separate ReconcilePort, following H§8, and verification on the `Verifier` service. `WriteAdapter` keeps `guarantees`, `validate` and `dispatch`. The registered descriptor is authoritative: validation and the dispatch fingerprint check assert that `guarantees()` equals the descriptor fields (A2-34). See Open issues.

### 9.6 Transaction scope and narrow stores (A2-14, A2-37)

`RunStore` (PORT-01) combined admission, inbox, transitions and stream reads, and could not express the single DSP-03 transaction. It is replaced by the ports below. Repositories refuse to run outside a UnitOfWork (DATA-RLS-03).

```python
class UnitOfWork(Protocol):                                                 # PORT-26
    async def __aenter__(self) -> "Repositories": ...                      # one Tx, one TenantContext, tenant set with is_local = true
    async def __aexit__(self, *exc) -> None: ...                            # commit or rollback, tenant setting vanishes with the Tx
class DispatchClaimStore(Protocol):                                         # PORT-27
    async def claim(self, uow: "Repositories", logical_action_id: ActionId, expected: ClaimExpectations) -> ClaimResult: ...   # the whole of LLD DSP-03 in the caller's Tx
class ResourceReservationStore(Protocol):                                   # PORT-28
    async def acquire(self, uow: "Repositories", resource_key: str, action_id: ActionId) -> Reservation: ...   # from RELEASED only, never by lease expiry
    async def release(self, uow: "Repositories", resource_key: str, basis: ReleaseBasis) -> None: ...
class BudgetLedger(Protocol):                                               # PORT-29
    async def reserve(self, uow: "Repositories", run_id: RunId, kind: BudgetKind, amount: Decimal) -> bool: ...   # False when reserved + consumed + amount > limit
    async def settle(self, uow: "Repositories", run_id: RunId, kind: BudgetKind, actual: Usage) -> None: ...      # may record overrun
class OutboxRelayStore(Protocol):                                           # PORT-30
    async def claim_batch(self, owner: str, limit: int) -> Sequence[OutboxRow]: ...     # rf_relay only, outbox columns only
    async def acknowledge(self, row_id: UUID, claim_generation: int, note: str | None) -> bool: ...
class IdempotencyStore(Protocol):                                           # PORT-31
    async def begin(self, uow: "Repositories", key: str, request_hash: bytes) -> IdempotencyState: ...   # NEW | REPLAY(response) | CONFLICT | IN_PROGRESS
class EntityStore(Protocol):                                                # PORT-32
    async def update(self, uow: "Repositories", entity_id: UUID, expected_revision: int, value: VerifiedValue) -> EntityRevision: ...   # DATA-CAS-02, invalidates dependents
class CommandInbox(Protocol):                                               # PORT-33
    async def accept(self, uow: "Repositories", run_id: RunId, command: CommandRequest) -> CommandAcceptance: ...
    async def apply_pending(self, uow: "Repositories", run_id: RunId) -> Sequence[CommandOutcome]: ...   # LLD OBX-I-05, in command_seq order
class Verifier(Protocol):                                                   # PORT-34
    async def verify(self, ctx: TenantContext, request: VerifyRequest) -> VerificationResult: ...   # reads through verification_capability_id (ReadAdapter) and compares to expected_invariant deterministically
class SecretResolver(Protocol):                                             # PORT-35
    async def resolve(self, ctx: TenantContext, ref: SecretRef, *, credential_class: Literal["READ", "WRITE"]) -> SecretValue: ...   # worker only, just in time, only after the capability is authorized for the run (INV-11). Shadow, dry-run and validation runs resolve READ only.
class RunAdmission(Protocol):                                               # PORT-36 (from PORT-01)
    async def admit_run(self, uow: "Repositories", request: AdmissionRequest) -> AdmissionResult: ...   # inserts the run as QUEUED, events and outbox
class RunTransitions(Protocol):                                             # PORT-37 (from PORT-01)
    async def apply_transition(self, uow: "Repositories", run_id: RunId, expected_control_revision: int, transition: TransitionRequest) -> TransitionResult: ...
class RunProjectionReader(Protocol):                                        # PORT-38 (from PORT-01)
    async def read_snapshot(self, ctx: TenantContext, run_id: RunId) -> RunSnapshot: ...
    async def list_events(self, ctx: TenantContext, run_id: RunId, after_sequence: int, limit: int) -> EventPage: ...
```
`ApprovalStore.consume` (PORT-08) can be called only with a Repositories handle from a UnitOfWork, because consumption must share the DSP-03 Tx.

### 9.4 Port errors

Typed exceptions raised by ports. The API layer maps them to ERR codes.

| Exception | ERR code |
|---|---|
| `NotFound`, `TenantMismatch` | `NOT_FOUND` |
| `RevisionConflict` | `REVISION_CONFLICT` or `PRECONDITION_FAILED` |
| `StateConflict`, `RunTerminal` | `STATE_CONFLICT`, `RUN_TERMINAL` |
| `PolicyDenied`, `PrivacyBlocked`, `CapabilityNotAllowed`, `ModeForbidsWrite` | `POLICY_DENIED`, `PRIVACY_BLOCKED`, `CAPABILITY_NOT_ALLOWED`, `MODE_FORBIDS_WRITE` |
| `ApprovalStale`, `ApprovalExpired`, `ApprovalNotPending` | `APPROVAL_STALE`, `APPROVAL_EXPIRED`, `APPROVAL_NOT_PENDING` |
| `ActivationStale`, `ActivationRequired`, `EvidenceIncomplete` | `ACTIVATION_STALE`, `ACTIVATION_REQUIRED`, `EVIDENCE_INCOMPLETE` |
| `BudgetExhausted`, `QuotaExceeded` | `BUDGET_EXHAUSTED`, `QUOTA_EXCEEDED` |
| `ModelUnsupported`, `ModelUnavailable`, `ModelOutputInvalid`, `ModelTimeout`, `ContextBudgetExceeded` | `MODEL_UNSUPPORTED`, `MODEL_UNAVAILABLE`, `MODEL_OUTPUT_INVALID`, `MODEL_TIMEOUT`, `CONTEXT_BUDGET_EXCEEDED` |
| `ConnectorUnavailable`, `ConnectorNotValidated`, `CapabilityVersionMismatch` | `CONNECTOR_UNAVAILABLE`, `CONNECTOR_NOT_VALIDATED`, `CAPABILITY_VERSION_MISMATCH` |
| `OutcomeUnknown` | `OUTCOME_UNKNOWN` |
| `ResourceConflict` | `RESOURCE_CONFLICT` |
| `AuditUnavailable` | `AUDIT_UNAVAILABLE` |

### 9.5 Port requirements

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| PORT-21 | Dependency direction. Ports are `Protocol` types in the application layer. Infrastructure implements them. The composition root injects them. The domain imports no framework. Import-linter rules enforce it. | H§3 | T01 | Backend |
| PORT-22 | Substitutability. Every port has a contract test suite that any implementation must pass, including the real adapters against disposable dependencies. Fakes exist only in test code and only behind these ports. | H§3, H§14, INV-20 | T01, T02 | Backend, QA |
| PORT-23 | Interface segregation. An adapter implements only the ports it supports. A write adapter declares unsupported guarantees explicitly in `guarantees()`. A caller never assumes idempotency, fencing or reconcile support that the descriptor does not declare. | H§3, H§8 | T01, T12 | Backend |
| PORT-24 | Tenant scope. Every port method that touches tenant data takes `TenantContext`. No port accepts a tenant ID from request-derived input. | H§7, INV-18 | T06 | Backend |
| PORT-25 | Failure semantics. `TelemetryPort` never raises into business code. `AuditSink` raises `AuditUnavailable`, which blocks a consequential write. `ModelGateway` returns typed failures with `Usage` rather than raising for model-level outcomes. | H§13, INV-19 | T19, T22 | Backend |

## Open issues for review

| # | Issue | H§ reference |
|---|---|---|
| 1 | H§10 lists no upload endpoint, yet the illustrative run request references `settlement_artifact_id`. `POST /v1/artifacts` (API-101) is added. Also added: `PUT /v1/contracts/{id}/draft` (API-022), contract revision detail and diff (API-024, API-025), `GET /v1/runs/{id}/commands` (API-049), `GET /v1/eval-runs` (API-063), `GET /v1/audit/exports/{id}` (API-092). H§10 allows route consolidation but asks that all actual endpoints be documented. | H§10 |
| 2 | H§10 says CAS conflicts return "409/412". This file uses 412 for `If-Match` and 409 for explicit body fields, and 428 when `If-Match` is missing. 428 is not named in H§10. | H§10 |
| 3 | The error envelope in H§10 has five fields. This file adds an optional bounded `details` object for rule IDs and revision hints. Remove it if the owner wants the envelope exactly as listed. | H§10 |
| 4 | The task asks for a gateway request with a "sanitized context envelope ref or bounded payload". The gateway cannot dereference a reference without a data store, and H§9 forbids database access. The contract uses the bounded payload only. A reference mode would need an approved authenticated fetch path, which H§9 does not allow today. | H§9, H§5 |
| 5 | H§3 puts "verify/reconcile" under `WriteAdapter` while H§8 says reconcile is a separate port. This file keeps `dispatch` on `WriteAdapter`, puts `lookup` on `ReconcilePort` and verification on the independent `Verifier` service (D-A21). | H§3, H§8 |
| 6 | The H§10 route list says `POST /v1/connectors/{id}/revisions; /validate`. This file defines validation as `POST /v1/connectors/{id}/validate` with a `revision_id` body field. | H§10 |
| 7 | `GET /v1/operations` states metrics as `MEASURED`, `UNKNOWN` or `UNAVAILABLE`. H§11 and H§15 say unknown must not be fabricated. The exact metric names belong to SRD (OBS). | H§11, H§13, H§15 |
| 8 | SSE tailing uses polling with an optional `LISTEN/NOTIFY` hint. H§10 does not choose a mechanism. SPK-06 must confirm behavior through the connection pool. | H§10, SPK-06 |
| 9 | Service authentication for the gateway allows mTLS or a scoped short-lived token. H§9 permits either. The deployment must pick one in SECURITY.md or DEPLOYMENT.md. | H§9 |
| 10 | Permission names are defined here for the endpoint table. H does not define a permission catalogue. SECURITY.md must adopt or replace them. | H§9, H§10 |
| 11 | Numeric defaults (page size, body size, array bounds, text bounds) are proposed. H§10 requires limits but gives no numbers. | H§10 |
| 12 | The approval decision returns 200 after the decision is committed, and the run effect is asynchronous. H§11 asks the UI to show accepted or pending until the committed decision is confirmed. The 200 means committed, so the UI shows pending only for the run effect. | H§11 |
| 13 | Handoff contradictions found: none that block this document. The gaps and clarifications are listed in rows 1 to 6 above. | n/a |

## Alternatives considered

API_CONTRACTS adds no choice that the handoff or ADR.md did not weigh, except the following (A2-21).

| Choice | Alternatives | Trade-off |
|---|---|---|
| `control_revision` as the CAS value for commands (D-A20) | `ETag` of a revision that every event increments | Events would invalidate every `If-Match` on an active run. A second counter costs one column |
| Optional `expected_control_revision` for PAUSE, CANCEL, REVOKE_CAPABILITY | Required for every command | A stale client could not cancel a run it can see. The dominating commands are idempotent, so skipping the check is safe |
| `UnitOfWork` plus narrow stores (PORT-26 to PORT-38) | One `RunStore` port | A single port cannot express the DSP-03 Tx and mixes admission, inbox and reads. Narrow ports mean more interfaces to test |
| Verifier as a service over a separate read capability (D-A21) | `verify` on the write adapter | The write adapter would grade its own work. The cost is a second registered capability per write |
| One idempotency store (`idempotency_keys`) | A second `runs.submission_key` store | Two stores can disagree. One store needs the IN_PROGRESS state, which is committed in its own Tx |

## Cross-references

- [README.md](README.md): ID ownership, INV-01, INV-04, INV-08, INV-09, INV-12, INV-14, INV-16, INV-18, INV-19, spike SPK-06.
- [LLD.md](LLD.md): command, approval, activation and action state machines behind the endpoints; DSP result classes (`DispatchResult`); event types; `reason_code` strings.
- [DATA_MODEL.md](DATA_MODEL.md): tables behind each resource, idempotency (DATA-T07), event stream (DATA-T49), CAS and snapshot rules (DATA-CAS-01 to DATA-CAS-04).
- AGENT_HARNESS.md (`HAR`): proposal bounds, no-progress and repair limits, steering semantics.
- CONTEXT_ENGINE.md (`CTX`): context envelope layout and dependency version vector sent to the gateway.
- SECURITY.md (`SEC`): authentication, CSRF, roles to permissions, service authentication.
- EVALUATION_SPEC.md (`EVAL`): evaluation and activation report content.
- UI_UX_SPEC.md (`UI`): event reducer, pending versus applied display, absent controls for unimplemented endpoints.
- TEST_STRATEGY.md: tests T01 to T28 cited above.
- ADR.md: ADR-01 (REST plus SSE), ADR-02 (FastAPI, Pydantic, OpenAPI), ADR-03 (Pi gateway), ADR-07 (Forge ports).

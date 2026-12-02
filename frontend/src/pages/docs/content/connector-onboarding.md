### 4. RF-01 Onboarding (Forge connectors)

**Purpose.** Let an authenticated tenant administrator register, validate and version scoped connectors and capabilities without enabling anything automatically (H§4 RF-01, H§8).

**Actors.** PRD-U-01 integration engineer (primary), PRD-U-05 security administrator, PRD-U-07 platform operator (health).

**Preconditions.**
- The caller holds an authenticated identity and tenant membership with a connector-administration grant.
- The destination (host, path, directory, database, MCP server) is within the operator-provided network allowlist.
- The secret exists in the deployment secret store and is referenced by name.

**Main flow.**
1. The actor submits a connector configuration with a secret reference (`POST /v1/connectors`). The connector is stored as `REGISTERED`, not enabled.
2. The actor requests validation (`POST /v1/connectors/{id}/validate`). The server returns 202 after it commits the request and an outbox row. The relay starts a Temporal validation workflow and the worker runs the checks (`VALIDATING`). The API process never runs adapters, never resolves connector secrets and never calls Temporal (D-A03).
3. Validation tests connectivity, authentication, schema, least privilege, timeout, invalid input, privacy filtering, side effects, receipt verification and documented limits. The result is `VALIDATED` or `FAILED`, with a report that states what was not tested.
4. Shadow evidence (RF-03) moves a validated connector to `SHADOW_READY`. Activation (RF-04) moves it to `ACTIVE`.
5. `GET /v1/capabilities` lists only the capability descriptors the caller is allowed to see, with current validation state.

**Alternate and edge flows.**
- Reconfiguration creates a new immutable revision (`POST /v1/connectors/{id}/revisions`). The active descriptor is never edited in place. The new revision starts again at validation.
- A health change does not change the lifecycle state. Health is a separate dimension: healthy, degraded, unavailable, unknown. Health is not proof of semantic readiness.
- Descriptor drift (deployed code or config fingerprint differs from the registered descriptor) is detected at validation and at dispatch. The affected capability is `STALE` or denied.
- MCP server schema drift is rejected. Resource, prompt, elicitation and sampling callbacks stay disabled without separate authorization.
- If the MCP spike (SPK-05) fails, MCP is reported as incomplete and no enabled MCP connector is shown.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Caller not authenticated | 401 | You are not signed in. |
| Caller lacks connector administration | 403 | You do not have permission to manage connectors in this workspace. |
| Connector or revision not found in the caller's tenant | 404 | Connector not found. |
| Config contains a raw secret value, an unapproved destination, a disallowed redirect or an unsafe path | 422 | The connector configuration is not allowed. Field errors identify the field. |
| Idempotency key reused with a different request | 409 | This request key was already used for a different request. |
| Revision base is stale | 409 or 412 | The connector changed. Reload and retry. |
| Validation service or example dependency unavailable | 503 | Validation cannot run now. Retry later. |
| Too many validation jobs for the tenant | 429 | Validation limit reached. Retry after the indicated time. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-01.01 | An authenticated tenant admin MUST be able to create a connector configuration that holds secret references only (never secret values). | H§4 RF-01, H§8 | T06, T22 | SECENG | L1 |
| RF-01.02 | The system MUST test connectivity with scoped credentials, schema contracts, read/write classification, network controls and health. | H§4 RF-01 | T03, T21 | SECENG | L1 |
| RF-01.03 | A connector MUST NOT be enabled automatically on registration. | H§4 RF-01, H§11 | T27 | SECENG | L1 |
| RF-01.04 | Capability activation MUST be separate from registration and from individual action approval. | H§4 RF-01 | T17, T09 | ARCH | L2 |
| RF-01.05 | An unknown or unconfigured capability MUST be denied. | H§4 RF-01, H§9 | T07 | SECENG | L1 |
| RF-01.06 | An adapter MUST declare `adapter_id`, version, capability ID and version, JSON Schema for input and output with bounded sizes, read/write classification, side-effect semantics, resource resolver, data classification, credential and egress requirements, permission scopes, supported idempotency and reconciliation, verification strategy (for a write capability, the `verification_capability_id` of a separately approved read capability, D-A21), concurrency limits, timeout, retry policy, and a health and validation method. | H§8 | T01, T21 | SECENG | L1 |
| RF-01.07 | Registered descriptors MUST be immutable and pinned to workflow revisions. Deployed code and config MUST be fingerprinted at validation and at dispatch. | H§8 | T17 | SECENG | L1 |
| RF-01.08 | Secret values MUST NOT be hashed into public evidence. The system MUST use the secret version or reference. | H§8 | T22, T28 | SECENG | L1 |
| RF-01.09 | Registration MUST validate signatures or configured trust and schema constraints. Tool metadata MUST NOT grant permissions. | H§8 | T21 | SECENG | L1 |
| RF-01.10 | The system MUST NOT install packages at runtime or execute arbitrary code from a workflow manifest. | H§8 | T21, T28 | SECENG | L1 |
| RF-01.11 | Adapters MUST NOT accept model-chosen URLs, hosts, ports, SQL strings, shell commands or filesystem paths. | H§8 | T07, T21 | SECENG | L1 |
| RF-01.12 | The connector lifecycle MUST be DISCONNECTED, REGISTERED, VALIDATING, VALIDATED or FAILED, SHADOW_READY, then ACTIVE, REVOKED or STALE. | H§8 | T17, T27 | ARCH | L1 |
| RF-01.13 | Health MUST be a separate dimension (healthy, degraded, unavailable, unknown) and MUST NOT be presented as proof of semantic readiness. | H§8 | T27, T19 | SECENG | L1 |
| RF-01.14 | Reconfiguration MUST create a new revision (`POST /v1/connectors/{id}/revisions`). An active descriptor MUST NOT be mutated. | H§8, H§10 | T17 | SECENG | L1 |
| RF-01.15 | Validation MUST cover connectivity, authentication, schema, least privilege, timeout, invalid input, privacy filtering, side effects, receipt verification and documented limits. The report MUST state what was not tested. | H§8, H§12 | T03, T21, T23 | SECENG | L1 |
| RF-01.16 | Discovery, validation, health, read, write and reconcile SHOULD be separate ports where appropriate. An adapter MUST NOT be forced to implement write methods it does not support. | H§3, H§8 | T01 | ARCH | L1 |
| RF-01.17 | The adapter contract test harness MUST use real disposable dependencies. Fake adapters MUST exist only in the test suite. | H§8, H§14 | T01, T02 | QA-SRE | L1 |
| RF-01.18 | Connector credentials MUST NOT reach model context, browser, workflow history or traces. A capability not authorized for the run MUST NOT cause credential resolution. | H§8, H§9 | T08, T22 | SECENG | L1 |
| RF-01.19 | Production connector configuration MUST be operator-provided and replaceable without source edits. Missing configuration MUST fail explicitly. | H§8, H§3 | T02 | RUNTIME | L1 |
| RF-01.20 | The SQL adapter MUST use a real PostgreSQL example database in P0 and MUST advertise only verified dialects. SQL Server MAY be supported via an approved driver with parameterized named queries or stored procedures. | H§8 | T03 | SECENG | L1 |
| RF-01.21 | The SQL adapter MUST use a read-only user, approved views or procedures and field lists, typed parameters, row and time limits, transaction boundaries and tenant predicates. It MUST NOT allow arbitrary SQL, hidden side-effect procedures or DDL, and MUST validate resource identity and version. | H§8 | T03, T21 | SECENG | L1 |
| RF-01.22 | The file adapter MUST read a fixed configured directory or an approved uploaded artifact with a typed schema (pipe-delimited, CSV or JSON). | H§8 | T03 | SECENG | L1 |
| RF-01.23 | The file adapter MUST use canonical paths and reject traversal and symlink escape. It MUST enforce size, row and time bounds, encoding validation, a safe parser, checksum and provenance. It MUST NOT accept executable files or arbitrary archives, and MUST protect exports against spreadsheet formula injection. | H§8 | T21 | SECENG | L1 |
| RF-01.24 | The REST adapter MUST target a real isolated service with idempotency support in the demo. It MAY target an authorized GitHub ticket endpoint. | H§8 | T12, T26 | SECENG | L2 |
| RF-01.25 | The REST adapter MUST use fixed host, path and method templates, schema validation, a scoped token and TLS. It MUST deny redirects to unapproved destinations, apply SSRF controls including DNS and IP revalidation and a private-address policy, and verify results with an authorized GET. It MUST NOT be a generic HTTP client. | H§8 | T21 | SECENG | L2 |
| RF-01.26 | If SPK-05 passes, the MCP adapter MUST use a pinned server and an explicitly approved read-only tool capability through the official SDK and transport, with an actual integration test. The server runs as its own example container on the demo network and the adapter connects over streamable HTTP (D-A12). If SPK-05 fails, MCP is reported as incomplete (PRD REL-P0-04). | H§8, H§1 | T21 | SECENG | L3 |
| RF-01.27 | If SPK-05 passes, the MCP adapter MUST inspect advertised schemas, register an approved descriptor, enforce a tool allowlist, auth and scope, sanitize messages and results, and bound size and timeout. Server metadata MUST be treated as untrusted and drift MUST be rejected. It MUST NOT discover untrusted servers or activate tools dynamically. | H§8 | T07, T21 | SECENG | L3 |
| RF-01.28 | `POST /v1/connectors/{id}/validate` MUST return 202 for accepted asynchronous validation, not completed success. Validation runs as a Temporal workflow started through the outbox (D-A03). | H§10 | T11, T26 | RUNTIME | L1 |
| RF-01.29 | `GET /v1/connectors`, `GET /v1/connectors/{id}` and `GET /v1/capabilities` MUST return safe config, secret references and allowed capability descriptors only. They MUST NOT return secret values. | H§10, H§4 RF-09 | T06, T22 | SECENG | L1 |
| RF-01.30 | Validation runs MUST be subject to per-tenant admission limits. | H§9 | T19 | RUNTIME | L1 |
| RF-01.31 | Connector validation, shadow runs and evaluation runs MUST be asynchronous Temporal workflows started through the outbox. The API process MUST NOT run adapters, connector validation, Presidio or model calls, MUST NOT hold connector credentials and MUST NOT call Temporal. | H§10, H§8, D-A03 | T21, T26 | ARCH | L1 |
| RF-01.32 | Validation, shadow and evaluation runs MUST resolve only the connector revision's `read_secret_ref`, which maps to a physically read-only credential. The write secret reference MUST be resolved only for an authorized dispatch. | H§4 RF-03, D-A11 | T16, T22 | SECENG | L1 |


_Source: docs/FRD.md._

# RelayForge Functional Requirements Document (FRD)

| Field | Value |
|---|---|
| Status | Draft for EGM review |
| Source of truth | [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md), SHA-256 `785D17F0926BC66D470D9FAE3B4794B3696A919D5CD645C4D98410913E24C7EB` (as recorded in [README.md](README.md)) |
| Owns IDs | `RF-01`..`RF-09`, `RF-nn.mm` |
| Handoff sources | H§4 (RF-01..RF-09), H§5 (steering), H§8 (adapter behaviour, connector lifecycle), H§10 (functional API behaviour) |
| Cites, does not define | INV, T01..T28, ADR, SPK, API, ERR, SEC, DATA, STM, HAR, CTX, EVAL |

## 1. How to read this document

- `MUST` is a release requirement. `SHOULD` is a design default. `LATER` is not a release claim (H§0).
- Actors use PRD-U IDs from [PRD.md](PRD.md): PRD-U-01 integration engineer, -02 workflow owner, -03 operator, -04 independent reviewer, -05 security administrator, -06 auditor, -07 platform operator, -08 service account.
- Failure outcomes give an HTTP status and a plain-language message. The error code taxonomy is owned by API_CONTRACTS.md. Where the handoff names a code (for example `MODEL_UNSUPPORTED`, `CONTEXT_BUDGET_EXCEEDED`), it is cited by name only.
- Endpoints are cited as method plus path from H§10. If an endpoint is not implemented for a release, the matching UI action is absent or labelled unavailable and never simulates success (H§10).
- Owner role column uses the Crew roles from H§16, with one code per role. The same codes are used in SRD.md and UI_UX_SPEC.md (A3-17):

| Abbreviation | Role |
|---|---|
| ARCH | Architecture and contract lead |
| RUNTIME | Runtime and backend engineer |
| SECENG | Connectors and security engineer |
| FE | Frontend and UX engineer |
| QA-SRE | Evaluation, QA and SRE reviewer |

- Requirement IDs are stable. A sub-requirement may be split but not renumbered.
- The last column of every requirement row is Tier: L1 Shadow, L2 Governed write, L3 Breadth, P1 or P2, as defined in PRD.md section 9.0 (D-A15). A tier orders the build and the release declaration. It does not weaken a MUST. A row that is not delivered is disclosed as missing and is never reported as passed. No L1 or L2 row depends on an L3, P1 or P2 item.
- Status codes used across the document. The H§10 rules are: 202 for accepted asynchronous work, 409 for an idempotency key reused with a different request hash, 409 or 412 for a compare-and-swap conflict, 422 for invalid input, 429 for rate limit, 503 for unavailable service, and 401, 403 or a scoped 404 for identity and authorization failures. Which of 409 and 412 applies to which conflict is not fixed by the handoff (see OI-FRD-02).

## 2. Requirement-to-invariant map

| RF | Depends on invariants (defined in README.md) |
|---|---|
| RF-01 Onboarding | INV-04, INV-11, INV-18, INV-20 |
| RF-02 Workflow Studio | INV-03, INV-08, INV-15, INV-17 |
| RF-03 Shadow | INV-05, INV-11, INV-14, INV-18 |
| RF-04 Activation | INV-04, INV-08, INV-15, INV-19 |
| RF-05 Run and steering | INV-01, INV-02, INV-03, INV-05, INV-06, INV-08, INV-12, INV-16, INV-17, INV-18 |
| RF-06 Approval | INV-04, INV-08, INV-09, INV-10 |
| RF-07 Execution | INV-01, INV-04, INV-08, INV-11, INV-12, INV-13, INV-19 |
| RF-08 Feedback and evaluation | INV-05, INV-07, INV-14, INV-18 |
| RF-09 Administration | INV-03, INV-04, INV-11, INV-18, INV-19 |

## 3. Workflow diagrams

### 3.1 Onboarding (RF-01)

```mermaid
flowchart TD
  A[Tenant admin submits connector config<br/>secret reference only] --> B{Authorized, config valid,<br/>destination allowed?}
  B -- no --> X1[403 / 422, nothing stored]
  B -- yes --> C[POST /v1/connectors<br/>state REGISTERED, not enabled]
  C --> D[POST /v1/connectors/id/validate<br/>202, async: outbox row, then a<br/>Temporal validation workflow on the worker]
  D --> E[VALIDATING:<br/>connectivity, auth, schema,<br/>least privilege, timeout,<br/>invalid input, privacy,<br/>side effects, receipt check]
  E --> F{All required checks pass?}
  F -- no --> G[FAILED with report<br/>incl. what was not tested]
  F -- yes --> H[VALIDATED]
  H --> I[Shadow evidence later makes it SHADOW_READY]
  G --> J[New revision via<br/>POST /v1/connectors/id/revisions]
  J --> D
```

### 3.2 Contract publish (RF-02)

```mermaid
flowchart TD
  A[Create or edit draft contract] --> B[Server validation:<br/>schemas, references, DAG,<br/>capabilities, budgets, profiles]
  B -- invalid --> C[422 with field errors]
  B -- valid --> D[POST /v1/contracts/id/publish<br/>exact draft revision]
  D --> E{Draft revision still current?<br/>caller authorized?}
  E -- no --> F[409 or 412, refetch]
  E -- yes --> G[Immutable published revision]
  G --> H{Material change from<br/>prior revision?}
  H -- yes --> I[Affected activations revoked,<br/>revalidation required]
  H -- no --> J[Ready for shadow]
  I --> J
```

### 3.3 Shadow (RF-03)

```mermaid
sequenceDiagram
  participant O as Workflow owner / operator
  participant API as Control plane
  participant RL as Outbox relay
  participant WF as Temporal workflow
  participant B as Existing baseline output
  participant M as compute.match_records
  participant C as Candidate run with Pi
  participant F as Read-only adapters
  participant EV as Evidence engine
  O->>API: POST /v1/runs mode shadow
  API-->>O: 202 run ID after durable commit
  RL->>WF: outbox relay starts workflow
  WF->>F: read immutable input snapshot (read-only credentials)
  par baseline
    WF->>B: read the customer process output through a read capability
  and candidate
    WF->>M: deterministic matching, no model call
    WF->>C: Pi explains verified results, proposes next capability
  end
  WF->>EV: baseline, candidate, independent expected outcome
  EV->>EV: exact decimal comparison, write count
  alt inputs differ or read has side effect or verification failed
    EV-->>O: INCONCLUSIVE (never pass)
  else comparable
    EV-->>O: report with versions and fingerprints
  end
```

### 3.4 Activation (RF-04)

```mermaid
flowchart TD
  A[Evidence report<br/>pass/fail, uncertainty, fingerprints] --> B{Complete and current?<br/>no critical failed or unknown check?}
  B -- no --> S[Stale or blocked, reason shown,<br/>revalidation path]
  B -- yes --> C[Authorized activator<br/>POST /v1/activations]
  C --> D[Scoped expiring activation<br/>manifest hash]
  D --> E[Admission: compare current dependencies]
  E --> F[Before each write: compare again]
  F -- material drift, failed health,<br/>policy revocation, expiry --> G[Affected dispatch blocked,<br/>activation invalid]
  F -- match --> H[Dispatch still needs<br/>action approval]
  D --> R[POST /v1/activations/id/revoke]
  R --> G
```

### 3.5 Run with approval (RF-05, RF-06, RF-07)

```mermaid
sequenceDiagram
  participant U as Operator
  participant API as Control plane
  participant DB as Run Store
  participant WF as Temporal
  participant P as plan_next_step activity, context, Pi
  participant PE as Policy
  participant R as Independent reviewer
  participant EX as Executor
  participant AD as Forge adapter
  U->>API: POST /v1/runs
  API->>DB: run, event, outbox in one transaction
  API-->>U: 202 run ID
  DB->>WF: outbox relay starts workflow (stable ID)
  WF->>P: build sanitized context, ask Pi for the next step in the current plan revision
  P-->>WF: structured proposal (propose_action)
  WF->>PE: deterministic policy, privacy, budget check
  PE-->>WF: approval required
  WF->>DB: AWAITING_APPROVAL (worker released)
  R->>API: GET /v1/approvals/id (exact payload)
  R->>API: POST /v1/approvals/id/decision (expected revision)
  API->>DB: decision committed
  API-->>R: accepted, then applied after commit
  DB->>WF: signal with reference
  WF->>EX: final authorization (membership, policy, activation, args, revision, expiry, budget)
  EX->>DB: persist intent, claim, consume approval
  EX->>AD: dispatch with logical action ID and idempotency key
  AD-->>EX: result or timeout
  EX->>AD: independent verification read
  EX->>DB: receipt and safe evidence
  WF->>P: rebuild context, continue until verified completion
```

### 3.6 Reconciliation (RF-07, RF-06)

```mermaid
flowchart TD
  A[Dispatch: timeout, lost response,<br/>or crash after claim] --> B[Action OUTCOME_UNKNOWN<br/>Run NEEDS_RECONCILIATION, nonterminal]
  B --> C{Capability idempotent or<br/>lookup by reference possible?}
  C -- yes --> D[Temporal reconciliation workflow looks up<br/>external state, same logical ID and key]
  D --> E{Evidence found?}
  E -- verified effect --> F[VERIFIED_SUCCESS, receipt]
  E -- verified no effect --> G[VERIFIED_NO_EFFECT,<br/>safe retry only if capability allows]
  E -- none --> H[Quarantine resource,<br/>authorized manual resolution]
  C -- no, non-idempotent write --> H
  H --> I[POST /v1/actions/id/reconcile<br/>attestation recorded separately<br/>from verified receipt, audited]
  F --> J[Run continues: VERIFYING or PLANNING]
  G --> J
  I --> K[resolution basis MANUAL_ATTESTATION<br/>run is never COMPLETED: it continues planning<br/>or ends FAILED or CANCELLED]
```

## 4. RF-01 Onboarding (Forge connectors)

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

## 5. RF-02 Workflow Studio (contracts)

**Purpose.** Create, validate, version and publish workflow contracts. A contract is the versioned definition of goal, schemas, permitted capabilities, invariants, budgets, approval policy and evaluation requirements (H§4 RF-02).

**Actors.** PRD-U-02 workflow owner (primary), PRD-U-01 integration engineer, PRD-U-05 security administrator.

**Preconditions.** Caller has a contract-authoring grant. The referenced capabilities, model profiles and prompt versions exist and the caller is authorized to select them.

**Main flow.**
1. The actor creates a draft contract (`POST /v1/contracts`) and edits it. The draft is editable. Published revisions are not.
2. The server validates schemas, references, DAG dependencies when static, and bounds on dynamic planning.
3. The actor compares revisions (`GET /v1/contracts/{id}/revisions`).
4. The actor publishes the exact draft revision (`POST /v1/contracts/{id}/publish`). The result is an immutable revision.
5. The actor may start a shadow, dry-run or live run only if the revision is eligible (RF-03, RF-04, RF-05).

**Alternate and edge flows.**
- A run already in progress keeps the revision it was admitted with.
- A change that is unsafe for existing activations triggers revocation and revalidation (RF-04).
- Server validation is authoritative. Client-side validation is a convenience.
- Dynamic planning is allowed only inside the bounds the contract states.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Contract or revision not visible to caller | 404 | Contract not found. |
| Caller lacks authoring or publish grant | 403 | You do not have permission to change this contract. |
| Schema, reference, DAG, budget or capability error | 422 | The contract is not valid. Field errors list each problem. |
| Draft changed since the caller loaded it | 409 or 412 | The draft was changed by someone else. Reload before publishing. |
| Idempotency key reused with a different request | 409 | This request key was already used for a different request. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-02.01 | The system MUST allow creation of a draft contract and MUST keep drafts distinct from immutable published revisions. | H§4 RF-02, H§11 | T27 | ARCH | L1 |
| RF-02.02 | The system MUST validate schemas and references on the server. | H§4 RF-02, H§11 | T10, T27 | ARCH | L1 |
| RF-02.03 | Publishing MUST create an immutable revision from the exact draft revision (`POST /v1/contracts/{id}/publish`). | H§4 RF-02, H§10 | T10, T17 | ARCH | L1 |
| RF-02.04 | The system MUST support comparing revisions. | H§4 RF-02 | T27 | FE | L3 |
| RF-02.05 | The contract MUST allow choosing authorized model and prompt profiles. Profiles MUST be immutable versions that pin provider and model ID, capabilities, region, context limit, temperature, output cap, tokenizer or estimation strategy and cost metadata. | H§4 RF-02, H§6 | T04, T18 | ARCH | L1 |
| RF-02.06 | The contract MUST declare business invariants, capability and resource restrictions, execution budgets, output schema, dependencies, approval policy and evaluation requirements. | H§4 RF-02 | T03, T23 | ARCH | L1 |
| RF-02.07 | An existing run MUST pin its contract revision. | H§4 RF-02 | T05 | RUNTIME | L1 |
| RF-02.08 | An unsafe change MUST trigger revocation of affected activations and revalidation. | H§4 RF-02, H§12 | T17 | ARCH | L2 |
| RF-02.09 | The system MUST validate bounded steps and DAG dependencies when static. Dynamic planning MUST be bounded by the contract. | H§4 RF-02 | T04, T19 | RUNTIME | L1 |
| RF-02.10 | The editor MUST NOT permit arbitrary code execution. | H§4 RF-02 | T21 | SECENG | L1 |
| RF-02.11 | P0 authoring MUST be a guided form with graph preview and a YAML or JSON view. A full drag-and-drop programming editor MUST NOT be built. | H§11 | T27 | FE | L1 |
| RF-02.12 | A contract MUST NOT contain unsafe URLs or code. | H§11 | T21 | SECENG | L1 |
| RF-02.13 | Contract endpoints `GET/POST /v1/contracts` and `GET /v1/contracts/{id}/revisions` MUST exist for draft, list, compare and inspect. | H§10 | T27 | RUNTIME | L1 |
| RF-02.14 | Model and prompt profile endpoints (`GET/POST /v1/model-profiles`, `/v1/prompt-versions`) MUST return safe metadata only and MUST create a new immutable version on every edit. | H§10, H§6, H§11 | T04, T22 | RUNTIME | L1 |
| RF-02.15 | Starting a shadow, live or dry run from Studio MUST be offered only if the revision is eligible. | H§11 | T27 | FE | L1 |
| RF-02.16 | Publish and profile creation MUST use the idempotency and compare-and-swap conventions (If-Match or explicit expected revision). | H§10 | T10, T11 | RUNTIME | L1 |
| RF-02.17 | A contract MAY reference the built-in deterministic capabilities of the `compute.*` family by name, with typed parameters only (for example keys, tolerance and currency). A contract MUST NOT contain code or expressions. | H§4 RF-02, D-A13 | T03, T21 | ARCH | L1 |

## 6. RF-03 Shadow and dry run

**Purpose.** Compare the output of the customer's existing baseline process and a candidate AI-assisted process on equivalent input, with independent expected outcomes, without any external write (H§4 RF-03, H§12).

**Actors.** PRD-U-02 workflow owner, PRD-U-03 operator, PRD-U-06 auditor (reads results). Service accounts (PRD-U-08) may start via API.

**Preconditions.** A published contract revision. A validated connector with read capabilities. A separately approved independent read capability for verification. Read-only credentials are provisioned. The baseline output of the customer's existing process is reachable through a registered read capability (D-A13).

**Main flow.**
1. The actor starts a run in `shadow` mode (`POST /v1/runs`, illustrative example in H§10). The server returns 202 with a run ID after the durable commit. The run executes as a Temporal workflow started through the outbox (D-A03).
2. The workflow reads an immutable input snapshot, or a documented time-consistent reference. Timestamps and data revisions are recorded.
3. The baseline result is the output of the customer's existing process, read through a registered read capability (the file adapter in the example). The candidate's matching, differences and counts come from the built-in deterministic capability `compute.match_records` on the same snapshot. Pi only explains the verified result and proposes the next capability (D-A13).
4. The evidence engine compares results with independent ground truth using exact decimal comparison and predefined tolerances.
5. A report is produced with version and fingerprint information. The report states what was not tested.

**Alternate and edge flows.**
- If comparison inputs differ, or a read endpoint is found to have side effects, the result is INCONCLUSIVE or the run is denied. It is never a pass.
- If verification fails, the result is INCONCLUSIVE.
- A dry run produces no external side effect. Simulation is labelled as simulation and is never shown as a verified real action.
- The baseline may be wrong. Agreement between baseline and candidate is not treated as correctness.
- Read-only validation also applies privacy and authorization.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Contract revision not eligible for shadow | 422 | This contract revision cannot run in shadow mode. |
| Read-only credential not provisioned or write capability requested | 403 | Shadow runs cannot use write capabilities. |
| Tenant admission limit reached | 429 | Too many evaluation or shadow runs. Retry after the indicated time. |
| Backend or model unavailable | 503 | The service is temporarily unavailable. |
| Inputs differ between baseline and candidate | 200 on the report, result INCONCLUSIVE | Comparison is inconclusive because the inputs were not equivalent. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-03.01 | Baseline and candidate MUST run on an equivalent immutable input snapshot or a documented time-consistent reference. | H§4 RF-03, H§12 | T03, T23 | QA-SRE | L1 |
| RF-03.02 | The system MUST record timestamps and data revisions for the inputs used. | H§4 RF-03 | T23 | QA-SRE | L1 |
| RF-03.03 | The comparison MUST use independent ground truth and assertions. | H§4 RF-03, H§12 | T03, T23 | QA-SRE | L1 |
| RF-03.04 | Shadow and dry run MUST use physically read-only credentials and expose no write capability. This MUST NOT rely only on a UI switch. The credential is the connector revision's `read_secret_ref` (D-A11). | H§4 RF-03 | T16 | SECENG | L1 |
| RF-03.05 | If comparison inputs differ or a read endpoint has side effects, the result MUST be inconclusive or denied. | H§4 RF-03, H§12 | T16, T23 | QA-SRE | L1 |
| RF-03.06 | A dry run MUST produce no external side effect and MUST distinguish simulation from a real verified action. | H§4 RF-03 | T16 | RUNTIME | L1 |
| RF-03.07 | Read-only validation MUST obey privacy and authorization. | H§4 RF-03 | T08, T06 | SECENG | L1 |
| RF-03.08 | The external write count in shadow MUST be zero, including under a malicious proposal and endpoint classification test. | H§14 T16, README INV-14 | T16 | SECENG | L1 |
| RF-03.09 | Evidence generated by a shadow run MUST NOT grant itself activation. | H§12 | T17, T23 | QA-SRE | L1 |
| RF-03.10 | The independent verifier MUST use a separately approved read capability and an expected business invariant, not only the same untrusted connector response. For a write capability this is the read capability named by `verification_capability_id` in the write descriptor, with its own read-only credential (D-A21). | H§12 | T03, T23 | QA-SRE | L1 |
| RF-03.11 | The baseline output (from the customer's existing process) and the candidate MUST be computed from the identical record snapshot. Monetary results MUST use exact decimal comparison with explicitly defined tolerances, and missing-record and unmatched-count assertions. | H§12 | T03, T23 | QA-SRE | L1 |
| RF-03.12 | If input changed or verification failed, the system MUST mark the result INCONCLUSIVE and MUST NOT mark it as pass. | H§12 | T23 | QA-SRE | L1 |
| RF-03.13 | A validation or shadow report MUST include what was not tested. | H§12 | T23 | QA-SRE | L1 |
| RF-03.14 | Shadow start MUST use `POST /v1/runs` with mode `shadow` and return 202. The run executes as a Temporal workflow started through the outbox. The set of valid mode values is not fixed in the handoff (see OI-FRD-04). | H§10, H§11, D-A03 | T11, T16 | RUNTIME | L1 |
| RF-03.15 | The candidate's unmatched, missing and duplicate sets and decimal differences MUST be produced by the built-in generic capability `compute.match_records` (keyed join, exact decimal comparison with the contract's declared tolerance, and a currency check). The capability MUST live in production code, MUST contain no example-specific logic and MUST be configured only by the contract. The model MUST NOT perform arithmetic, and no model call MUST occur between the reads and the comparison. | H§12, D-A13 | T02, T03, T23 | ARCH | L1 |
| RF-03.16 | The baseline MUST be the customer's existing process. RelayForge MUST reach it only through a registered read capability (in the example, the file adapter reading the output file of the script under `examples/financial-reconciliation/baseline/`). Baseline code MUST NOT be in production images. Expected outcomes MUST be authored independently of the baseline and the candidate (under `evals/` in the example). | H§12, D-A13 | T02, T03, T23 | QA-SRE | L1 |

## 7. RF-04 Activation

**Purpose.** Let an authorized activator publish a scoped, expiring activation bound to current evidence. Activation allows a bounded workflow. It does not replace action approval (H§4 RF-04, H§12).

**Actors.** PRD-U-05 security administrator or a user with the activator grant, PRD-U-02 workflow owner (requests), PRD-U-06 auditor (reads).

**Preconditions.** A complete, current evidence report. No critical failed or unknown checks. The activator is authorized for the scope and is not the sole author of the evidence if separation is configured (the handoff does not define this, see OI-FRD-05).

**Main flow.**
1. The actor reviews pass or fail, uncertainty and version fingerprints in the evidence view (Evaluation Lab).
2. The activator publishes an activation (`POST /v1/activations`) scoped to an approved capability set, with an expiry. The server computes the manifest hash.
3. At admission and before every write, current dependencies are compared with the manifest.
4. The activator may revoke (`POST /v1/activations/{id}/revoke`).

**Alternate and edge flows.**
- A material change to any manifest field invalidates the activation. Affected dispatch is blocked.
- Failed required health, policy revocation or expiry blocks affected dispatch.
- A run in progress does not continue unsafe writes after revocation. An action already claimed may complete and is then reconciled, because revocation across a network is not atomic.
- A new model fallback requires a valid activation for an equivalent profile, not just compatibility.
- The UI shows the stale reason and the revalidation path.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Caller lacks activator grant | 403 | You do not have permission to activate this workflow. |
| Evidence incomplete, stale or has a critical failed or unknown check | 422 | Activation is blocked because the evidence is missing, stale or failed. |
| Evidence changed since the caller reviewed it | 409 or 412 | The evidence changed. Review it again. |
| Activation not found for caller | 404 | Activation not found. |
| Dispatch blocked by invalid activation | 403 on the command path, action status DENIED | This action is blocked because the activation is no longer valid. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-04.01 | The evidence review MUST show pass or fail, uncertainty and version fingerprints. | H§4 RF-04 | T23, T27 | QA-SRE | L2 |
| RF-04.02 | An authorized activator MUST publish a scoped, expiring activation. | H§4 RF-04 | T17 | ARCH | L2 |
| RF-04.03 | Material drift, failed required health, policy revocation or expiry MUST block affected dispatch. | H§4 RF-04 | T17 | RUNTIME | L2 |
| RF-04.04 | Activation MUST NOT replace action approval. | H§4 RF-04 | T09, T17 | ARCH | L2 |
| RF-04.05 | The system MUST NOT promote automatically from feedback. | H§4 RF-04 | T23 | QA-SRE | L2 |
| RF-04.06 | Administrative changes to activation MUST be authenticated and audited. | H§4 RF-04 | T22 | SECENG | L2 |
| RF-04.07 | The activation manifest MUST be an immutable canonical hash over tenant and scope, workflow revision, capability versions, actual connector configuration fingerprint, model and prompt versions and parameters, privacy and policy version, dataset, grader and report versions, business-invariant definitions, relevant environment and runtime version, required pass thresholds, approver identity, expiry and revocation epoch. | H§12 | T17 | ARCH | L2 |
| RF-04.08 | Activation MUST require complete and current evidence, no critical failed or unknown checks, and an authorized activator. The scope MUST be only the approved capability set. | H§12 | T17, T23 | QA-SRE | L2 |
| RF-04.09 | The system MUST compare current dependencies at admission and before each write. A material change MUST invalidate affected activations atomically through a version check. | H§12 | T17 | RUNTIME | L2 |
| RF-04.10 | In-progress runs MUST NOT continue unsafe writes after revocation. | H§12, H§7 | T14, T17 | RUNTIME | L2 |
| RF-04.11 | A model fallback MUST require a valid activation for an equivalent profile. | H§12, H§6 | T17 | ARCH | P1 |
| RF-04.12 | The UI MUST show the stale reason and the revalidation path. | H§12 | T27 | FE | L2 |
| RF-04.13 | Pass thresholds MUST be chosen and documented before evaluation. Security gates MUST NOT be waived for an advertised release. | H§12 | T23, T28 | QA-SRE | L2 |
| RF-04.14 | `GET/POST /v1/activations` and `POST /v1/activations/{id}/revoke` MUST exist for evidence-bound activation and revocation. | H§10 | T17 | RUNTIME | L2 |
| RF-04.15 | A public demo user MUST NOT be able to activate arbitrary external writes, modify policy or configure destinations. | H§12 | T06, T22 | SECENG | L2 |
| RF-04.16 | A passing finite test set MUST NOT be presented as proof of universal safety. | H§12 | T23 | QA-SRE | L2 |

## 8. RF-05 Run and steering

**Purpose.** Start durable runs and let authorized users read their state and steer them, without any direct tool endpoint (H§4 RF-05, H§5).

**Actors.** PRD-U-03 operator (primary), PRD-U-08 service account, PRD-U-06 auditor (read).

**Preconditions.** Published contract revision. Admission conditions hold: tenant, permission, quota, activation or mode, schema, idempotency. A configured model profile and a reachable model gateway.

**Main flow.**
1. Submit goal, contract revision, inputs and mode (`POST /v1/runs`). The request carries an idempotency key.
2. Admission checks tenant, permission, quotas, activation or mode, schema and idempotency.
3. The server commits the run, an event and an outbox row in one transaction, then returns 202 with the run ID and a status link.
4. The outbox relay starts the Temporal workflow with a deterministic workflow ID derived from tenant and run. A duplicate start is treated as delivered. A closed run workflow is never restarted under the same ID (D-A18).
5. The governed loop runs: load contract and state, select the next eligible step, build sanitized context, request a Pi proposal, validate, check policy, privacy and budgets, await approval if required, reauthorize, persist intent, dispatch, verify, persist the receipt, rebuild context, repeat until verified completion, cancellation, explicit failure or a bounded limit (H§5).
6. The client reads state (`GET /v1/runs/{id}`), events (`GET /v1/runs/{id}/events`), actions, context and artifacts (`GET /v1/runs/{id}/actions`, `/context`, `/artifacts`).
7. The operator steers with typed commands (`POST /v1/runs/{id}/commands`). `POST /v1/runs/{id}/cancel` delegates to the same handler.

**Alternate and edge flows.**
- Closing the browser does not stop the run.
- Steering commands apply at safe boundaries. An in-flight action may complete.
- Cancel intent and pause intent are stored when the command is accepted. A run with a recorded cancel or pause intent dispatches no new write, even before the command is applied (D-A20).
- A per-run capability revocation is stored for that run only. It never changes tenant activations (D-A20).
- If no model provider key is configured, model activities fail with `MODEL_UNAVAILABLE`. The system never produces fake output (D-A10).
- A late or duplicate command is deduplicated by command ID and cannot resurrect a terminal run.
- Budget exhaustion stops the run explicitly (not silently).
- If the provider cannot produce acceptable structured output, the run fails with `MODEL_UNSUPPORTED` or uses an approved equivalent profile after revalidation. The system does not silently switch models or loosen parsing.
- If mandatory context cannot fit the budget, the run is decomposed or fails with `CONTEXT_BUDGET_EXCEEDED`.
- A repeated proposal fingerprint or step limit stops a no-progress loop.
- Pause does not discard a reconciliation obligation. A run is not shown as `PAUSED` while an unhandled uncertain write would be hidden.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Not authenticated | 401 | You are not signed in. |
| Not permitted, or resource outside the caller's tenant | 403 or scoped 404 | You cannot access this run. |
| Invalid goal, inputs or schema | 422 | The request is not valid. Field errors list each problem. |
| Idempotency key reused with a different request | 409 | This request key was already used for a different request. |
| Command's expected control revision is stale | 409 or 412 | The run changed. Reload and try again. |
| Command invalid for current status (for example resume on a terminal run) | 409 | This command cannot be applied in the current run state. |
| Rate limit or quota reached | 429 | Too many requests. Retry after the indicated time. |
| Queue full or dependency down | 503 | The service is busy or unavailable. Retry after the indicated time. |
| Activation absent or invalid for a live run | 403 | This workflow is not currently activated for live execution. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-05.01 | The system MUST accept a run from goal, contract and inputs. | H§4 RF-05 | T11 | RUNTIME | L1 |
| RF-05.02 | Admission MUST check tenant, permission, quotas, activation or mode, schema and idempotency. | H§4 RF-05 | T11, T19 | RUNTIME | L1 |
| RF-05.03 | The system MUST return an accepted run ID only after a durable DB commit, and MUST queue the workflow through the outbox. The relay is a delivery mechanism only: it starts or signals workflows and records delivery. It MUST NOT call adapters or change business state (D-A02). | H§4 RF-05, H§7 | T15 | RUNTIME | L1 |
| RF-05.04 | `POST /v1/runs` MUST return 202 with a run ID and status link. 202 means accepted, not completed. | H§10 | T11 | RUNTIME | L1 |
| RF-05.05 | Closing the browser MUST NOT stop execution. | H§4 RF-05 | T20, T05 | RUNTIME | L1 |
| RF-05.06 | The client MUST be able to read current state, events and scoped artifacts. | H§4 RF-05 | T20 | RUNTIME | L1 |
| RF-05.07 | The system MUST support pause, resume, cancel, clarify, replan, revoke capability and budget controls. | H§4 RF-05, H§5 | T14 | RUNTIME | L2 |
| RF-05.08 | The system MUST NOT expose a direct arbitrary tool endpoint. | H§4 RF-05, H§10 | T07, T21 | SECENG | L1 |
| RF-05.09 | Steering commands MUST be: `pause`, `resume`, `cancel`, `clarify`, `revise_goal`, `replan`, `revoke_capability`, `adjust_budget`. | H§5 | T14 | RUNTIME | L2 |
| RF-05.10 | Each steering command MUST be authenticated, checked against the expected control revision (`expected_control_revision`), deduplicated by command ID, persisted in `commands` with its outbox row, and then signalled to Temporal. The signal carries only a "commands pending" marker and a watermark. The authoritative commands are read from `commands` (D-A19). | H§5, H§7 | T14, T15 | RUNTIME | L2 |
| RF-05.11 | The system MUST acknowledge a command only after commit and MUST display pending versus applied. | H§5, H§11 | T14, T20 | RUNTIME | L2 |
| RF-05.12 | Commands MUST apply at safe boundaries. An in-flight action MAY complete. The workflow MUST apply pending commands in `sequence` order through an `apply_commands` activity and never during an in-flight dispatch activity. Outbox rows are independent, so one failed row MUST NOT block a later cancel (D-A19). | H§5 | T14 | RUNTIME | L2 |
| RF-05.13 | A goal revision MUST invalidate dependent plans, summaries and approvals. | H§5 | T14, T10 | RUNTIME | L2 |
| RF-05.14 | No new write MUST be dispatched after pause, cancel or revoke is applied. | H§5 | T14 | RUNTIME | L2 |
| RF-05.15 | Model output MUST NOT change policy. | H§5 | T04, T07 | SECENG | L1 |
| RF-05.16 | Write steps within a run MUST execute serially. Parallel read steps MUST be allowed only if the contract and adapter both allow it and deterministic dependency checks pass. | H§5 | T13, T19 | RUNTIME | L2 |
| RF-05.17 | The system MUST NOT implement agent swarms or independent delegated controllers. Future specialists MUST use the same proposal port and limits. | H§5 | T01 | ARCH | L1 |
| RF-05.18 | Temporal MUST be the single scheduling authority and the governed loop MUST be one Python workflow plus application activities. | H§5 | T05, T01 | ARCH | L1 |
| RF-05.19 | Pi MUST return a bounded structured proposal only. It MUST NOT call adapters, run its own tool loop or manage persistent enterprise state. | H§5 | T04, T01 | ARCH | L1 |
| RF-05.20 | The proposal MUST contain `proposal_id`, `run_id`, `plan_revision`, `step_id`, `capability_id`, `capability_version`, typed `arguments`, expected resource revision, desired outcome, a short user-facing justification and evidence references. | H§5 | T04 | ARCH | L1 |
| RF-05.21 | The server MUST supply and validate actor, tenant, scope, risk, authority, action ID and budgets. It MUST NOT accept them from the model. | H§5 | T04, T07 | SECENG | L1 |
| RF-05.22 | The system MUST validate proposals with a strict Pydantic schema (extra fields forbidden, no coercion of sensitive identifiers, bounded lengths) independent of provider structured output. | H§5 | T04 | RUNTIME | L1 |
| RF-05.23 | The permitted proposal responses MUST be typed `clarify`, `finish`, `propose_action` and `replan`. `finish` MUST require verifier checks. | H§5 | T04, T03 | RUNTIME | L1 |
| RF-05.24 | A malformed or out-of-contract proposal MUST be denied or repaired within bounds. Free-form text MUST NOT be executed. | H§5 | T04 | RUNTIME | L1 |
| RF-05.25 | If the provider cannot give acceptable structured output, the system MUST fail with `MODEL_UNSUPPORTED` or use an approved equivalent profile after revalidation. It MUST NOT silently switch models or loosen parsing. | H§5 | T04, T19 | RUNTIME | L1 |
| RF-05.26 | The system MUST track repeated proposal fingerprints and step limits (no-progress detection). | H§5 | T19 | RUNTIME | L1 |
| RF-05.27 | The system MUST limit per-run model calls, tokens, cost, wall duration, steps, retries, tool calls, parallelism and output bytes. It MUST reserve budgets before scheduling concurrent work, settle actual usage and stop explicitly on exhaustion. | H§5 | T19, T24 | RUNTIME | L1 |
| RF-05.28 | An operator MAY reduce limits or request an increase within authorized ceilings. The model MUST NOT alter its own limits. | H§5 | T14 | RUNTIME | L2 |
| RF-05.29 | No hidden chain-of-thought MUST be stored or shown. Only a short model-provided justification MAY be shown and it MUST be distinguished from the authoritative policy decision. | H§5, H§13 | T04, T22 | RUNTIME | L1 |
| RF-05.30 | Run statuses MUST be CREATED, QUEUED, PLANNING, VALIDATING, AWAITING_APPROVAL, EXECUTING, VERIFYING, RETRY_WAIT, PAUSING, PAUSED, CANCEL_REQUESTED, NEEDS_RECONCILIATION, COMPLETED, FAILED, DENIED, CANCELLED, EXPIRED. Terminal states are COMPLETED, FAILED, DENIED, CANCELLED and EXPIRED, and only when no unresolved consequential external intent remains. NEEDS_RECONCILIATION MUST be nonterminal. | H§7 | T14, T12 | RUNTIME | L1 |
| RF-05.31 | A paused run MUST NOT dispatch any new action, but MAY still have an in-flight read or an already dispatched external operation to verify. The system MUST NOT enter PAUSED while an unhandled uncertain write would be hidden. | H§7 | T14 | RUNTIME | L2 |
| RF-05.32 | Cancellation MUST become CANCELLED only after pending effects are resolved. Otherwise the run MUST go to reconciliation. Cancellation MUST NOT imply rollback. | H§7, H§4 RF-06 | T14 | RUNTIME | L2 |
| RF-05.33 | A late command MUST NOT resurrect a terminal run. Outbox delivery acknowledgement MUST be exposed separately from application acknowledgement. | H§7 | T15 | RUNTIME | L2 |
| RF-05.34 | A mutation MUST use an idempotency key scoped to actor, tenant and operation. The same key with a different request hash MUST return 409. | H§10 | T11 | RUNTIME | L1 |
| RF-05.35 | `GET /v1/runs` MUST be paginated by cursor with limits. `GET /v1/runs/{id}` MUST return the authoritative projection with a revision or watermark. | H§10 | T20, T27 | RUNTIME | L1 |
| RF-05.36 | `POST /v1/runs/{id}/commands` MUST accept typed commands with durable acknowledgement. `POST /v1/runs/{id}/cancel` MUST delegate to the same handler with no separate semantics. | H§10 | T14 | RUNTIME | L2 |
| RF-05.37 | `GET /v1/runs/{id}/events` MUST be authorized SSE with replay cursor or `Last-Event-ID`, bounded heartbeat and snapshot resynchronization. | H§10 | T20 | RUNTIME | L1 |
| RF-05.38 | The event envelope MUST carry `event_id`, `run_id`, `sequence`, `type`, `occurred_at`, `control_revision`, optional `step_id`, `action_id`, `attempt_id`, `trace_id`, and sanitized `data` or a scoped reference. | H§10 | T20 | RUNTIME | L1 |
| RF-05.39 | The snapshot MUST return `last_sequence`. A client subscribes after that sequence, receives committed events in order, deduplicates, detects gaps, and resnapshots at a retention boundary. Snapshot and cursor MUST come from one consistent committed view. | H§10, H§7 | T20 | RUNTIME | L1 |
| RF-05.40 | Each stream MUST be authenticated and membership or revocation MUST be rechecked periodically. The stream MUST close on expiry. SSE connections and per-client buffers MUST be bounded. | H§10 | T20, T06 | RUNTIME | L1 |
| RF-05.41 | `GET /v1/runs/{id}/actions`, `/context` and `/artifacts` MUST return scoped execution evidence, safe context metadata and artifacts. Context MUST be sanitized projected metadata only. | H§10 | T06, T18 | RUNTIME | L1 |
| RF-05.42 | Admission MUST apply 429 for rate limits and 503 with retry advice for unavailable service. Queues MUST be bounded with fair tenant quotas. | H§10, H§7 | T19, T24 | RUNTIME | L1 |
| RF-05.43 | The system MUST NOT claim an atomic transaction across Postgres and Temporal. It MUST use the transactional outbox and reconcile accepted-but-unapplied commands. Reconciliation of unapplied commands and of orphaned runs MUST run as Temporal workflows (a Temporal Schedule for the periodic sweep), not in the relay (D-A02). | H§7 | T15 | RUNTIME | L2 |
| RF-05.44 | A stale inference MUST NOT become authoritative. If the underlying entity, permissions, contract or policy changes while inference is in flight, the affected proposal MUST be invalidated on return and context rebuilt. | H§6 | T10, T18 | RUNTIME | L1 |
| RF-05.45 | Context MUST be bounded by a token budget. Mandatory facts, policy constraints, pending approval and provenance MUST NOT be silently truncated. The system MUST decompose or return `CONTEXT_BUDGET_EXCEEDED`. | H§6 | T18 | RUNTIME | L1 |
| RF-05.46 | A newer verified entity revision MUST supersede older values in active context, retrieval, caches and summaries. Unverified model guesses MUST NOT update canonical state. | H§6 | T10 | RUNTIME | L1 |
| RF-05.47 | Cancel intent and pause intent MUST be stored when the command is accepted (`runs.cancel_requested_at` and a pause intent). Final authorization MUST refuse a new dispatch claim while a cancel or pause intent is recorded. No later command MUST clear a recorded cancel intent. | H§5, H§7, D-A20 | T14 | RUNTIME | L2 |
| RF-05.48 | `revoke_capability` MUST be stored as a revocation for that run (`run_capability_revocations`) and checked at final authorization. It MUST NOT change tenant activations or any other run. | H§5, D-A20 | T14, T17 | RUNTIME | L2 |
| RF-05.49 | A plan revision MUST be created at run start and on `replan` and `revise_goal`. Each loop iteration MUST ask Pi for the next step within the current plan revision, through the `plan_next_step` activity (context build, then a ModelGateway call). Proposals, approvals and summaries MUST carry `plan_revision`, and a new plan revision MUST invalidate those bound to the old one. | H§3, H§5, D-A14 | T04, T10, T14 | ARCH | L1 |
| RF-05.50 | `runs.control_revision` MUST change on status, goal, plan, budget and applied command, and MUST be separate from the event `sequence`. Event traffic MUST NOT make a command's `expected_control_revision` stale. | H§5, D-A20 | T14, T20 | RUNTIME | L2 |

## 9. RF-06 Approval

**Purpose.** Give an independent reviewer the exact operation to approve, reject or revoke, and bind the decision to the exact action and its dependencies (H§4 RF-06, H§9).

**Actors.** PRD-U-04 independent reviewer (primary), PRD-U-03 operator (requester, cannot approve own), PRD-U-06 auditor (read).

**Preconditions.** An action in `AWAITING_APPROVAL` with a canonical action hash. The reviewer holds an approver grant, is independent from the requester and can see the exact material fields.

**Main flow.**
1. The reviewer opens the approval (`GET /v1/approvals`, `GET /v1/approvals/{id}`). The view shows exact operation, destination, risk, redacted but reviewable material arguments, resource versions, actor and expiry.
2. The reviewer approves, rejects or revokes with a reason (`POST /v1/approvals/{id}/decision` or `/revoke`) and sends the expected revision.
3. The server commits the decision. The UI shows pending until the commit is confirmed, then applied.
4. At dispatch, authority is rechecked (RF-07). The approval is consumed atomically for one logical action.

**Alternate and edge flows.**
- A change to any bound material field, resource version or dependency invalidates the approval before dispatch. A fresh review is required.
- Approval validity is a function of current dependency versions and expiry even if the invalidation projection has not refreshed.
- Reject and timeout are explicit states. A timeout expires or escalates.
- Two reviewers deciding at once produce exactly one valid transition. The other receives a conflict.
- If a material field cannot be shown safely, the system rejects.
- A hard deny cannot be overridden by an approver.
- A consumed approval is bound to one logical action, not one transport retry. A fresh authorized retry may reuse it only if the exact action, dependencies and approval validity still hold.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Reviewer lacks approver grant, or is the requester | 403 | You cannot approve this action. |
| Approval not visible to caller | 404 | Approval not found. |
| Expected revision is stale or the bound action changed | 409 or 412 | This approval changed. Review the new details before deciding. |
| Approval already decided, expired or revoked | 409 | This approval is no longer pending. |
| Material field cannot be safely reviewed | 422 | This action cannot be approved because its details cannot be shown safely. |
| Decision committed but dispatch blocked on recheck | Action status DENIED | The approval is no longer valid for this action. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-06.01 | The approval view MUST show the exact operation, destination, risk, redacted but reviewable material arguments, resource versions, actor and expiry. | H§4 RF-06 | T09, T27 | FE | L2 |
| RF-06.02 | The system MUST authorize an independent reviewer. | H§4 RF-06, H§9 | T09 | SECENG | L2 |
| RF-06.03 | A reviewer MUST be able to approve, reject or revoke with a reason. Expiry MUST also be supported. | H§4 RF-06 | T09 | RUNTIME | L2 |
| RF-06.04 | The system MUST recheck authority at dispatch. | H§4 RF-06, H§7 | T09 | RUNTIME | L2 |
| RF-06.05 | A change to any bound material field MUST invalidate the approval. | H§4 RF-06, INV-10 | T09, T10 | RUNTIME | L2 |
| RF-06.06 | Reject and timeout MUST be explicit states. Rejected or expired actions MUST NOT dispatch. | H§4 RF-06, H§7 | T09 | RUNTIME | L2 |
| RF-06.07 | Cancellation MUST NOT imply rollback. | H§4 RF-06 | T14 | RUNTIME | L2 |
| RF-06.08 | The UI MUST expose an uncertain outcome and its reconciliation actions. | H§4 RF-06, H§11 | T12, T27 | FE | L2 |
| RF-06.09 | An approval MUST bind to a canonical action hash (deterministic canonical serialization with explicit types), tenant, resource versions and expiry. | H§9, H§7 | T09 | SECENG | L2 |
| RF-06.10 | The system MUST enforce maker/checker separation for consequential demo writes. Self-approval MUST NOT be possible. | H§9 | T09 | SECENG | L2 |
| RF-06.11 | The reviewer MUST see the exact material fields through an authorized view. Redaction MUST NOT hide what is being approved. If a material field cannot be reviewed safely, the system MUST reject. | H§9 | T09, T08 | SECENG | L2 |
| RF-06.12 | Approval statuses MUST be PENDING, APPROVED, REJECTED, REVOKED, EXPIRED and CONSUMED. CONSUMED MUST bind to one logical action. | H§7 | T09 | RUNTIME | L2 |
| RF-06.13 | Approval consumption and revocation MUST be atomic. Concurrent decisions MUST produce one valid transition. | H§9, H§14 T09 | T09 | RUNTIME | L2 |
| RF-06.14 | A fresh authorized retry of the same logical action MAY reuse a consumed approval only if the exact action, dependencies and approval validity still hold. Otherwise new approval MUST be obtained. An approval MUST NOT be consumed for a different action. | H§7 | T09, T12 | RUNTIME | L2 |
| RF-06.15 | A hard deny MUST NOT be overridable by an approver. | H§9 | T09, T07 | SECENG | L2 |
| RF-06.16 | Persisted approval waits MUST release workers. A timeout MUST escalate or expire. | H§7 | T05, T09 | RUNTIME | L2 |
| RF-06.17 | `GET /v1/approvals` and `GET /v1/approvals/{id}` MUST return the scoped inbox and the exact review payload. | H§10 | T09, T27 | RUNTIME | L2 |
| RF-06.18 | `POST /v1/approvals/{id}/decision` and `/revoke` MUST take an expected revision, an approve, reject or revoke decision, a reason and the exact bound action. A stale decision MUST return 409 or 412. | H§10, H§11 | T09, T20 | RUNTIME | L2 |
| RF-06.19 | The client MUST NOT display approval success before the committed backend response. | H§11 | T20 | FE | L2 |
| RF-06.20 | The effective approval state MUST be a function of current dependency versions and expiry, even before the asynchronous invalidation projection refreshes. | H§7 | T09, T10 | RUNTIME | L2 |

## 10. RF-07 Execution

**Purpose.** Dispatch an authorized typed capability with least privilege, verify the result independently, and record a receipt or a reconciliation obligation (H§4 RF-07, H§7).

**Actors.** The executor (system component, not a user). PRD-U-03 operator and PRD-U-04 reviewer observe. PRD-U-05 may attest during reconciliation if authorized.

**Preconditions.** A validated proposal. Policy allows or approval is granted. Valid activation for live mode. Sufficient budget. Current resource revision matches.

**Main flow.**
1. Persist the action intent with a stable logical action ID, canonical payload hash and expected resource state. Write the audit event.
2. Before the transaction, re-read the source revision of every bound resource whose descriptor declares `freshness: source_check`, through its read capability. A changed value bumps the entity revision and invalidates the approval (D-A22). Then, in a short transaction: reload current authorization dependencies, acquire a resource reservation with generation or fencing token, reserve execution budget, consume the approval for this logical action, record the authorized dispatch claim.
3. Outside the transaction, check the claim, authorization epoch and deadline again, then call the adapter with the same logical ID and idempotency key. No DB lock is held during network I/O.
4. Verify independently with the separately approved read capability named by `verification_capability_id` in the write descriptor, using its own read-only credential and never the write adapter's own response (D-A21).
5. Persist the receipt, the audit result and safe evidence. Return sanitized evidence to context.
6. The run completes only when required business outcomes are independently verified. A manual attestation never completes a run (D-A23).

**Alternate and edge flows.**
- Timeout, lost response or crash after dispatch: action is `OUTCOME_UNKNOWN`, run is `NEEDS_RECONCILIATION`. The system reconciles through external idempotency, reference or lookup. See diagram 3.6.
- A crash after the claim but before the request is treated as unknown unless independent evidence exists.
- A non-idempotent write with unknown outcome is never retried automatically. It requires explicit, audited manual reconciliation.
- A retry reuses the logical action ID and idempotency key.
- Revocation before the authorized claim blocks dispatch. After the claim, the operation may complete. Additional actions stop and are reconciled.
- Expired reservation does not release a resource for a competing write while an outstanding effect is unknown. If no trustworthy verification exists, the resource is quarantined.
- If the external system lacks fencing or version support, a weaker guarantee is declared and the write is restricted or disallowed. The system does not promise to prevent outside writers.
- Audit persistence failure blocks the write. Telemetry failure does not.
- A manual attestation resolves the action with `resolution_basis` MANUAL_ATTESTATION. The run can then end at most in FAILED or CANCELLED, or continue planning. It is never COMPLETED (D-A23).

**Failure outcomes.**

| Condition | HTTP or status | Plain-language message |
|---|---|---|
| Reconcile requested without evidence to support success | 422 | Success cannot be recorded without evidence. Use manual attestation, which is recorded separately. |
| Caller not authorized to reconcile | 403 | You cannot reconcile this action. |
| Attester is the run's requester or the action's maker | 403 | You cannot attest an outcome for an action you requested or created. |
| Action not found for caller | 404 | Action not found. |
| Action not in a reconcilable state | 409 | This action cannot be reconciled in its current state. |
| Adapter, model or external system down | 503 on request paths; action FAILED or OUTCOME_UNKNOWN | The external system is unavailable. The outcome is shown as unknown if it could not be verified. |
| Policy, activation, approval, resource version or budget fails the final check | Action DENIED, run DENIED or PLANNING as the contract allows | The action was blocked at the final authorization check. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-07.01 | The system MUST persist the action intent before dispatch, including a stable logical action ID, canonical payload hash and expected resource state. | H§4 RF-07, H§7 | T12 | RUNTIME | L2 |
| RF-07.02 | The system MUST verify current policy, activation, approval and resource revision before dispatch. | H§4 RF-07 | T09, T17 | RUNTIME | L2 |
| RF-07.03 | The system MUST execute a typed capability with least privilege. | H§4 RF-07 | T07, T21 | SECENG | L2 |
| RF-07.04 | The system MUST verify the result independently of the adapter's own claim, through the capability named by `verification_capability_id` with its own read-only credential (D-A21). | H§4 RF-07, H§1 | T03, T12 | RUNTIME | L2 |
| RF-07.05 | The system MUST record a result or a reconciliation-required state. | H§4 RF-07 | T12 | RUNTIME | L2 |
| RF-07.06 | The system MUST return sanitized evidence to context. | H§4 RF-07 | T08, T18 | RUNTIME | L2 |
| RF-07.07 | A run MUST complete only when required business outcomes are verified. Each required outcome MUST have `resolution_basis = VERIFIED`. An outcome resolved by manual attestation does not count (D-A23). | H§4 RF-07 | T03, T12 | RUNTIME | L2 |
| RF-07.08 | Action statuses MUST be PROPOSED, VALIDATED, DENIED, AWAITING_APPROVAL, AUTHORIZED, INTENT_RECORDED, DISPATCHING, OUTCOME_UNKNOWN, VERIFIED_SUCCESS, VERIFIED_NO_EFFECT, FAILED and CANCELLED. Approved, dispatched and verified MUST be distinct. | H§7 | T12, T14 | RUNTIME | L2 |
| RF-07.09 | Final authorization MUST re-evaluate current actor membership, policy, activation fingerprint and epoch, exact arguments, current resource revision, approval expiry and remaining budget, and MUST atomically claim the intent and consume the approval. For every bound resource whose descriptor declares `freshness: source_check`, it MUST first re-read the source revision through the resource's read capability. A changed value bumps the entity revision and invalidates the approval (D-A22). | H§7 | T09, T17 | RUNTIME | L2 |
| RF-07.10 | The dispatch transaction MUST follow three steps: persist intent; short transaction with reservation and fencing token, budget reservation, approval consumption and claim; then an outside-transaction recheck and adapter call with the same logical ID. No DB lock MUST be held during network I/O. | H§7 | T12, T13 | RUNTIME | L2 |
| RF-07.11 | Revocation before the authorized claim MUST block dispatch. After the claim, an in-flight operation MAY complete, and further actions MUST stop and be reconciled. The system MUST NOT claim atomic revocation across the network. | H§7 | T14, T17 | RUNTIME | L2 |
| RF-07.12 | A dispatch with an unknown outcome MUST enter OUTCOME_UNKNOWN or NEEDS_RECONCILIATION. It MUST NOT be reported as success or failure without evidence. | H§7 | T12 | RUNTIME | L2 |
| RF-07.13 | Retries MUST reuse the logical action ID and idempotency key. A retry MUST only occur if safe by the capability contract. | H§7 | T12 | RUNTIME | L2 |
| RF-07.14 | A non-idempotent write with unknown outcome MUST NOT be retried blindly. It MUST require explicit manual reconciliation with audit. | H§7 | T12 | RUNTIME | L2 |
| RF-07.15 | The system MUST distinguish known no effect, verified success, uncertain outcome and definitive failure. | H§7 | T12 | RUNTIME | L2 |
| RF-07.16 | A crash after the claim but before the request MUST be treated as unknown unless independent evidence exists. | H§7 | T12 | RUNTIME | L2 |
| RF-07.17 | An expired reservation MUST NOT release a resource for an unsafe competing write while an outstanding effect is unknown. A Temporal reconciliation workflow (D-A02) MUST determine verified success or no effect before release. If no trustworthy verification exists, the resource MUST be quarantined for authorized resolution. | H§7 | T13 | RUNTIME | L2 |
| RF-07.18 | A stale worker MUST NOT reacquire a superseded claim. If the external system lacks fencing or conditional update, the residual race MUST be documented and the operation restricted or disallowed. | H§7 | T13 | RUNTIME | L2 |
| RF-07.19 | Conflicting writes MUST use per-resource conflict keys and external ETag or version preconditions. Resource ID MUST derive from trusted normalized capability arguments. | H§7 | T13 | RUNTIME | L2 |
| RF-07.20 | Restart recovery MUST re-read an existing receipt and MUST NOT re-dispatch a verified action. | H§7 | T05, T12 | RUNTIME | L2 |
| RF-07.21 | `POST /v1/actions/{id}/reconcile` MUST be an authorized verification or reconciliation command and MUST NOT force success. Manual attestation MUST be recorded separately from a verified receipt with `resolution_basis = MANUAL_ATTESTATION` and MUST NOT lead to COMPLETED (D-A23). | H§10, H§9 | T12, T09 | RUNTIME | L2 |
| RF-07.22 | Compensation MUST be a new authorized action and MUST NOT be implicit rollback. No automatic compensation MUST occur without policy and approval. | H§7 | T14 | RUNTIME | L2 |
| RF-07.23 | The system MUST NOT claim exactly-once. For ticket creation, if the API has no guaranteed unique marker, the idempotent demo ticket service MUST be used for duplicate and recovery proof. A real GitHub adapter MAY be used with conservative unknown handling. | H§7 | T12 | SECENG | L2 |
| RF-07.24 | Each adapter MUST enforce timeout, retry policy, circuit breaker and rate limit. Retry budget MUST count across attempts. Model, read and write activities MUST use separate bounded concurrency pools. | H§7 | T19 | RUNTIME | L2 |
| RF-07.25 | Audit events MUST be persisted before a consequential dispatch and after its result. Audit persistence failure MUST block the write. Telemetry failure MUST NOT. | H§13, H§7 | T22 | RUNTIME | L2 |
| RF-07.26 | Egress to ticket APIs, model provider, telemetry and exports MUST be scanned. A privacy component failure MUST fail closed. | H§9 | T08 | SECENG | L2 |
| RF-07.27 | A reconciliation attempt MUST NOT assert success without evidence. | H§9 | T12 | RUNTIME | L2 |
| RF-07.28 | The attester of a reconciliation MUST NOT be the run's requester or the action's maker. A self-attestation MUST be rejected with 403. | H§9, H§10 | T09, T12 | SECENG | L2 |
| RF-07.29 | Any arithmetic needed to verify a business outcome MUST be done by a built-in `compute.*` capability. The model MUST NOT produce or confirm a monetary result. | H§12, D-A13 | T03, T12 | ARCH | L2 |

## 11. RF-08 Feedback and evaluation

**Purpose.** Capture operator feedback, build versioned evaluation datasets and run offline, adversarial, regression and shadow evaluations that measure actual business results (H§4 RF-08, H§12).

**Actors.** PRD-U-03 operator (feedback), PRD-U-02 workflow owner, PRD-U-06 auditor, an evaluation reviewer (a grant holder, see OI-FRD-05).

**Preconditions.** A dataset with labelled provenance and a version. Predeclared pass criteria. Deterministic graders.

**Main flow.**
1. An operator annotates a plan, an incorrect result or a failure (`POST /v1/feedback`).
2. A reviewer reviews and sanitizes the item (`POST /v1/feedback/{id}/review`). Only reviewed items may enter a dataset.
3. A dataset is versioned (`GET/POST /v1/eval-datasets`).
4. An evaluation run is requested (`POST /v1/eval-runs`, 202). It runs as a Temporal workflow started through the outbox, with offline, adversarial, regression or shadow scope (D-A03).
5. The report (`GET /v1/eval-runs/{id}`) shows measured metrics, case failures, baseline comparison and provenance.

**Alternate and edge flows.**
- Missing required case coverage fails the evaluation.
- Mismatched inputs yield INCONCLUSIVE.
- Replay uses sanitized recorded inputs with a replay marker, never reissues historical writes, and uses no-write credentials.
- LLM judges are optional and never override deterministic business or safety assertions.
- No model is retrained and no production prompt is changed automatically.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Feedback contains unsanitized sensitive data | 422 | The feedback cannot be accepted until it is sanitized. |
| Reviewer lacks grant, or reviews own feedback where separation is required | 403 | You cannot review this item. |
| Dataset or run not visible | 404 | Not found. |
| Dataset version conflict | 409 or 412 | The dataset changed. Reload and retry. |
| Evaluation limit reached | 429 | Evaluation limit reached. Retry after the indicated time. |

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-08.01 | An operator MUST be able to annotate a plan, an incorrect result or a failure. | H§4 RF-08 | T23 | FE | L3 |
| RF-08.02 | Feedback MUST be reviewed and sanitized before inclusion in a versioned evaluation dataset. | H§4 RF-08, H§12 | T23 | QA-SRE | L3 |
| RF-08.03 | The system MUST run offline and shadow evaluations, and the adversarial cases of T07 and T16. | H§4 RF-08, H§12 | T23, T16, T07 | QA-SRE | L1 |
| RF-08.03a | The system MUST also run the full adversarial and regression suites. Together with RF-08.03 this is the full H§4 RF-08 scope. | H§4 RF-08 | T23 | QA-SRE | L3 |
| RF-08.04 | The system MUST compare actual metrics and allow drill-down into failing cases. | H§4 RF-08 | T23, T27 | QA-SRE | L1 |
| RF-08.05 | The system MUST NOT retrain models or mutate production prompts directly. | H§4 RF-08, H§12 | T23 | QA-SRE | L1 |
| RF-08.06 | An evaluation dataset MUST carry labelled provenance, a synthetic or public designation, an immutable version, a train/dev versus holdout split, expected results, adversarial cases and data handling. | H§12 | T23 | QA-SRE | L1 |
| RF-08.07 | Holdout data MUST NOT be injected into context or tuned against repeatedly. Grader and holdout access MUST be protected separately from ordinary run context. | H§12 | T23, T06 | QA-SRE | L1 |
| RF-08.08 | Evaluation MUST use predeclared criteria, fail if required case coverage is missing, and report the denominator and inconclusive results. | H§12 | T23 | QA-SRE | L1 |
| RF-08.09 | The case set MUST include missing, duplicate and malformed files, decimal and currency mismatch, late records, denied scope, injected instructions, model failure, connector timeout, stale values and approval changes. | H§12 | T03, T07, T19, T23 | QA-SRE | L2 |
| RF-08.10 | Metrics MUST include business correctness, task success, tool selection, grounding, safety, context efficiency, reliability, and latency and cost, as defined in EVALUATION_SPEC.md. Unknown cost MUST be shown as unknown. | H§12 | T23, T24 | QA-SRE | L1 |
| RF-08.11 | LLM judges MAY be used for subjective quality with a separate grader prompt and model, human calibration, and judge failures reported as errors. A model judge MUST NOT override deterministic business or safety assertions. | H§12 | T23 | QA-SRE | L3 |
| RF-08.12 | An evaluation report MUST save config, data and grader hashes, metrics and per-case evidence, run start and end, environment and known limitations. | H§12 | T23 | QA-SRE | L1 |
| RF-08.13 | Replay MUST use sanitized recorded inputs with an explicit replay marker. It MUST use no-write credentials and MUST NOT call historical action execution routes. | H§12 | T16, T23 | SECENG | P1 |
| RF-08.14 | Evaluation and validation runs MUST be subject to per-tenant admission limits. | H§9 | T19 | RUNTIME | L1 |
| RF-08.15 | `GET/POST /v1/eval-datasets`, `POST /v1/eval-runs` and `GET /v1/eval-runs/{id}` MUST exist and be tenant scoped. `POST /v1/eval-runs` MUST return 202 and run as a Temporal workflow started through the outbox (D-A03). | H§10 | T23 | RUNTIME | L1 |
| RF-08.16 | `POST /v1/feedback`, `GET /v1/feedback` and `POST /v1/feedback/{id}/review` MUST accept reviewed and sanitized corrections or annotations only. | H§10 | T23 | RUNTIME | L3 |
| RF-08.17 | For P0, the evaluation MUST use deterministic graders plus manual review. A second evaluation framework MUST NOT be required. | H§12 | T23 | QA-SRE | L1 |

## 12. RF-09 Administration

**Purpose.** Manage identities, roles, grants, policies, privacy settings, profiles, retention, quotas, connector versions, secret references, health and audit export, without ever returning a raw secret (H§4 RF-09, H§9, H§10).

**Actors.** PRD-U-05 security administrator (primary), PRD-U-07 platform operator, PRD-U-06 auditor, PRD-U-08 service account.

**Preconditions.** A verified identity from the configured IdP and a permitted workspace.

**Main flow.**
1. Identity: `GET /v1/me` and `GET /v1/workspaces` return the authenticated identity and permitted tenants. Tenant ID is derived from identity plus permitted workspace, never from the request body.
2. Memberships and grants: `GET/POST /v1/memberships`, `PATCH /v1/memberships/{id}` (revoke or role revision), `GET/POST /v1/grants`.
3. Policies: `GET/POST /v1/policies` and `/v1/privacy-policies` create immutable revisions, audit the diff and bump the revocation epoch.
4. Workspace settings: `GET/PATCH /v1/workspace-settings` (quota and retention) with a revision check.
5. Audit and operations: `GET /v1/audit`, `GET /v1/operations`, `POST /v1/audit/exports` (scoped asynchronous export, 202).
6. Artifacts: `GET /v1/artifacts/{id}` authorizes per access.

**Alternate and edge flows.**
- Revoked sessions and grants are enforced before each sensitive read or dispatch.
- Service accounts are scoped and rotatable. There is no shared root token in the frontend.
- Production requires a configured IdP. Demo-only accounts are created externally and never hardcoded.
- Destructive administrative actions require confirmation in the UI.
- Health endpoints expose no secrets. Detailed health is restricted.

**Failure outcomes.**

| Condition | HTTP | Plain-language message |
|---|---|---|
| Missing or expired credential | 401 | You are not signed in or your session expired. |
| Not permitted | 403 | You do not have permission to do this. |
| Resource in another tenant or hidden by policy | scoped 404 (or 403) | Not found. |
| Invalid input | 422 | The request is not valid. Field errors list each problem. |
| Revision conflict | 409 or 412 | This item changed. Reload and retry. |
| Idempotency key conflict | 409 | This request key was already used for a different request. |
| Rate limit | 429 | Too many requests. Retry after the indicated time. |
| Dependency unavailable | 503 | The service is unavailable. |

Error bodies carry a code, a safe message, a request ID, optional field errors and a retryable flag. Stack traces and provider error payloads are never returned.

**Sub-requirements.**

| ID | Requirement (MUST/SHOULD) | Source H§ | Verification (T-ids) | Owner role | Tier |
|---|---|---|---|---|---|
| RF-09.01 | The system MUST support scoped identities, roles, policies, privacy settings, model and prompt profiles, retention, connector versions, secret references, quota, health and audit export. | H§4 RF-09 | T06, T22 | SECENG | L1 |
| RF-09.02 | No UI or API MUST return a raw secret. | H§4 RF-09 | T22, T28 | SECENG | L1 |
| RF-09.03 | All privileged changes MUST be audited. Attempted privileged changes MUST be audited without leaking data. | H§4 RF-09, H§9 | T22 | SECENG | L1 |
| RF-09.04 | Roles MUST be scoped to tenant, resource and action. Roles MUST NOT replace resource checks. There MUST be no shared privileged demo identity. | H§1, H§9 | T06 | SECENG | L1 |
| RF-09.05 | Policy evaluation MUST be deterministic, default deny, and hard deny MUST win over allow or approval. It MUST evaluate membership, action, resource, purpose, capability version, destination, data classification, risk, budgets, activation and approval. | H§9 | T09, T07 | SECENG | L1 |
| RF-09.06 | A policy update MUST create an immutable revision, audit the diff and bump the revocation epoch. A policy MUST NOT be applied automatically from LLM output. | H§9 | T17, T22 | SECENG | L1 |
| RF-09.07 | `GET /v1/me` and `GET /v1/workspaces` MUST return authenticated identity and permitted tenant choices. Tenant IDs MUST be resolved from authenticated identity and permitted workspace. | H§10, H§7 | T06 | RUNTIME | L1 |
| RF-09.08 | `GET/POST /v1/memberships`, `PATCH /v1/memberships/{id}`, `GET/POST /v1/grants` MUST exist and follow the same identity, version, policy, audit and idempotency conventions. | H§10 | T06, T22 | RUNTIME | L1 |
| RF-09.09 | `GET/PATCH /v1/workspace-settings` MUST cover quota and retention and MUST use a revision check. | H§10 | T10, T27 | RUNTIME | L3 |
| RF-09.10 | `GET /v1/audit` MUST return scoped audit events. | H§10 | T22 | RUNTIME | L1 |
| RF-09.10a | `POST /v1/audit/exports` MUST be a scoped asynchronous export and MUST return 202. | H§10 | T22 | RUNTIME | L3 |
| RF-09.11 | `GET/POST /v1/policies` and `/v1/privacy-policies` MUST provide authorized version management with audited changes. | H§10 | T22 | RUNTIME | L1 |
| RF-09.12 | `GET /v1/operations` MUST return scoped measured metrics and health. Unknown MUST be shown as unknown. Context and operations endpoints MUST provide only sanitized projected metadata. | H§10, H§11 | T24, T27 | RUNTIME | L3 |
| RF-09.13 | `GET /health/live` and `GET /health/ready` MUST report process liveness and readiness with no secrets. Liveness checks only the process, and API readiness checks only the application database (D-A10). A restricted detailed health endpoint MUST exist. | H§10 | T26 | RUNTIME | L1 |
| RF-09.14 | `GET /v1/artifacts/{id}` MUST authorize per access and MUST apply safe download and size limits. It MUST NOT leak storage URLs. | H§10, H§13 | T06, T22 | RUNTIME | L1 |
| RF-09.15 | REST endpoints MUST be versioned under `/v1`, with OpenAPI generated from Pydantic, strict schemas, consistent UUID, UTC and currency representation, cursor pagination and limits. | H§10 | T01, T27 | ARCH | L1 |
| RF-09.16 | Errors MUST have `code`, safe `message`, `request_id`, optional field errors and a retryable flag. Stack traces and provider error payloads MUST NOT be returned. | H§10 | T22 | RUNTIME | L1 |
| RF-09.17 | The API MUST return 401, 403 or a scoped 404 as appropriate, to avoid resource discovery. Sanitized error codes only. | H§9 | T06, T22 | SECENG | L1 |
| RF-09.18 | A compare-and-swap conflict MUST return 409 or 412 using If-Match or an explicit expected-revision field. | H§10 | T10 | RUNTIME | L1 |
| RF-09.19 | The UI MUST call the same public application use cases as the SDK. There MUST be no special admin bypass. A generated client MUST be used by the UI. | H§10 | T01, T27 | ARCH | L1 |
| RF-09.20 | OIDC or verified JWT bearer MUST be required for API clients, with issuer, audience, expiration, signature, key rotation and allowed algorithms. Browser access MUST use a same-origin session with CSRF handling for mutations. Production MUST require a configured IdP. For dev and demo the IdP is Dex with static users (separate operator, reviewer and admin accounts). The backend validates ID tokens through JWKS and issues a same-origin HttpOnly session cookie with a CSRF token (D-A08). | H§9 | T22 | SECENG | L1 |
| RF-09.21 | Revoked sessions and grants MUST be enforced before each sensitive read or dispatch. | H§9 | T22, T17 | SECENG | L1 |
| RF-09.22 | Signed completion webhooks MUST NOT be exposed until tested (P1). | H§10 | T22 | ARCH | P1 |
| RF-09.23 | A minimal Python client example MUST be provided for P0 as a breadth item (H§10). If it is not delivered it is disclosed as missing (PRD REL-P0-16). | H§10 | T26 | ARCH | L3 |
| RF-09.24 | Per-tenant and per-user quotas, rate and concurrency limits MUST be enforced. | H§9 | T19, T24 | RUNTIME | L1 |
| RF-09.25 | Tenant data deletion and export MUST be authenticated, audited and separately scheduled. | H§13 | T25 | RUNTIME | L3 |

## 13. Coverage check against the handoff

| Handoff source | Covered by |
|---|---|
| H§4 RF-01..RF-09 | Sections 4 to 12 |
| H§5 steering commands and semantics | RF-05.07 to RF-05.33, RF-05.47 to RF-05.50 |
| H§8 adapter behaviour, lifecycle, health | RF-01.06 to RF-01.27 |
| H§10 API behaviour (202, idempotency, CAS, pagination, errors, SSE) | RF-05.34 to RF-05.42, RF-09.07 to RF-09.22 and per-RF endpoint rows |

Unmapped H§10 endpoints: none. `GET/POST /v1/connectors`, `GET /v1/connectors/{id}`, `POST .../revisions`, `POST .../validate`, `GET /v1/capabilities` are in RF-01. Contracts and profiles are in RF-02. Runs, commands, cancel, events, actions, context, artifacts are in RF-05. Approvals are in RF-06. Reconcile is in RF-07. Evaluation and feedback are in RF-08. Activations are in RF-04. Admin endpoints, audit, operations and artifacts are in RF-09.

## 14. Open issues for review

Blocks = the first release level the issue blocks. The dated decision register is in TASKS.md (D-A16).

| ID | H§ reference | Issue | Blocks |
|---|---|---|---|
| OI-FRD-01 | H§4 RF-01 vs H§1 Users | RF-01 says "authenticated tenant admin" creates connectors. H§1 says the integration engineer onboards tools. Whether the integration engineer holds a connector-administration grant, or a tenant admin acts on their behalf, is not defined. | L3 |
| OI-FRD-02 | H§10 | "conflict -> 409/412" does not say which applies to which case. API_CONTRACTS.md must choose one mapping (for example 412 when If-Match fails, 409 for body-field expected revision). This FRD writes "409 or 412". | L2 |
| OI-FRD-03 | H§8 lifecycle vs H§4 RF-01 | RF-01 says "Capability activation is separate from registration". The lifecycle puts ACTIVE, REVOKED and STALE on the connector. It is not stated whether ACTIVE applies to the connector, to each capability, or to a workflow activation. The transitions out of FAILED and STALE (revalidation) and the meaning of DISCONNECTED versus REGISTERED are also not defined. | L1 |
| OI-FRD-04 | H§10 example, H§11, H§4 RF-03 | `mode` values are not enumerated. H§10 shows `"shadow"`, H§11 says "shadow/live/dry run", H§4 RF-03 says "dry run". It is unclear whether dry run is a separate mode from shadow or a synonym. | L1 |
| OI-FRD-05 | H§4 RF-04, H§12 | "Authorized activator" is not tied to a PRD-U role. It is not said whether the activator may be the workflow owner or must differ from the evidence author. Also the evaluation reviewer role (H§12: "reviewers own expected answers independently of implementation") has no matching H§1 role. | L2 |
| OI-FRD-06 | H§5 vs H§10 | Command names differ. H§5 lists `revise_goal`, `revoke_capability`, `adjust_budget`. H§10 lists "pause/resume/cancel/clarify/revise/replan/revoke/budget". This FRD uses the H§5 names. API_CONTRACTS.md must confirm. | L2 |
| OI-FRD-07 | H§7 state table | The state table gives no trigger for `EXPIRED` other than approval expiry, and no transition for `CREATED` that fails admission or for `QUEUED` receiving a cancel. The table also lists `RETRY_WAIT -> VALIDATING` but does not say whether a pause in RETRY_WAIT goes through PAUSING. | L2 |
| OI-FRD-08 | H§10, H§11 | No endpoint is listed for: selecting the active workspace after `GET /v1/workspaces`; logout; global search for the top bar and command palette; a tenant-wide event stream (SSE is per run only, so live Overview and Approval Inbox must poll); a policy outcome preview (Governance Center); a connector revoke action (Forge Registry says "revoke"); a capability enablement action; a run-step list for graph derivation (only `/actions` is listed). UI must show these as absent or unavailable, or the API must be extended. | L3 |
| OI-FRD-09 | H§10 | Pagination and filtering parameters for runs (status, time, contract), approvals (pending, decided, expired) and audit are not specified. "Filters server-side" appears in H§11. | L3 |
| OI-FRD-10 | H§4 RF-06 vs H§7 | RF-06 says "timeout" is an explicit state. H§7 maps AWAITING_APPROVAL expiry to run status EXPIRED or DENIED, while the approval status is EXPIRED. Whether run status EXPIRED covers only approval expiry, and what "escalate" means in "timeout escalates or expires", is not defined. | L2 |
| OI-FRD-11 | H§7 vs H§5 | H§7 says an approval can be reused after a consumed state by a fresh authorized retry of the same logical action, while H§5 says consumed is bound to one logical action. These are consistent only if "reuse" means the same logical action. Stated here to confirm. | L2 |

### Closed in Round A

| ID | Closed by | Resolution |
|---|---|---|
| OI-FRD-12 | D-A14 | The Planner port is implemented by the `plan_next_step` activity. A plan revision is created at run start and on `replan` and `revise_goal`. Each loop iteration asks Pi for the next step within the current plan revision (RF-05.49). |

## 15. Cross-references

- [README.md](README.md): document map, INV-01..INV-20, UI-M01..UI-M13, SPK-01..SPK-08.
- [PRD.md](PRD.md): PRD-U roles, PRD-G goals, PRD-NG non-goals, REL scope.
- [UI_UX_SPEC.md](UI_UX_SPEC.md): menus that surface each RF.
- API_CONTRACTS.md: API, ERR, PORT (error codes, port signatures, exact 409 vs 412 rule).
- LLD.md: STM, DSP, OBX, REC (state machines, dispatch protocol, outbox, recovery).
- AGENT_HARNESS.md: HAR (proposal contract, budgets, steering).
- CONTEXT_ENGINE.md: CTX (context pipeline, versioned memory).
- SECURITY.md: SEC, THR (permission matrix, policy, privacy).
- EVALUATION_SPEC.md: EVAL (metrics, activation manifest).
- DATA_MODEL.md: DATA.
- TEST_STRATEGY.md: T01..T28.
- ADR.md: ADR-01..ADR-22.
- REQUIREMENTS_TRACEABILITY.md: RF-nn.mm to design, task and test (created after Round A, D-A16).
- TASKS.md: dated checkpoints and decision deadlines (created after Round A, D-A16).

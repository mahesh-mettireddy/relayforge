# RelayForge HLD: components, boundaries, topology and dependency rules

Status: draft for independent review. Derived from H§2 and H§3 of [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md), with state ownership from H§7 and trust boundaries from H§9. Nothing described here has been built or measured.

Conventions: `COMP-nn` IDs are defined here. Other IDs (INV, RF, T, ADR, STM, DATA, API, SEC) are cited, not defined. The 2 Dec 2026 host check is a planning constraint only (see [TRD.md](TRD.md) section 3).

## 1. Component table (COMP)

Trust zones are defined in section 4. "Process" says which container or process runs the component. Where the handoff does not fix placement, the cell says "proposed" and the choice is listed in Open issues.

| ID | Component | Responsibility | Owned state | Inbound ports | Outbound ports | Process / container | Trust zone |
|---|---|---|---|---|---|---|---|
| COMP-01 | Browser console (React SPA) | Renders the 13 menus. Projection of server state. Sends commands. Holds no authority and no secrets | Browser cache only (UI state, TanStack Query cache keyed by tenant, identity and scope) | None (user input) | REST `/v1`, SSE `/v1/runs/{id}/events` over same-origin session | User browser | Z0 |
| COMP-02 | Ingress and TLS reverse proxy | TLS termination, HSTS, frame restrictions, request size and rate limits at the edge, SSE with buffering disabled. Only public listener | None | HTTPS from Z0 | HTTP to COMP-03 on the internal network | `proxy` container (proposed) | Z1 |
| COMP-03 | FastAPI control plane (api) | Authentication, authorization, admission, idempotency, commands, queries, SSE snapshot and replay, static asset serving. Writes commands and outbox rows in one transaction | None of its own. Reads and writes the Run Store | Public REST and SSE (via COMP-02); `/health/live` and `/health/ready` | RunStore, ArtifactStore, AuditSink, PolicyEvaluator, TelemetryPort, IdP (JWKS) | `api` container, backend image | Z2 |
| COMP-04 | Outbox relay | Claims pending outbox rows in short bounded transactions, starts or signals Temporal with a command ID and bounded reference, acknowledges after the workflow service accepts, retries with backoff | Delivery state and lease on outbox rows (in the Run Store) | Run Store outbox table | WorkflowScheduler (to Temporal) | `relay` container, backend image, own entry point (proposed) | Z3 |
| COMP-05 | Reconciler | Periodic bounded pass over orphan runs, stale claims and leases, unapplied commands and outcome-unknown actions; verifies outcomes through adapters before releasing resources | None. Writes reconciliation results to the Run Store | Schedule (timer) | RunStore, WorkflowScheduler, ReadAdapter and WriteAdapter (reconcile) | `reconciler` container, backend image (proposed). May share the relay process (open issue) | Z3 |
| COMP-06 | Temporal server | Durable scheduling, timers, signals, activity dispatch, workflow history. Control-flow authority (INV-02) | Workflow history and task queues (Temporal persistence) | gRPC from COMP-04, COMP-07 and COMP-03 (query) | PostgreSQL (Temporal databases) | `temporal` container(s), pinned official image | Z5 |
| COMP-07 | Python worker (workflows and activities) | Runs deterministic workflow code and activities. Activities call application services. Separate bounded pools for model, read and write activities | None. Application state belongs to the Run Store. Workflow state belongs to Temporal | Temporal task queues | RunStore, Planner, ContextBuilder, PrivacyFilter, ModelGateway client, PolicyEvaluator, ApprovalStore, executor, adapters, ArtifactStore, AuditSink, TelemetryPort | `worker` container, backend image | Z3 |
| COMP-08 | Planner | Turns goal, current facts and permitted capability descriptors into a versioned bounded plan or next step | Plan revisions (Run Store) | Called by COMP-07 | ModelGateway, ContextBuilder, CapabilityRegistry | In COMP-07 process | Z3 |
| COMP-09 | Context engine | Builds the sanitized, token-bounded context envelope with provenance and dependency version vector; handles invalidation | Disposable working context. Cached sanitized material scoped by tenant, identity, permission and version | Called by COMP-08 | RunStore, ArtifactStore, PrivacyFilter, CapabilityRegistry | In COMP-07 process | Z3 |
| COMP-10 | Privacy filter | Classification, minimization, Presidio analysis, deterministic allowlist and DLP. Fails closed. Runs on ingress, before inference, on egress, storage and telemetry | Privacy policy versions (Run Store). Protected pseudonym mappings (Run Store) | Called by COMP-09 and egress paths | Presidio library in process | In COMP-07 process (ADR-06) and API ingress | Z3 |
| COMP-11 | Pi reasoning worker (model gateway) | Accepts only the sanitized context envelope and a permitted model profile. Returns one structured proposal or a typed failure with actual usage. No tool loop, no connector credentials | None | Authenticated typed proposal API from COMP-07 only | One model provider endpoint | `reasoning-worker` container (Node, ADR-03) | Z4 |
| COMP-12 | Policy evaluator | Deterministic default-deny evaluation. Hard deny wins. Returns allow, deny or approval with rule IDs | Policy versions and revocation epoch (Run Store) | Called by COMP-07 and COMP-03 | RunStore (reads) | In COMP-03 and COMP-07 processes (library) | Z2, Z3 |
| COMP-13 | Approval store | Atomic request, decision, expiry, revocation and consumption bound to the exact action hash, resource versions and expiry | Approvals and decisions (Run Store) | Called by COMP-03 (decisions) and COMP-07 (consume) | RunStore | In COMP-03 and COMP-07 processes (library) | Z2, Z3 |
| COMP-14 | Executor | Final authorization, intent persistence, resource reservation and fencing token, dispatch claim, then adapter call outside any DB lock. Never trusts model-supplied actor, tenant, scope or risk | Action intents, attempts and receipts (Run Store) | Called by COMP-07 write activities | CapabilityRegistry, WriteAdapter, AuditSink, RunStore | In COMP-07 process | Z3 |
| COMP-15 | Forge registry and adapters | Capability registry; SQL, file, REST and MCP adapters; discovery, validation, health, read, write and reconcile as separate ports. Secrets resolved just in time | Connector instances and revisions, capability descriptors (Run Store) | Called by COMP-07, COMP-05 and COMP-03 (registry, validation) | Enterprise systems, example services, MCP servers | In COMP-07 process. Optional remote connector worker is P1 | Z3 to Z7 |
| COMP-16 | Verifier | Independent verification and reconciliation of actual state through a separately approved read capability. Does not rely on the connector response or the model | Verification results (Run Store) | Called by COMP-07 | ReadAdapter | In COMP-07 process | Z3 |
| COMP-17 | Run Store (PostgreSQL application database) | Business records, plan, action, approval revisions, intents, receipts, activation, outbox, inbox, audit, run events, UI projection. RLS enforced (INV-03, INV-18) | Authoritative business state | SQL from COMP-03, COMP-04, COMP-05, COMP-07, COMP-18, COMP-20 | None | `postgres` container | Z6 |
| COMP-18 | Artifact store | Bounded artifact bytes with checksum, sensitivity, quota and TTL, behind a replaceable port (ADR-09) | Artifact bytes | ArtifactStore port | PostgreSQL | In COMP-03 and COMP-07 processes. Storage in COMP-17 | Z6 |
| COMP-19 | Event projection and SSE | Builds the per-run event stream and snapshot with a consistent cursor. Rechecks membership and expiry on streams | Run events (Run Store) | COMP-03 | RunStore | In COMP-03 process | Z2 |
| COMP-20 | Evidence engine | Deterministic grading, version-bound reports, activation manifest and revocation | Evaluation datasets, runs, results, activations, dependency versions (Run Store) | Called by COMP-03 and COMP-07 | RunStore, ReadAdapter | In COMP-03 (activation) and COMP-07 (evaluation jobs) | Z2, Z3 |
| COMP-21 | Audit sink | Persists required sanitized business events before consequential dispatch and after its result. Immutable to the application role | `audit_events` (Run Store) | AuditSink port | RunStore | In COMP-03 and COMP-07 | Z6 |
| COMP-22 | Telemetry (OpenTelemetry) | Safe structured spans and counters. Exporter failure cannot alter business truth | Diagnostic telemetry only | TelemetryPort | Optional collector | SDK in each process. Optional `otel-collector` container | Zt |
| COMP-23 | Identity provider (external or self-hosted) | OIDC authentication, key publication. No authorization decisions for resources | Identities | OIDC from COMP-01 flows, JWKS from COMP-03 | None | External, or an optional container (open issue) | Z7 |
| COMP-24 | Example environment (demo profile only) | Isolated ticket service, example database and settlement files. Never in production images | Example data | REST from COMP-15 | None | `example-tickets`, `example-db` containers | Zd |
| COMP-25 | Migration job | One-shot schema migration with the migration role. Runs before API and workers start | None (alters schema) | Started by Compose or CI | PostgreSQL (migration role) | `migrate` one-shot container, backend image | Z6 |
| COMP-26 | Temporal databases | Temporal persistence and visibility databases with separate credentials | Temporal-owned data | SQL from COMP-06 | None | `postgres` container (shared instance or separate, see TRD section 9) | Z6 |
| COMP-27 | Model provider (external) | Inference. Its retention and region terms are deployment due diligence | Provider-side data (outside RelayForge) | HTTPS from COMP-11 | None | External | Z7 |

## 2. Logical architecture (from H§2)

The diagram reproduces the H§2 logical flow. Flows are bidirectional where required. It is logical and not a firewall policy.

```mermaid
flowchart TD
  U["Browser console / customer API"] --> A["FastAPI control plane"]
  A --> O["Transactional outbox"]
  O --> T["Temporal workflow"]
  T --> P["Planner activity"]
  P --> C["Context engine: current state + authorized retrieval + privacy"]
  C --> M["Pi gateway: structured proposal only"]
  M --> V["Strict schema validation + policy + approval"]
  V --> E["Executor: final authorization + intent + dispatch"]
  E --> F["Forge scoped adapters"]
  F --> X["Authorized enterprise systems"]
  F --> R["Independent verification and reconciliation"]
  R --> C
  R --> S["PostgreSQL Run Store and artifacts"]
  V --> S
  A --> S
  S --> O
  S --> UI["SSE snapshot and replay"]
  UI --> U
  S --> Q["Evaluation / evidence / activation"]
  Q --> V
  T -. "sanitized references" .-> H["Temporal history"]
  E -. "sanitized metrics" .-> Z["OpenTelemetry"]
```

Rules from H§2 that the diagram does not show:

- Privacy and authorization apply at ingress, retrieval, before inference, at proposed action dispatch, at output handling, at storage and at telemetry.
- Temporal activities invoke Python application services. The model gateway is a service reachable only by trusted workers.
- Model results flow back to the orchestrator as sanitized references and never directly into a connector (INV-01).
- The independent verifier checks actual state, not the model's assertion.

## 3. Physical topology (single-host Compose)

Single-host Compose gives reproducibility and no high availability (ADR-10, NFR-14 in [SRD.md](SRD.md)). Names are Compose service names. Public exposure is only the proxy. Network names are defined in [DEPLOYMENT.md](DEPLOYMENT.md).

```mermaid
flowchart LR
  subgraph Public["Public side"]
    B["Browser"]
  end
  subgraph Edge["edge network"]
    PX["proxy: TLS, rate limit, SSE no-buffer"]
  end
  subgraph App["app network, internal"]
    API["api: FastAPI + static assets"]
    REL["relay: outbox relay"]
    REC["reconciler"]
    WK["worker: Temporal worker + activities"]
    RW["reasoning-worker: Pi gateway, Node"]
    MIG["migrate: one-shot job"]
  end
  subgraph Data["data network, internal"]
    PG[("postgres: app db")]
    TPG[("postgres: temporal persistence + visibility")]
    TS["temporal server"]
    TUI["temporal ui, not published"]
  end
  subgraph Egress["model egress"]
    EP["egress allowlist proxy, proposed"]
  end
  subgraph Demo["demo network, demo profile only"]
    EX["example-tickets"]
    EDB[("example-db")]
  end
  subgraph Ext["External"]
    IDP["OIDC identity provider"]
    MP["Model provider"]
  end
  B -->|"HTTPS"| PX
  PX --> API
  API --> PG
  REL --> PG
  REL --> TS
  REC --> PG
  REC --> TS
  WK --> TS
  WK --> PG
  WK --> RW
  RW --> EP
  EP --> MP
  TS --> TPG
  TUI --> TS
  MIG --> PG
  MIG --> TPG
  WK --> EX
  EX --> EDB
  API -. "JWKS" .-> IDP
  B -. "OIDC redirect" .-> IDP
```

Notes:

- The Temporal UI and API, PostgreSQL, the Pi gateway, the example services and the collector are never published to the public side (H§2, H§15).
- The `egress allowlist proxy` is a proposal. Compose network isolation alone cannot limit the Pi gateway to one external host. This needs an ADR (Open issues).
- The `postgres` boxes may be one instance with separate databases and roles (option C in [TRD.md](TRD.md) section 9) or separate instances.
- Production HA topology (redundant ingress, API, worker, model gateway, Temporal multi-node, HA PostgreSQL, failover drills) is LATER (H§2).

## 4. Trust boundaries

Zones follow H§9 trust boundaries: browser and public API, tenant data partition, Python trusted runtime, isolated model worker, model provider, remote connectors, Temporal service, database and artifact storage, telemetry and export.

| Zone | Contents | Trust |
|---|---|---|
| Z0 | Browser, customer API client | Untrusted. Every request authenticated and authorized |
| Z1 | Ingress proxy | Edge control. No business logic |
| Z2 | FastAPI control plane | Trusted code, internet-facing through Z1. Tenant resolved from identity, never from the request body |
| Z3 | Python worker, relay, reconciler, adapters | Trusted runtime. Holds connector credentials by reference, resolved just in time |
| Z4 | Pi reasoning worker | Isolated. No database, Temporal, connector or arbitrary URL access. Only the configured model endpoint |
| Z5 | Temporal server | Internal. A namespace is not tenant authorization |
| Z6 | PostgreSQL databases and artifacts | Tenant partition by RLS. Separate roles per service |
| Z7 | Model provider, IdP, enterprise systems, MCP servers | External. Their outputs are untrusted data even when approved |
| Zd | Example environment | Isolated demo network. Synthetic data only |
| Zt | Telemetry | Diagnostic. No PII, no authority |

```mermaid
flowchart TB
  subgraph Z0["Z0 untrusted: browser, API clients"]
    B["Browser"]
  end
  subgraph Z1["Z1 edge"]
    PX["Proxy"]
  end
  subgraph Z2["Z2 control plane"]
    API["FastAPI"]
  end
  subgraph Z3["Z3 trusted runtime"]
    WK["Worker, relay, reconciler"]
    AD["Forge adapters"]
  end
  subgraph Z4["Z4 isolated model worker"]
    RW["Pi gateway"]
  end
  subgraph Z5["Z5 orchestration"]
    TS["Temporal"]
  end
  subgraph Z6["Z6 data"]
    PG[("App DB with RLS")]
    TDB[("Temporal DBs")]
  end
  subgraph Z7["Z7 external, untrusted outputs"]
    MP["Model provider"]
    ES["Enterprise systems, MCP servers"]
    IDP["IdP"]
  end
  B -->|"TLS + session or bearer"| PX
  PX -->|"B1 authenticated"| API
  API -->|"B2 scoped DB role"| PG
  WK -->|"B3 service credential + allowlist"| RW
  RW -->|"B4 only configured endpoint"| MP
  WK -->|"B5 scoped credential per adapter"| AD
  AD -->|"B6 fixed destinations"| ES
  WK -->|"B7 service identity"| TS
  TS -->|"B8 separate DB credentials"| TDB
  API -.->|"B9 JWKS"| IDP
```

Boundary requirements (all from H§9 unless noted):

| Boundary | Requirement |
|---|---|
| B1 | Identity verified (issuer, audience, expiry, signature, algorithm). CSRF for browser mutations. Restricted CORS |
| B2 | Application role is not owner and has no BYPASSRLS. RLS forced. Tenant set per transaction |
| B3 | A private network is not authentication. Mutually authenticated or scoped service credentials and network allowlists. Input validated against schema and size |
| B4 | Egress limited to the model endpoint. Needs an enforcement mechanism (open issue) |
| B5 | Worker and adapter credentials are independent of the API identity. Secrets resolved server-side just in time |
| B6 | Fixed host, path and method templates. SSRF controls. No model-chosen destinations |
| B7 | Restricted internal network and service identity. Production mTLS and auth as appropriate |
| B8 | Separate credentials and databases from the application database |
| B9 | Key rotation honored |

## 5. Module dependency graph

Allowed import direction (H§3): domain <- application <- infrastructure, forge, api, worker. A composition root wires infrastructure to ports. An arrow reads "may import".

```mermaid
flowchart LR
  subgraph Core["No framework imports"]
    D["domain"]
    APP["application: use cases and ports"]
  end
  INF["infrastructure: db, temporal, oidc, artifact, telemetry"]
  FG["forge: SQL, files, REST, MCP"]
  API["api: routes, auth, SSE"]
  WRK["worker: Temporal definitions and activities"]
  CR["composition root"]
  APP --> D
  INF --> APP
  INF --> D
  FG --> APP
  FG --> D
  API --> APP
  API --> D
  WRK --> APP
  WRK --> D
  CR --> API
  CR --> WRK
  CR --> INF
  CR --> FG
  CR --> APP
```

Forbidden: any arrow not drawn. In particular domain imports nothing but the Python standard library and itself. application imports only domain. infrastructure, forge, api and worker do not import each other. `api` and `worker` reach infrastructure and forge only through ports injected by the composition root.

Placement of the composition root (H§3 puts "composition" under `api/`; the worker also needs one) is an open issue. The contract list below treats it as a module that is allowed to import everything and that nothing imports.

Note on Pydantic: H§3 says domain is pure Python and forbids FastAPI, Temporal, SQLAlchemy and SDK imports. It does not mention Pydantic. See Open issues.

### 5.1 import-linter contract list

Each contract has a name (not an ID), a type of rule, and the test that verifies it. They are checked in CI and by a hook (T01). The contracts are specifications; the configuration file does not exist yet.

| Contract name | Rule | Purpose | Test |
|---|---|---|---|
| domain-is-pure | `relayforge.domain` MUST NOT import `fastapi`, `starlette`, `temporalio`, `sqlalchemy`, `alembic`, `presidio_*`, `spacy`, `httpx`, any telemetry SDK, any model or MCP SDK, nor any other `relayforge` package | Pure entities and invariants (H§3, T01) | T01 |
| application-depends-on-domain-only | `relayforge.application` MUST NOT import the same frameworks, nor `infrastructure`, `forge`, `api` or `worker` | Use cases depend on ports only | T01 |
| layers | Layered contract: `api` and `worker` and `infrastructure` and `forge` above `application` above `domain`. Lower layers never import upper layers | Enforce direction | T01 |
| siblings-are-independent | `infrastructure`, `forge`, `api` and `worker` MUST be independent of each other (no imports between them) | Adapter substitution without core edits | T01 |
| forge-adapters-are-isolated | Each `forge` adapter package (SQL, files, REST, MCP) MUST NOT import another adapter package | Adapters independently replaceable, least privilege | T01 |
| api-does-not-import-worker-logic | Covered by siblings-are-independent. `api` MUST NOT import Temporal workflow or activity modules | The API starts work through the outbox only | T01, T15 |
| workflow-code-is-deterministic-imports | Temporal workflow modules MUST NOT import `infrastructure`, `forge`, database or HTTP modules. They import only domain, application ports and the SDK's workflow module | Determinism (H§7) | T01, T05 |
| production-does-not-import-tests | No module under `src/relayforge` MAY import `tests`, `examples` or `evals` | INV-20, T02 | T01, T02 |
| no-fake-adapters-in-src | No package under `src/relayforge` MAY contain a fake or sample-data adapter | INV-20 | T02 |
| composition-root-only | Only the composition root imports concrete infrastructure and forge classes to bind ports | Dependency inversion | T01 |
| reasoning-worker-boundary | The Node `reasoning-worker` is a separate build. It MUST NOT depend on database, Temporal or connector packages (checked by dependency-list test in the Node project rather than import-linter) | ADR-03, H§9 | T04, T07 |

Contract tests (behavioural substitutability of adapters per port) complement import-linter (H§3). Both are required.

## 6. Repository layout (H§3)

```text
relayforge/
  README.md LICENSE THIRD_PARTY_NOTICES.md .env.example .gitignore
  .kiro/steering/ .kiro/specs/ .kiro/hooks/       # actual Kiro-generated evidence
  .github/workflows/
  backend/
    src/relayforge/domain/                       # Run, Plan, Step, Action, Approval, Contract
    src/relayforge/application/                  # use cases, ports, command handlers
    src/relayforge/infrastructure/               # db, temporal, oidc, artifact, telemetry
    src/relayforge/forge/                        # SQL, files, REST, MCP implementations
    src/relayforge/api/                          # FastAPI routes, auth, SSE, composition
    src/relayforge/worker/                       # Temporal definitions and activities
    migrations/ pyproject.toml uv.lock
  reasoning-worker/                             # Pi SDK, typed proposal API, no enterprise tools
  frontend/                                     # UI, generated API types, components
  examples/financial-reconciliation/            # separate app, baseline, generated data
  examples/customer-onboarding/                  # optional second example, P1
  tests/{unit,architecture,contract,integration,e2e,security,chaos,performance,fixtures}/
  evals/{datasets,graders,holdout,reports}/
  deploy/{compose,profiles,runbooks}/
  docs/                                         # derived PRD/FRD/SRD/HLD/LLD/ADR and guides
```

Additions required by this documentation set that H§3 does not list: `spikes/` and `docs/evidence/` (TRD), and `docs/reviews/` (README). See Open issues.

Layout rules from H§3: a single approved monorepo, reproducible dependency locks, independent service builds; production image build contexts exclude tests, eval datasets and examples, and CI scans image contents (T02); dev, test and example environments use distinct credentials, database names and networks; no `if demo: return sample` in production code; tests inject fakes through ports only in test code; missing real config fails explicitly (INV-20).

## 7. End-to-end request walkthrough

This is the learning-handoff walkthrough from H§16: React to FastAPI to outbox to Temporal to context to Pi to policy to approval to adapter to verifier to run store to SSE. It shows one write step that needs approval. Reads and denials are variations. Names are component names, not method names.

```mermaid
sequenceDiagram
  autonumber
  participant UI as React console
  participant API as FastAPI api
  participant DB as Run Store PostgreSQL
  participant REL as Outbox relay
  participant TMP as Temporal
  participant WK as Python worker
  participant CTX as Context engine and privacy
  participant PI as Pi reasoning worker
  participant POL as Policy evaluator
  participant APR as Approval store
  participant EXE as Executor
  participant ADP as Forge adapter
  participant EXT as Enterprise system
  participant VER as Verifier
  participant SSE as SSE projection

  UI->>API: POST /v1/runs with idempotency key
  API->>DB: one transaction: run CREATED, run event, outbox row
  API-->>UI: 202 run ID and status link after durable commit
  UI->>SSE: GET /v1/runs/ID/events (snapshot, then replay after last_sequence)
  REL->>DB: claim pending outbox row (short transaction)
  REL->>TMP: start workflow, ID derived from tenant and run, command ID
  REL->>DB: acknowledge after Temporal accepts
  TMP->>WK: workflow task and planner activity
  WK->>DB: load contract, state, QUEUED to PLANNING
  WK->>CTX: build context with budget, provenance, version vector
  CTX->>DB: current facts and authorized artifacts
  CTX->>CTX: classify, minimize, Presidio and allowlist, fail closed
  WK->>PI: sanitized envelope and model profile, reserve budget first
  PI-->>WK: structured proposal or typed failure with actual usage
  WK->>WK: strict schema validation against current step
  WK->>POL: evaluate actor, capability, exact action, versions
  POL-->>WK: allow, deny or approval required with rule IDs
  alt approval required
    WK->>APR: create approval bound to action hash, versions, expiry
    WK->>DB: AWAITING_APPROVAL, event, audit
    Note over WK,TMP: worker released while waiting
    UI->>API: POST /v1/approvals/ID/decision
    API->>APR: atomic decision, independent reviewer check
    API->>DB: decision, command, outbox row
    REL->>TMP: signal with command ID and reference
  end
  WK->>EXE: final authorization immediately before dispatch
  EXE->>DB: persist intent, reserve resource, consume approval, claim dispatch, audit before write
  EXE->>ADP: dispatch with stable logical action ID and idempotency key
  ADP->>EXT: scoped request
  EXT-->>ADP: response, timeout or no response
  ADP-->>EXE: result or unknown outcome
  EXE->>DB: receipt, audit after result
  WK->>VER: verify actual state through separate read capability
  VER->>EXT: authorized read
  VER-->>WK: verified success, no effect or discrepancy
  WK->>DB: transition VERIFYING, event, projection
  DB-->>SSE: committed events in sequence
  SSE-->>UI: events with Last-Event-ID, heartbeats, resnapshot on gap
```

Failure points on the path, with the required behaviour:

| Step | Failure | Required behaviour | Test |
|---|---|---|---|
| 2 | DB commit fails | No run ID returned. Client retries with the same idempotency key | T11 |
| 5 | Relay crashes after send, before acknowledge | Redelivery is deduplicated by command ID | T15 |
| 12 | Model failure, malformed or oversize output | Typed failure, bounded repair or denial, no execution of free text | T04, T19 |
| 17 | Approval altered, expired, revoked or self-reviewed | Rejected. One valid transition under concurrency | T09 |
| 21 | Crash after dispatch claim, before request | Treated as unknown. Reconciled, never blindly retried | T12 |
| 24 | Response lost or timeout | OUTCOME_UNKNOWN, reconcile by lookup | T12 |
| any | Worker killed | Temporal resumes the workflow. Existing receipt is re-read, a verified action is not re-dispatched | T05 |
| any | Audit persistence fails | Write blocked | T22 |
| any | Telemetry exporter down | No change in business outcome | T22 |
| SSE | Disconnect, duplicate, gap | Replay by `Last-Event-ID`, resnapshot on gap | T20 |

## 8. State ownership (H§7: single owner per state)

| State | Single owner | Not an owner |
|---|---|---|
| Durable scheduling, control flow, recovery, timers, signals | Temporal (COMP-06) | Run Store, process memory |
| Workflow history (opaque IDs, sanitized bounded results) | Temporal | Raw prompts, PII, files, credentials, full results never go here |
| Business records, plan, action and approval revisions | Run Store (COMP-17) | Browser, Temporal |
| Execution intents, receipts | Run Store | Adapter logs |
| Activation and dependency versions | Run Store | Evaluation report alone |
| Commands and outbox, inbox and applied command sequence | Run Store | Temporal signal payload (carries references only) |
| UI projection and run events | Run Store (projection) | Browser cache, OTel stream |
| Artifact bytes | Artifact store (COMP-18, in PostgreSQL for the first release) | Temporal, logs |
| Audit evidence | Run Store `audit_events` via AuditSink | Logs, traces |
| Diagnostic telemetry | OpenTelemetry (COMP-22) | Business decisions |
| Secrets | Deployment secret store (referenced by ID) | Database values, logs, model context, browser |
| Client display state | Browser (cache only) | Authority |
| Resource conflict reservations | Run Store | Process memory |
| Dedupe of commands | Durable inbox in Run Store | In-memory sets |

## 9. Failure domains

Single-host Compose has one host failure domain for everything. The table lists what each failure affects and the expected degraded behaviour. "Expected behaviour" is a requirement to be tested, not an observed result.

| Failure domain | Affects | Expected behaviour | Recovery | Test |
|---|---|---|---|---|
| Host or Docker VM | Everything on a single host | Total outage. No HA claim (NFR-14) | Restart, restore from backup, reconcile intents before resume (DEP-RB-03) | T25 |
| Out-of-memory kill of one container | That component | Others continue. Restart policy restarts it. Memory limits set per container | Restart, check logs, adjust limits | T26, SPK-08 |
| Ingress proxy | Public access | Internal components continue. No new browser sessions | Restart proxy | T26 |
| API (COMP-03) | Admission, SSE, approvals | Running workflows continue in Temporal. New runs and decisions wait | Restart. Clients retry with idempotency keys | T05, T11 |
| Outbox relay (COMP-04) | Delivery of new commands | Commands accumulate durably in the outbox. Delivery lag is visible | Restart. Reconciler finds stale claims | T15 |
| Reconciler (COMP-05) | Orphan and unknown-outcome recovery | Backlog grows. Alert on age | Restart | T15 |
| Python worker (COMP-07) | Workflow progress | Workflows pause. No state lost. Resume on restart | Restart, version drain for upgrades | T05 |
| Temporal server (COMP-06) | All orchestration | No progress, no new starts. Outbox holds commands. Run Store reads still work | Restart, then reconcile | T05, T15, T25 |
| Temporal database (COMP-26) | Orchestration history | Temporal unavailable | Restore. Reconcile application DB against Temporal after restore | T25 |
| Run Store (COMP-17) | Admission, all business state | API returns 503. Workers fail activities and retry. No fabricated success | Restore from backup or restart | T19, T25 |
| Pi reasoning worker (COMP-11) | Planning and proposals | Model pool errors. Runs wait or fail explicitly with a typed failure. Reads and writes already authorized are not affected | Restart | T19 |
| Model provider (COMP-27) | Inference | Circuit breaker opens. Explicit failure or pause. No fallback model unless an equivalent activated profile exists | Wait, owner decision | T19 |
| Connector or enterprise system | One capability | Adapter timeout and circuit breaker. Unknown outcomes reconciled | Fix connector, reconcile | T12, T19 |
| IdP | New logins and key refresh | Existing sessions follow expiry rules. Sensitive checks fail closed | Restore IdP | T22 |
| Telemetry collector | Traces and metrics only | Business outcomes unchanged. Degraded-telemetry signal | Restart | T22 |
| Audit write path | Consequential writes | Writes blocked (INV-19) | Restore database path | T22 |
| Demo example environment (Zd) | Demo only | Demo connectors unavailable. Production unaffected | Reset (DEP-RB-02) | T26 |
| Tenant quota exhaustion | One tenant | That tenant gets 429. Others unaffected | Quota change | T19 |

## 10. Open issues for review

1. Process placement of the outbox relay and the reconciler is not specified in H§2 or H§7. This HLD proposes separate containers from the backend image (COMP-04, COMP-05). They could share one container. Needs an ADR or LLD decision.
2. H§3 places "composition" under `api/`. The worker needs its own wiring. Where the composition roots live (one shared module or one per process) is not defined.
3. H§3 says domain contains "no FastAPI, Temporal, SQLAlchemy, SDK imports" but does not mention Pydantic. This HLD forbids web, DB, Temporal and SDK imports in domain, and leaves Pydantic undecided. Need a decision (domain as plain dataclasses is the stricter reading).
4. H§2 uses three names for one component: Pi gateway, Pi model gateway, internal Node reasoning worker. This HLD uses "Pi reasoning worker (model gateway)".
5. H§9 requires the Pi gateway to reach only its model endpoint. Plain Compose networks cannot express a per-host egress allowlist. A forward proxy or firewall rule is proposed. Needs an ADR.
6. H§9 requires authenticated internal service requests. The mechanism (mutual TLS or scoped tokens) is not chosen. Needs SECURITY and ADR decision. Compose private networks do not satisfy it by themselves.
7. H§2 says "FastAPI replicas serving static assets". On single-host Compose, replicas do not give availability. Whether FastAPI or the proxy serves static files is not decided here beyond the H§2 reading.
8. H§3 layout lacks `spikes/` and `docs/evidence/`. Added by TRD.
9. COMP-23 identity provider: H§9 requires a configured IdP in production and distinct demo accounts but does not say which software provides them.
10. Component COMP-15 shows adapters in the worker process. H§1 lists an independent network connector worker as P1. The process boundary for remote connectors is therefore LATER.
11. H§2 says Temporal "persistence and visibility databases" are separately credentialed. Whether they share a PostgreSQL instance with the application database is a footprint decision (TRD option C).

## 11. Cross-references

- [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md): H§2 (logical and physical architecture), H§3 (domain, ports, layout), H§5, H§7 (state ownership, dispatch), H§9 (trust boundaries), H§16 (walkthrough).
- [README.md](README.md): INV-01..INV-20.
- [SRD.md](SRD.md): NFR-14, NFR-22..40, OBS-01..24.
- [TRD.md](TRD.md): stack, SPK-01..SPK-08, RAM estimate and options.
- [DEPLOYMENT.md](DEPLOYMENT.md): networks, profiles, runbooks.
- [LLD.md](LLD.md): state machines, dispatch protocol, outbox and reconciler.
- [DATA_MODEL.md](DATA_MODEL.md): tables, roles, RLS.
- [API_CONTRACTS.md](API_CONTRACTS.md): ports and endpoints.
- [AGENT_HARNESS.md](AGENT_HARNESS.md): proposal contract.
- [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md): context pipeline.
- [SECURITY.md](SECURITY.md): threat model and isolation.
- [TEST_STRATEGY.md](TEST_STRATEGY.md): T01, T02, T05, T09, T11, T12, T15, T19, T20, T22, T25.
- [ADR.md](ADR.md): ADR-01..ADR-12.

# RelayForge HLD: components, boundaries, topology and dependency rules

Status: draft for independent review, corrected after Round A. Derived from H§2 and H§3 of [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md), with state ownership from H§7 and trust boundaries from H§9. Round A decisions D-A01..D-A23 ([reviews/round-A/RESOLUTION.md](reviews/round-A/RESOLUTION.md)) are applied here. Nothing described here has been built or measured.

Conventions: `COMP-nn` IDs are defined here. Other IDs (INV, RF, T, ADR, STM, DATA, API, SEC) are cited, not defined. The 2 Dec 2026 host check is a planning constraint only (see [TRD.md](TRD.md) section 3). Compose service names are written in `code`. The Pi gateway is the Compose service `gateway`, built from the `reasoning-worker/` directory of H§3.

## 1. Component table (COMP)

Trust zones are defined in section 4. "Process" says which container or process runs the component. Where the handoff does not fix placement, the cell says "proposed" or names the decision that fixed it.

| ID | Component | Responsibility | Owned state | Inbound ports | Outbound ports | Process / container | Trust zone |
|---|---|---|---|---|---|---|---|
| COMP-01 | Browser console (React SPA) | Renders the 13 menus. Projection of server state. Sends commands. Holds no authority and no secrets | Browser cache only (UI state, TanStack Query cache keyed by tenant, identity and scope) | None (user input) | REST `/v1`, SSE `/v1/runs/{id}/events` over same-origin session | User browser | Z0 |
| COMP-02 | Ingress and TLS reverse proxy | Caddy (D-A09, ADR-20). TLS termination, HSTS, CSP and frame restrictions, request size and rate limits at the edge, SSE with buffering disabled. Routes the OIDC provider path in the demo profile. Only public listener | None | HTTPS from Z0 | HTTP to COMP-03 and, in the demo profile, to COMP-23 on the internal `app` network | `caddy` container | Z1 |
| COMP-03 | FastAPI control plane (api) | Authentication, authorization, admission, idempotency, commands, queries, SSE snapshot and replay, static asset serving. Writes commands and outbox rows in one transaction. Reads run status only from the Run Store projection. Never runs adapters, connector validation, Presidio or model calls, holds no connector credentials and never calls Temporal (D-A03, ADR-17). Applies only deterministic schema, size, classification and allowlist checks at ingress, with no NLP model | None of its own. Reads and writes the Run Store | Public REST and SSE (via COMP-02); `/health/live` and `/health/ready` | RunStore, ArtifactStore, AuditSink, PolicyEvaluator, TelemetryPort, IdP (JWKS) | `api` container, backend image, entry point `relayforge.entrypoints.api` | Z2 |
| COMP-04 | Outbox relay | Delivery mechanism only (D-A02). Claims pending outbox rows in short bounded transactions, starts or signals Temporal with a command ID and bounded reference, records delivery, retries with backoff. An already-started workflow counts as delivered (D-A18). Never calls adapters and never runs timers that change business state. Its database role reads only `outbox` and a security-barrier view of `commands` id and status (D-A17) | Delivery state and lease on outbox rows (in the Run Store) | Run Store outbox table | WorkflowScheduler (to Temporal) | `relay` container, backend image, entry point `relayforge.entrypoints.relay` | Z3 |
| COMP-05 | Reconciliation workflows | `ReconciliationWorkflow` and a Temporal Schedule for the periodic bounded sweep over orphan runs, stale claims and leases, unapplied commands and outcome-unknown actions (D-A02, ADR-17). Activities verify outcomes through the independent read capability before any reservation is released. Approval expiry is owned by the workflow timer. The sweep only detects and reports expiries that were missed. There is no separate reconciler container | Reconciliation results (Run Store) | Temporal Schedule and workflow signals | RunStore, Verifier (COMP-16) through ReadAdapter | Workflow and activities in the COMP-07 process (queues `rf-workflow` and `rf-read`) | Z3 |
| COMP-06 | Temporal server | Durable scheduling, timers, signals, activity dispatch, workflow history. Control-flow authority (INV-02). Reachable only on the internal `control` network, by COMP-04 and COMP-07 only (D-A09) | Workflow history and task queues (Temporal persistence) | gRPC from COMP-04 and COMP-07 | PostgreSQL (Temporal databases) | `temporal` container, pinned `temporalio/server` image. No Temporal UI by default (D-A06) | Z5 |
| COMP-07 | Python worker (workflows and activities) | One Python process hosting separate Temporal workers for task queues `rf-workflow`, `rf-model`, `rf-read`, `rf-write` and `rf-privacy`, each with its own concurrency limit (D-A06). Runs deterministic workflow code and activities. Activities call application services. Also runs connector validation, shadow and evaluation runs, and reconciliation, all started through the outbox (D-A03). Presidio and the spaCy model are loaded in this process only. Resolves connector secrets just in time | None. Application state belongs to the Run Store. Workflow state belongs to Temporal | Temporal task queues | RunStore, Planner, ContextBuilder, PrivacyFilter, ModelGateway client, PolicyEvaluator, ApprovalStore, executor, adapters, SecretResolver, ArtifactStore, AuditSink, TelemetryPort | `worker` container, backend image, entry point `relayforge.entrypoints.worker` | Z3 |
| COMP-08 | Planner | Implemented by the `plan_next_step` activity (D-A14). Builds context and calls the ModelGateway. The single owner of plan revisions: a revision is created at run start and on `replan` or `revise_goal`, and each loop iteration asks Pi for the next step within the current revision. Approvals, summaries and proposals carry `plan_revision`, and a new revision invalidates them | Plan revisions (Run Store) | Called by COMP-07 | ModelGateway, ContextBuilder, CapabilityRegistry | In COMP-07 process (queue `rf-model`) | Z3 |
| COMP-09 | Context engine | Builds the sanitized, token-bounded context envelope with provenance and dependency version vector; handles invalidation | Disposable working context. Cached sanitized material scoped by tenant, identity, permission and version | Called by COMP-08 | RunStore, ArtifactStore, PrivacyFilter, CapabilityRegistry | In COMP-07 process | Z3 |
| COMP-10 | Privacy filter | Classification, minimization, Presidio analysis, deterministic allowlist and DLP. Fails closed, including when the configured spaCy model is absent at startup (D-A05, ADR-18). Presidio runs only in the worker. Runs before inference, on egress, storage and telemetry paths. API ingress uses only the deterministic checks of COMP-03 | Privacy policy versions (Run Store). Protected pseudonym mappings (Run Store) | Called by COMP-09 and egress paths | Presidio library in process | In COMP-07 process (queue `rf-privacy`, ADR-06) | Z3 |
| COMP-11 | Pi gateway (model gateway) | Accepts only the sanitized context envelope and a permitted model profile. Returns one structured proposal or a typed failure with actual usage. No tool loop, no connector credentials. Joins only internal networks and reaches the provider only through the egress proxy COMP-30 (`HTTPS_PROXY`, D-A01). Verifies a short-lived HS256 service token (audience `pi-gateway`, 60 s expiry, operation claim, D-A09). Stays live without a provider key and reports `model_available=false` (D-A10) | None | Authenticated typed proposal API from COMP-07 only | COMP-30 (egress proxy) | `gateway` container (Node, ADR-03) | Z4 |
| COMP-12 | Policy evaluator | Deterministic default-deny evaluation. Hard deny wins. Returns allow, deny or approval with rule IDs | Policy versions and revocation epoch (Run Store) | Called by COMP-07 and COMP-03 | RunStore (reads) | In COMP-03 and COMP-07 processes (library) | Z2, Z3 |
| COMP-13 | Approval store | Atomic request, decision, expiry, revocation and consumption bound to the exact action hash, resource versions and expiry | Approvals and decisions (Run Store) | Called by COMP-03 (decisions) and COMP-07 (consume) | RunStore | In COMP-03 and COMP-07 processes (library) | Z2, Z3 |
| COMP-14 | Executor | Final authorization, intent persistence, resource reservation and fencing token, dispatch claim, then adapter call outside any DB lock. Never trusts model-supplied actor, tenant, scope or risk. The write capability is not registered in any deployment until the L2 gate tests are VERIFIED (D-A15) | Action intents, attempts and receipts (Run Store) | Called by COMP-07 write activities (queue `rf-write`) | CapabilityRegistry, WriteAdapter, SecretResolver (write secret reference), AuditSink, RunStore | In COMP-07 process | Z3 |
| COMP-15 | Forge registry and adapters | Capability registry; SQL, file, REST and MCP adapters; discovery, validation, health, read, write and reconcile as separate ports. Secrets resolved just in time through the SecretResolver port. Connector revisions carry separate `read_secret_ref` and `write_secret_ref`, and shadow, evaluation and validation runs resolve only the read reference (D-A11). The API may read and write registry records (descriptors and revisions) but never loads adapters | Connector instances and revisions, capability descriptors (Run Store) | Called by COMP-07 only. Validation is a Temporal-scheduled job on the worker (D-A03) | Enterprise systems, example services, MCP servers, SecretResolver | In COMP-07 process only (`forge` is not imported by `api`). Optional remote connector worker is P1 | Z3 to Z7 |
| COMP-16 | Verifier | Independent verification and reconciliation of actual state through a separately approved read capability declared in the write capability descriptor (`verification_capability_id`, D-A21). Does not rely on the connector response or the model | Verification results (Run Store) | Called by COMP-07 and COMP-05 | ReadAdapter | In COMP-07 process | Z3 |
| COMP-17 | Run Store (PostgreSQL application database) | Business records, plan, action, approval revisions, intents, receipts, activation, outbox, inbox, audit, run events, UI projection. RLS enforced (INV-03, INV-18) | Authoritative business state | SQL from COMP-03, COMP-04 (outbox only), COMP-07, COMP-18, COMP-20 | None | `postgres` container, database `relayforge` | Z6 |
| COMP-18 | Artifact store | Bounded artifact bytes with checksum, sensitivity, quota and TTL, behind a replaceable port (ADR-09) | Artifact bytes | ArtifactStore port | PostgreSQL | In COMP-03 and COMP-07 processes. Storage in COMP-17 | Z6 (stored data), hosted by Z2 and Z3 processes |
| COMP-19 | Event projection and SSE | Builds the per-run event stream and snapshot with a consistent cursor. Tails `run_events` by polling with an optional LISTEN/NOTIFY hint (API-S-04), with one shared poller per API process fanning out to streams, and counts those connections in the pool budget ([DEPLOYMENT.md](DEPLOYMENT.md) section 4.3). Rechecks membership and expiry on streams | Run events (Run Store) | COMP-03 | RunStore | In COMP-03 process | Z2 |
| COMP-20 | Evidence engine | Deterministic grading, version-bound reports, activation manifest and revocation | Evaluation datasets, runs, results, activations, dependency versions (Run Store) | Called by COMP-03 (activation, database only) and COMP-07 (evaluation, shadow runs and source reads) | RunStore. ReadAdapter only from the COMP-07 side | In COMP-03 (activation) and COMP-07 (evaluation and shadow workflows) | Z2, Z3 |
| COMP-21 | Audit sink | Persists required sanitized business events before consequential dispatch and after its result. Immutable to the application role | `audit_events` (Run Store) | AuditSink port | RunStore | In COMP-03 and COMP-07 processes (library) | Z2, Z3 (stored data in Z6) |
| COMP-22 | Telemetry (OpenTelemetry) | Safe structured spans and counters. Exporter failure cannot alter business truth | Diagnostic telemetry only | TelemetryPort | Optional collector | SDK in each process. Optional `otel-collector` container | Zt |
| COMP-23 | Identity provider | OIDC authentication, key publication. No authorization decisions for resources. Dev and demo: Dex with static users whose bcrypt hashes come from an env-provided config file created by an admin script, reached through COMP-02 (D-A08, ADR-19). Production: any configured OIDC provider | Identities | OIDC from COMP-01 flows, JWKS from COMP-03 | None | `dex` container (dev and demo). External in production | Zd (Dex in demo), Z7 (external) |
| COMP-24 | Example environment (demo profile only) | Isolated ticket service, separate example PostgreSQL, settlement files and the baseline script under `examples/financial-reconciliation/baseline/`. Never in production images | Example data | REST from COMP-15, SQL from COMP-15 (read-only role) | None | `example-tickets`, `example-postgres` containers | Zd |
| COMP-25 | Migration job | One-shot schema migration with the application migration role. Runs before API and workers start. It has no Temporal database credentials | None (alters schema) | Started by Compose or CI | PostgreSQL (migration role, database `relayforge`) | `migrate` one-shot container, backend image, entry point `relayforge.entrypoints.migrate` | Z6 |
| COMP-26 | Temporal databases | Temporal persistence and visibility databases (`temporal`, `temporal_visibility`) with their own roles and credentials | Temporal-owned data | SQL from COMP-06 and COMP-29 | None | `postgres` container, same instance as COMP-17 (D-A06), separate databases and roles | Z6 |
| COMP-27 | Model provider (external) | Inference. Its retention and region terms are deployment due diligence | Provider-side data (outside RelayForge) | HTTPS from COMP-30 only | None | External | Z7 |
| COMP-28 | Example MCP server (demo and test only) | Official MCP Python SDK server with one read-only tool (for example a reference-rate lookup), over streamable HTTP. P0 status of MCP stays conditional on SPK-05 (D-A12). In production, MCP servers are external endpoints reached through the connector egress control | Example data only | Streamable HTTP from COMP-15 | None | `example-mcp` container on the `demo` network | Zd |
| COMP-29 | Temporal schema job | One-shot job from `temporalio/admin-tools` with its own Temporal-schema credentials. `temporal` starts only after it exits 0 (D-A06) | None (alters Temporal schema) | Started by Compose or CI | PostgreSQL (`temporal` and `temporal_visibility` databases) | `temporal-schema` one-shot container | Z6 |
| COMP-30 | Egress proxy | Squid forward proxy. Hostname allowlist of the configured model endpoint, CONNECT only to port 443, everything else denied. The only member of the non-internal `model-egress` network (D-A01, ADR-16) | None | HTTPS proxy requests from COMP-11 | COMP-27 | `egress-proxy` container | Z1 (egress edge) |
| COMP-31 | Deterministic compute | Built-in, generic `compute.*` capability family. For P0 `compute.match_records`: keyed join, exact decimal comparison with declared tolerance and currency check, unmatched, missing and duplicate counts. Lives in production code, is example-agnostic and is configured by the contract. The model never does arithmetic (D-A13, ADR-21) | None | Called by COMP-07 read-and-compute activities | RunStore, ReadAdapter results | In COMP-07 process | Z3 |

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
- Only the outbox relay (COMP-04) starts or signals workflows from the database side. The API writes the outbox row and never calls Temporal (D-A03).

## 3. Physical topology (single-host Compose)

Single-host Compose gives reproducibility and no high availability (ADR-10, NFR-14 in [SRD.md](SRD.md)). Names are Compose service names. Public exposure is only `caddy`. Network names and the full membership table are in [DEPLOYMENT.md](DEPLOYMENT.md) section 2. This is the constrained topology of D-A06 (ADR-15, Accepted).

```mermaid
flowchart LR
  subgraph Public["Public side"]
    B["Browser"]
  end
  subgraph Edge["edge network"]
    PX["caddy: TLS, rate limit, SSE no-buffer"]
  end
  subgraph App["app network, internal"]
    API["api: FastAPI + static assets"]
    DEX["dex: OIDC, dev and demo"]
  end
  subgraph Ctl["control network, internal"]
    TS["temporal: temporalio/server"]
    REL["relay: outbox delivery only"]
    WK["worker: 5 task queues, Presidio, adapters"]
  end
  subgraph Data["data network, internal"]
    PG[("postgres 16: relayforge, temporal, temporal_visibility")]
    MIG["migrate: one-shot"]
    TSC["temporal-schema: one-shot"]
  end
  subgraph MInt["model-internal network, internal"]
    RW["gateway: Pi gateway, Node"]
    EP["egress-proxy: Squid allowlist"]
  end
  subgraph MEg["model-egress network, only egress-proxy joins"]
    EPX["egress-proxy outbound leg"]
  end
  subgraph Demo["demo network, internal, demo profile only"]
    EX["example-tickets"]
    EDB[("example-postgres")]
    EMCP["example-mcp"]
  end
  subgraph Ext["External"]
    IDP["OIDC provider (production)"]
    MP["Model provider"]
  end
  B -->|"HTTPS"| PX
  PX --> API
  PX -->|"OIDC path, demo"| DEX
  API --> PG
  API -. "JWKS" .-> DEX
  REL --> PG
  REL --> TS
  WK --> TS
  WK --> PG
  WK -->|"service token"| RW
  RW -->|"HTTPS_PROXY"| EP
  EP --- EPX
  EPX --> MP
  TS --> PG
  TSC --> PG
  MIG --> PG
  WK --> EX
  WK --> EMCP
  EX --> EDB
  WK --> EDB
  B -. "OIDC redirect via caddy" .-> PX
  API -. "production JWKS, open issue" .-> IDP
```

Notes:

- The API has no edge to Temporal and no edge to adapters. Only `relay` and `worker` connect to Temporal, and only on the internal `control` network (D-A09). There is no reconciler container: reconciliation and the periodic sweep run as Temporal workflows on `worker` (D-A02).
- `gateway`, `worker`, `relay`, `api` and `postgres` never join a network with external connectivity. `egress-proxy` is the only member of `model-egress` (D-A01). The gateway reaches the provider through `HTTPS_PROXY`, and a direct route does not exist.
- The Temporal frontend, PostgreSQL, the gateway, the example services and the collector are never published to the public side (H§2, H§15). There is no Temporal UI by default.
- `temporal-schema` is a one-shot job with its own credentials. `migrate` has no Temporal database credentials (A1-11).
- One PostgreSQL 16 instance holds three databases with separate roles (D-A06). The example database is a separate container on `demo` and is never attached to `data`.
- Production allowlisting for connector destinations and for the IdP JWKS fetch is not decided by D-A01 and is an open issue (section 10).
- Production HA topology (redundant ingress, API, worker, model gateway, Temporal multi-node, HA PostgreSQL, failover drills) is LATER (H§2).

## 4. Trust boundaries

Zones follow H§9 trust boundaries: browser and public API, tenant data partition, Python trusted runtime, isolated model worker, model provider, remote connectors, Temporal service, database and artifact storage, telemetry and export.

| Zone | Contents | Trust |
|---|---|---|
| Z0 | Browser, customer API client | Untrusted. Every request authenticated and authorized |
| Z1 | Ingress proxy, egress proxy | Edge control. No business logic |
| Z2 | FastAPI control plane | Trusted code, internet-facing through Z1. Tenant resolved from identity, never from the request body. No adapters, no connector credentials, no Temporal client |
| Z3 | Python worker, relay, adapters | Trusted runtime. Holds connector credentials by reference, resolved just in time in the worker only. Reconciliation workflows run in the worker |
| Z4 | Pi gateway | Isolated. No database, Temporal, connector or arbitrary URL access. Internal networks only. Only the configured model endpoint, through the egress proxy |
| Z5 | Temporal server | Internal, `control` network only. A namespace is not tenant authorization |
| Z6 | PostgreSQL databases and artifacts | Tenant partition by RLS. Separate roles per service |
| Z7 | Model provider, production IdP, enterprise systems, MCP servers | External. Their outputs are untrusted data even when approved |
| Zd | Example environment, demo Dex | Isolated demo network. Synthetic data only |
| Zt | Telemetry | Diagnostic. No PII, no authority |

```mermaid
flowchart TB
  subgraph Z0["Z0 untrusted: browser, API clients"]
    B["Browser"]
  end
  subgraph Z1["Z1 edge"]
    PX["Caddy"]
    EP["Egress proxy"]
  end
  subgraph Z2["Z2 control plane"]
    API["FastAPI"]
  end
  subgraph Z3["Z3 trusted runtime"]
    WK["Worker, relay"]
    AD["Forge adapters (worker only)"]
  end
  subgraph Z4["Z4 isolated model gateway"]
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
    IDP["Production IdP"]
  end
  B -->|"TLS + session or bearer"| PX
  PX -->|"B1 authenticated"| API
  API -->|"B2 scoped DB role"| PG
  WK -->|"B3 service token + allowlist"| RW
  RW -->|"B4 proxy, one host"| EP
  EP -->|"B4 only configured endpoint"| MP
  WK -->|"B5 scoped credential per adapter"| AD
  AD -->|"B6 fixed destinations"| ES
  WK -->|"B7 internal control network"| TS
  TS -->|"B8 separate DB credentials"| TDB
  API -.->|"B9 JWKS"| IDP
```

Boundary requirements (all from H§9 unless noted):

| Boundary | Requirement |
|---|---|
| B1 | Identity verified (issuer, audience, expiry, signature, algorithm allowlist) through JWKS. Backend issues a same-origin HttpOnly session cookie with a CSRF token. CSRF for browser mutations. Restricted CORS (D-A08) |
| B2 | Application role is not owner and has no BYPASSRLS. RLS forced. Tenant set per transaction |
| B3 | A private network is not authentication. The worker calls the gateway with a short-lived HS256 token signed with a per-deployment secret (audience `pi-gateway`, 60 s expiry, operation claim). A request without a valid token gets 401. Input validated against schema and size (D-A09, ADR-20) |
| B4 | Gateway, workers and databases never join a non-internal network. The egress proxy (Squid) is the only member of `model-egress`. It allows only the configured model endpoint, CONNECT only to port 443. The gateway uses `HTTPS_PROXY` (D-A01, ADR-16). Test: connections from the gateway to a public IP or a non-provider host fail (T07, T21) |
| B5 | Worker and adapter credentials are independent of the API identity. Secrets resolved server-side just in time in the worker, through the SecretResolver port (D-A11) |
| B6 | Fixed host, path and method templates. SSRF controls. No model-chosen destinations |
| B7 | Temporal in dev and demo is reachable only on the internal `control` network, by the worker and relay only. Production mTLS is documented, not claimed (D-A09) |
| B8 | Separate credentials and databases from the application database |
| B9 | Key rotation honored |

## 5. Module dependency graph

Allowed import direction (D-A04, which departs from the H§3 comment that places composition under `api/`): `entrypoints` above (`api`, `worker`) above (`infrastructure`, `forge`) above `application` above `domain`. One entry-point package per process (`relayforge.entrypoints.api`, `.worker`, `.relay`, `.migrate`) is the only code allowed to import across layers and to bind concrete infrastructure and forge classes to ports. Nothing imports `entrypoints`. An arrow reads "may import".

```mermaid
flowchart LR
  subgraph Core["No framework imports"]
    D["domain"]
    APP["application: use cases and ports"]
  end
  INF["infrastructure: db, temporal, oidc, artifact, telemetry, secrets"]
  FG["forge: SQL, files, REST, MCP"]
  API["api: routes, auth, SSE"]
  WRK["worker: Temporal definitions and activities"]
  EP["entrypoints: api, worker, relay, migrate"]
  APP --> D
  INF --> APP
  INF --> D
  FG --> APP
  FG --> D
  API --> APP
  API --> D
  WRK --> APP
  WRK --> D
  EP --> API
  EP --> WRK
  EP --> INF
  EP --> FG
  EP --> APP
```

Forbidden: any arrow not drawn. `domain` imports only the Python standard library and itself (plain dataclasses and typing). `application` imports `domain`, the standard library, `pydantic` and `typing_extensions` only, because strict Pydantic validation of proposals (ADR-02, ADR-03) lives there. `infrastructure` and `forge` do not import each other except that `forge` MUST NOT import `infrastructure.db`. `api` and `worker` do not import each other. `api` and `worker` reach infrastructure and forge only through ports injected by their entry point. The relay and migration use cases live in `application`, and the Temporal client adapter lives in `infrastructure`.

### 5.1 import-linter contract list

Each contract has a name (not an ID), a type of rule, and the test that verifies it. They are checked in CI and by a hook (T01). The contracts are specifications; the configuration file does not exist yet. Expressed as one `layers` contract (`entrypoints` > `api | worker` > `infrastructure | forge` > `application` > `domain`) plus independence and forbidden contracts.

| Contract name | Rule | Purpose | Test |
|---|---|---|---|
| domain-is-pure | `relayforge.domain` MUST NOT import anything except the Python standard library and itself (no `pydantic`, `fastapi`, `starlette`, `temporalio`, `sqlalchemy`, `alembic`, `presidio_*`, `spacy`, `httpx`, any telemetry SDK, any model or MCP SDK, nor any other `relayforge` package) | Pure entities and invariants (H§3, T01) | T01 |
| application-allowlist | `relayforge.application` MAY import `domain`, the standard library, `pydantic` and `typing_extensions` only. It MUST NOT import `infrastructure`, `forge`, `api`, `worker` or `entrypoints` | Use cases depend on ports only | T01 |
| layers | One layered contract: `entrypoints` above `api` and `worker` above `infrastructure` and `forge` above `application` above `domain`. Lower layers never import upper layers | Enforce direction | T01 |
| api-and-worker-use-ports | `relayforge.api` and `relayforge.worker` MUST NOT import `relayforge.infrastructure` or `relayforge.forge`. Only `relayforge.entrypoints` composes them (V1-02) | Enforces the port rule stated above. The `layers` contract alone permits any upper layer to import a lower one | T01 |
| siblings-are-independent | `api` and `worker` MUST be independent of each other. `infrastructure` and `forge` MUST be independent of each other | Adapter substitution without core edits | T01 |
| forge-does-not-import-db | `relayforge.forge` MUST NOT import `relayforge.infrastructure.db` | Adapters reach the Run Store only through ports | T01 |
| forge-adapters-are-isolated | Each `forge` adapter package (SQL, files, REST, MCP) MUST NOT import another adapter package | Adapters independently replaceable, least privilege | T01 |
| api-has-no-adapters-or-temporal | `relayforge.api` and `relayforge.entrypoints.api` MUST NOT import `relayforge.forge`, the Temporal client or workflow and activity modules, `presidio_*`, `spacy` or any model SDK. `relayforge.entrypoints.relay` MUST NOT import `relayforge.forge` | The API starts work through the outbox only and holds no connector credentials (D-A03) | T01, T15, T21 |
| workflow-code-is-deterministic-imports | Temporal workflow modules MUST NOT import `infrastructure`, `forge`, database or HTTP modules. They import only domain, application ports and the SDK's workflow module | Determinism (H§7) | T01, T05 |
| production-does-not-import-tests | No module under `src/relayforge` MAY import `tests`, `examples` or `evals` | INV-20, T02 | T01, T02 |
| no-fake-adapters-in-src | No package under `src/relayforge` MAY contain a fake or sample-data adapter | INV-20 | T02 |
| entrypoints-only-compose | Only the `entrypoints` package imports concrete infrastructure and forge classes to bind ports. Nothing imports `entrypoints` | Dependency inversion | T01 |
| reasoning-worker-boundary | The Node `reasoning-worker` build (Compose service `gateway`) is separate. It MUST NOT depend on database, Temporal or connector packages (checked by dependency-list test in the Node project rather than import-linter) | ADR-03, H§9 | T04, T07 |

An additional executable check (T02) confirms that `presidio_analyzer` and `spacy` are not importable from the API image's dependency set.

Contract tests (behavioural substitutability of adapters per port) complement import-linter (H§3). Both are required.

## 6. Repository layout (H§3)

```text
relayforge/
  README.md LICENSE THIRD_PARTY_NOTICES.md .env.example .gitignore .gitattributes
  .kiro/steering/ .kiro/specs/ .kiro/hooks/       # actual Kiro-generated evidence
  .github/workflows/
  backend/
    src/relayforge/domain/                       # Run, Plan, Step, Action, Approval, Contract
    src/relayforge/application/                  # use cases, ports, command handlers, relay and migrate use cases
    src/relayforge/infrastructure/               # db, temporal client, oidc, artifact, telemetry, secrets
    src/relayforge/forge/                        # SQL, files, REST, MCP implementations
    src/relayforge/api/                          # FastAPI routes, auth, SSE
    src/relayforge/worker/                       # Temporal definitions and activities
    src/relayforge/entrypoints/                  # api, worker, relay, migrate: the only composition code (D-A04)
    migrations/ pyproject.toml uv.lock
  reasoning-worker/                             # Pi SDK, typed proposal API, no enterprise tools (Compose service gateway)
  frontend/                                     # UI, generated API types, components
  examples/financial-reconciliation/            # separate app, baseline/ script, example MCP server, generated data
  examples/customer-onboarding/                  # optional second example, P1
  tests/{unit,architecture,contract,integration,e2e,security,chaos,performance,fixtures}/
  evals/{datasets,graders,holdout,reports}/
  deploy/{compose,profiles,runbooks}/
  docs/                                         # derived PRD/FRD/SRD/HLD/LLD/ADR and guides
```

Additions required by this documentation set that H§3 does not list: `spikes/` and `docs/evidence/` (TRD), `docs/reviews/` (README), the `entrypoints/` package (D-A04) and `.gitattributes` (TRD-17). See Open issues.

Layout rules from H§3: a single approved monorepo, reproducible dependency locks, independent service builds; production image build contexts exclude tests, eval datasets and examples, and CI scans image contents (T02); dev, test and example environments use distinct credentials, database names and networks; no `if demo: return sample` in production code; tests inject fakes through ports only in test code; missing real config fails explicitly (INV-20).

## 7. End-to-end request walkthrough

This is the learning-handoff walkthrough from H§16: React to FastAPI to outbox to Temporal to context to Pi to policy to approval to adapter to verifier to run store to SSE. It shows one write step that needs approval. Names are component names, not method names. A read-and-compute variation follows in section 7.1.

```mermaid
sequenceDiagram
  autonumber
  participant UI as React console
  participant API as FastAPI api
  participant DB as Run Store PostgreSQL
  participant REL as Outbox relay
  participant TMP as Temporal
  participant WK as Python worker
  participant CTX as Planner, context engine and privacy
  participant PI as Pi gateway
  participant POL as Policy evaluator
  participant APR as Approval store
  participant EXE as Executor
  participant ADP as Forge adapter
  participant EXT as Enterprise system
  participant VER as Verifier
  participant SSE as SSE projection

  UI->>API: POST /v1/runs with idempotency key
  API->>DB: one transaction: run CREATED then QUEUED, run event, outbox row
  API-->>UI: 202 run ID and status link after durable commit
  UI->>SSE: GET /v1/runs/ID/events (snapshot, then replay after last_sequence)
  REL->>DB: claim pending outbox row (short transaction)
  REL->>TMP: start workflow, ID derived from tenant and run, command ID, already-started counts as delivered
  REL->>DB: record delivery after Temporal accepts
  TMP->>WK: workflow task and plan_next_step activity
  WK->>DB: load contract, state, QUEUED to PLANNING
  WK->>CTX: plan_next_step: build context with budget, provenance, version vector
  CTX->>DB: current facts and authorized artifacts
  CTX->>CTX: classify, minimize, Presidio and allowlist, fail closed
  WK->>PI: sanitized envelope, model profile and service token, reserve budget first
  PI-->>WK: structured proposal or typed failure (MODEL_UNAVAILABLE without a key) with actual usage
  WK->>WK: strict schema validation against current step
  WK->>POL: evaluate actor, capability, exact action, versions
  POL-->>WK: allow, deny or approval required with rule IDs
  alt approval required
    WK->>APR: create approval bound to action hash, versions, plan revision, expiry
    WK->>DB: AWAITING_APPROVAL, event, audit
    Note over WK,TMP: worker released while waiting
    UI->>API: POST /v1/approvals/ID/decision
    API->>APR: atomic decision, independent reviewer check
    API->>DB: decision, command, outbox row
    REL->>TMP: signal "commands pending" with watermark, command rows stay in the database
    WK->>DB: apply_commands activity applies pending commands in sequence order at a safe boundary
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

The transition CREATED to QUEUED belongs to the admission commit (H§7 table), so the worker starts from QUEUED. The owning transition rows are in LLD STM.

Failure points on the path, with the required behaviour. The step is named, because arrow numbers change when the diagram changes:

| Step | Failure | Required behaviour | Test |
|---|---|---|---|
| Admission commit | DB commit fails | No run ID returned. Client retries with the same idempotency key | T11 |
| Relay start or signal | Relay crashes after send, before recording delivery | Redelivery is deduplicated by command ID | T15 |
| Model call | Model failure, malformed or oversize output, or no provider key | Typed failure (`MODEL_UNAVAILABLE` when no key), bounded repair or denial, no execution of free text, no fake output | T04, T19 |
| Approval decision | Approval altered, expired, revoked or self-reviewed | Rejected. One valid transition under concurrency | T09 |
| Dispatch claim | Crash after dispatch claim, before request | Treated as unknown. Reconciled, never blindly retried | T12 |
| Adapter response | Response lost or timeout | OUTCOME_UNKNOWN, reconcile by lookup | T12 |
| any | Worker killed | Temporal resumes the workflow. Existing receipt is re-read, a verified action is not re-dispatched | T05 |
| any | Audit persistence fails | Write blocked | T22 |
| any | Telemetry exporter down | No change in business outcome | T22 |
| SSE | Disconnect, duplicate, gap | Replay by `Last-Event-ID`, resnapshot on gap | T20 |

### 7.1 Read-and-compute variation (shadow run)

The shadow path reads the baseline and the candidate inputs, computes the unmatched set deterministically, and uses Pi only to explain it. The baseline is the customer's existing process. In the example it is a script under `examples/financial-reconciliation/baseline/` whose output file is read through the file adapter (D-A13, ADR-21).

```mermaid
sequenceDiagram
  autonumber
  participant WK as Python worker
  participant ADP as Forge read adapters
  participant EXT as File and SQL sources
  participant CMP as compute.match_records
  participant DB as Run Store
  participant PI as Pi gateway
  WK->>ADP: read settlement file, operational records, baseline output file (read secret reference only)
  ADP->>EXT: bounded reads
  EXT-->>ADP: rows
  ADP-->>WK: bounded results with source revisions
  WK->>CMP: keyed join, exact decimal comparison, tolerance, currency check
  CMP-->>WK: unmatched, missing and duplicate sets and counts
  WK->>DB: store result, compare with baseline output, event
  WK->>PI: sanitized summary of the set, for explanation and next-step proposal only
  PI-->>WK: structured proposal
```

No inference span lies between the reads and the comparison.

## 8. State ownership (H§7: single owner per state)

| State | Single owner | Not an owner |
|---|---|---|
| Durable scheduling, control flow, recovery, timers, signals (including reconciliation and the periodic sweep) | Temporal (COMP-06) | Run Store, process memory, the relay, any periodic process outside Temporal |
| Workflow history (opaque IDs, sanitized bounded results) | Temporal | Raw prompts, PII, files, credentials, full results never go here |
| Business records, action and approval revisions | Run Store (COMP-17) | Browser, Temporal |
| Plan revisions | Run Store, written only by the Planner (COMP-08) | Any other component, the model |
| Execution intents, receipts | Run Store | Adapter logs |
| Activation and dependency versions | Run Store | Evaluation report alone |
| Commands and outbox, inbox and applied command sequence | Run Store. The Temporal signal carries only "commands pending" and a watermark | Temporal signal payload |
| UI projection and run events | Run Store (projection) | Browser cache, OTel stream |
| Artifact bytes | Artifact store (COMP-18, in PostgreSQL for the first release) | Temporal, logs |
| Audit evidence | Run Store `audit_events` via AuditSink | Logs, traces |
| Diagnostic telemetry | OpenTelemetry (COMP-22) | Business decisions |
| Secrets | Deployment secret store, resolved through the SecretResolver port (file-backed `secretref://<name>` in dev and demo, D-A11) | Database values, logs, model context, browser |
| Client display state | Browser (cache only) | Authority |
| Resource conflict reservations | Run Store | Process memory |
| Dedupe of commands | Durable inbox in Run Store | In-memory sets |

## 9. Failure domains

Single-host Compose has one host failure domain for everything. The table lists what each failure affects and the expected degraded behaviour. "Expected behaviour" is a requirement to be tested, not an observed result.

| Failure domain | Affects | Expected behaviour | Recovery | Test |
|---|---|---|---|---|
| Host or Docker VM | Everything on a single host | Total outage. No HA claim (NFR-14) | Restart, restore from backup, reconcile intents before resume (DEP-RB-03) | T25 |
| Out-of-memory kill of one container | That component | Others continue. Restart policy restarts it. Memory limits set per container against the Docker VM allocation | Restart, check logs, adjust limits | T26, SPK-08 |
| Ingress proxy | Public access | Internal components continue. No new browser sessions | Restart proxy | T26 |
| API (COMP-03) | Admission, SSE, approvals | Running workflows continue in Temporal. New runs and decisions wait | Restart. Clients retry with idempotency keys | T05, T11 |
| Outbox relay (COMP-04) | Delivery of new commands | Commands accumulate durably in the outbox. Delivery lag is visible | Restart. The reconciliation sweep finds stale claims | T15 |
| Reconciliation workflows (COMP-05, on the worker) | Orphan and unknown-outcome recovery | Backlog grows. Alert on age. A late Schedule run is visible in the Operations view | Restart the worker | T15 |
| Python worker (COMP-07) | Workflow progress, validation, shadow and evaluation runs, reconciliation | Workflows pause. No state lost. Resume on restart. API readiness is unaffected | Restart, version drain for upgrades | T05 |
| Temporal server (COMP-06) | All orchestration | No progress, no new starts. Outbox holds commands. Run Store reads still work and API readiness stays OK (D-A10). The API holds no Temporal client (COMP-03), so the visible signal is outbox delivery lag in the Operations view, owned by the relay (V1-06) | Restart, then reconcile | T05, T15, T25 |
| Temporal database (COMP-26) | Orchestration history | Temporal unavailable | Restore. Reconcile application DB against Temporal after restore | T25 |
| Run Store (COMP-17) | Admission, all business state | API readiness fails and the API returns 503. Workers fail activities and retry. No fabricated success | Restore from backup or restart | T19, T25 |
| Pi gateway (COMP-11) | Planning and proposals | Model pool errors. Runs wait or fail explicitly with a typed failure. Worker readiness does not depend on the gateway (D-A10). Reads and writes already authorized are not affected | Restart | T19 |
| Missing provider key | Planning and proposals | Gateway stays live with `model_available=false`. Model activities fail with `MODEL_UNAVAILABLE`. Deterministic steps still run. No fake output | Owner configures the key | T19, T26 |
| Egress proxy (COMP-30) | Model calls | Model calls fail with a typed failure. Nothing else changes. The gateway has no direct route | Restart | T19, T21 |
| Model provider (COMP-27) | Inference | Circuit breaker opens. Explicit failure or pause. No fallback model unless an equivalent activated profile exists | Wait, owner decision | T19 |
| Connector or enterprise system | One capability | Adapter timeout and circuit breaker. Unknown outcomes reconciled | Fix connector, reconcile | T12, T19 |
| IdP (COMP-23) | New logins and key refresh | Existing sessions follow expiry rules. Sensitive checks fail closed | Restore IdP | T22 |
| Telemetry collector | Traces and metrics only | Business outcomes unchanged. Degraded-telemetry signal | Restart | T22 |
| Audit write path | Consequential writes | Writes blocked (INV-19) | Restore database path | T22 |
| Demo example environment (Zd) | Demo only | Demo connectors unavailable. Production unaffected | Reset (DEP-RB-02) | T26 |
| Tenant quota exhaustion | One tenant | That tenant gets 429. Others unaffected | Quota change | T19 |

## 10. Open issues for review

Closed in Round A (kept for traceability):

- Process placement of the outbox relay and the reconciler: closed by D-A02 (ADR-17). Relay is delivery only. Reconciliation runs as Temporal workflows on the worker. There is no reconciler container.
- Where the composition roots live: closed by D-A04. One `entrypoints` package with one module per process.
- Pydantic in `domain`: closed by A1-04. `domain` imports only the standard library. `application` may import `pydantic` and `typing_extensions`.
- Egress allowlisting for the Pi gateway: closed by D-A01 (ADR-16).
- Internal service authentication mechanism: closed by D-A09 (ADR-20).
- Static asset serving: closed by A1-21. FastAPI serves them from the api image.
- Identity provider software: closed by D-A08 (ADR-19) for dev and demo.
- Process boundary and database sharing for Temporal: closed by D-A06 (ADR-15). One PostgreSQL instance, three databases, separate roles.

Open:

1. H§2 uses three names for one component: Pi gateway, Pi model gateway, internal Node reasoning worker. This HLD uses "Pi gateway" and the Compose service `gateway`, built from `reasoning-worker/`. The handoff should state one name.
2. H§3 layout lacks `spikes/` and `docs/evidence/`. Added by TRD.
3. COMP-15 shows adapters in the worker process. H§1 lists an independent network connector worker as P1. The process boundary for remote connectors is therefore LATER.
4. Production allowlisting for connector destinations and for the IdP JWKS fetch is not decided by D-A01, which covers the model path only (A1-01 item 3). Needs an ADR before a production profile is claimed. In dev and demo, connector destinations and the IdP are on internal networks.
5. The Docker VM memory limit (about 3.9 GB by default) may need an owner decision to raise (A1-06, escalated). D-A06 is designed to fit without it, and the phase-0 SPK-08 partial run decides.
6. No model provider key exists on the planning host (A3-04, A1-10). Escalated to the owner. The documents show `MODEL_UNAVAILABLE`, not a mock.

## 11. Alternatives considered

The HLD adds no alternative that the handoff or ADR.md did not weigh. Where the handoff gives no rejected option, ADR.md says so and this section does not invent one. The structural choices made in this document, and where each comparison is recorded:

| Choice in this HLD | Decision | Compared options and reasons |
|---|---|---|
| Egress control for the gateway | D-A01 | [ADR.md](ADR.md) ADR-16 |
| Relay and reconciliation placement (no reconciler container, Temporal workflows) | D-A02, D-A03 | ADR-17. ADR-04 already rejects a custom scheduler |
| Presidio model installation | D-A05 | ADR-18 |
| Constrained topology, one worker process with five task queues | D-A06 | ADR-15 (Accepted) |
| Demo identity provider and session model | D-A08 | ADR-19 |
| Service authentication, Temporal access and reverse proxy | D-A09 | ADR-20 |
| Deterministic compute capability family | D-A13 | ADR-21 |
| Release ladder inside P0 | D-A15 | ADR-22 |
| Composition placement and layers | D-A04 | Recorded in section 5 of this document. H§3 placed composition under `api/`, which cannot satisfy the sibling-independence contract with several process entry points |
| Health and readiness decoupling | D-A10 | Recorded in [DEPLOYMENT.md](DEPLOYMENT.md) section 5 |
| Example MCP server placement | D-A12 | Recorded in this document (COMP-28) and in DEPLOYMENT |
| Static assets served by the API | A1-21 | H§2 reading (FastAPI serves static assets). No other option was weighed in the handoff |

## 12. Cross-references

- [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md): H§2 (logical and physical architecture), H§3 (domain, ports, layout), H§5, H§7 (state ownership, dispatch), H§9 (trust boundaries), H§16 (walkthrough).
- [README.md](README.md): INV-01..INV-20.
- [reviews/round-A/RESOLUTION.md](reviews/round-A/RESOLUTION.md): D-A01..D-A23.
- [SRD.md](SRD.md): NFR-14, NFR-22..50, OBS-01..24.
- [TRD.md](TRD.md): stack, SPK-01..SPK-08, RAM estimate and options.
- [DEPLOYMENT.md](DEPLOYMENT.md): networks, profiles, runbooks.
- [LLD.md](LLD.md): state machines, dispatch protocol, outbox and reconciliation workflows.
- [DATA_MODEL.md](DATA_MODEL.md): tables, roles, RLS.
- [API_CONTRACTS.md](API_CONTRACTS.md): ports and endpoints.
- [AGENT_HARNESS.md](AGENT_HARNESS.md): proposal contract.
- [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md): context pipeline.
- [SECURITY.md](SECURITY.md): threat model and isolation.
- [TEST_STRATEGY.md](TEST_STRATEGY.md): T01, T02, T05, T07, T09, T11, T12, T15, T19, T20, T21, T22, T25, T26.
- [ADR.md](ADR.md): ADR-01..ADR-23.

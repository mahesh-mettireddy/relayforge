# RelayForge architecture decision records

Source: H§2 (frozen technology and boundaries), with H§0, H§3, H§5..H§9, H§12, H§15, H§16, H§20.
Handoff: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md). Document map: [README.md](README.md).
This document owns `ADR-01..ADR-12` (elaboration of H§2) and `ADR-13` onward.
Rule from H§0 and H§16: the handoff wins until an ADR records an approved change. The engineering owner accepts changes only with an ADR and tests. A spike failure stops the affected path and leads to a proposed ADR, never a silent replacement (H§16 phase 0).
Status vocabulary: Accepted (from the handoff), Accepted (process), Accepted (Elephant, Round A), Proposed - needs owner decision. "Accepted (Elephant, Round A)" means the decision was made in [reviews/round-A/RESOLUTION.md](reviews/round-A/RESOLUTION.md) (decision IDs D-A01..D-A23) and stays inside the handoff's frozen boundaries.
Status of verification: no spike or test has run. "Verification" lists the planned evidence.

## Index

| ID | Title | Status | Verification |
|---|---|---|---|
| ADR-01 | Frontend stack, REST and SSE | Accepted (H§2) | T20, T27, SPK-06 |
| ADR-02 | Python FastAPI modular monolith on PostgreSQL | Accepted (H§2) | T01, SPK-03 |
| ADR-03 | Isolated Pi model gateway, proposal only | Accepted (H§2) | T04, T07, SPK-01 |
| ADR-04 | Temporal OSS and Python SDK as the only scheduler | Accepted (H§2) | T05, T15, SPK-02 |
| ADR-05 | Application Run Store separate from Temporal databases | Accepted (H§2) | T10, T15, T25, SPK-03 |
| ADR-06 | Presidio plus data minimization and deterministic DLP | Accepted (H§2) | T08, SPK-04 |
| ADR-07 | Forge as an internal connector subsystem | Accepted (H§2) | T01, T21, SPK-05 |
| ADR-08 | OpenTelemetry telemetry separate from durable audit | Accepted (H§2) | T22, TS-CH08, TS-CH10 |
| ADR-09 | Bounded PostgreSQL artifact storage behind a port | Accepted (H§2) | T19, T25, SPK-08 |
| ADR-10 | Hexagonal architecture, SOLID, Docker Compose, GitHub Actions | Accepted (H§2) | T01, T02, T26, T28 |
| ADR-11 | PostgreSQL full-text search, optional pgvector | Accepted (H§2) | T18 |
| ADR-12 | Versioned workflow contracts and evidence-bound activation | Accepted (H§2) | T09, T17, T23 |
| ADR-13 | Engineering docs derived directly from the approved handoff | Accepted by Lead Orchestrator (process) | Review records |
| ADR-14 | Upstream EGM reviewer personas vendored under `.kiro/egm/upstream` | Accepted (process) | T28, review records |
| ADR-15 | Constrained local topology (one PostgreSQL instance, five task queues) | Accepted (Elephant, Round A) | SPK-08, T26 |
| ADR-16 | Egress proxy and internal-only networks for the Pi gateway | Accepted (Elephant, Round A) | SPK-01, SPK-08, T07, T21, T28 |
| ADR-17 | Temporal as sole control-flow owner, reconciliation workflows, no adapter execution in the API | Accepted (Elephant, Round A) | SPK-02, T05, T12, T15 |
| ADR-18 | Presidio spaCy model baked at image build, fail closed | Accepted (Elephant, Round A) | SPK-04, T02, T08 |
| ADR-19 | Dex OIDC for dev and demo, JWKS validation, same-origin session | Accepted (Elephant, Round A) | T09, T22, T26 |
| ADR-20 | Service authentication (HS256 gateway token), Temporal internal network, Caddy reverse proxy | Accepted (Elephant, Round A) | T20, T22, T26, SPK-06 |
| ADR-21 | Deterministic `compute.*` capability family and baseline as an existing process | Accepted (Elephant, Round A) | T02, T03, T23 |
| ADR-23 | GitHub Actions hosted runners as the temporary test laboratory | Accepted (owner instruction, 2 Dec 2026) | SPK-08, T26 |
| ADR-22 | P0 release ladder L1/L2/L3 with write-capability registration gate | Accepted (Elephant, Round A) | T09, T12, T13, T14, T16, T17, T22 |
| ADR-24 | Typed resource schemas replace the skeleton contract | Accepted (process, contract freeze rule) | T01, T27 |
| ADR-25 | Cookie-session workspace switch rotates the session, logout joins the contract | Accepted (process, contract freeze rule) | T06, T09, T22, T27 |
| ADR-26 | Additive routes for contract detail, draft from published, validation status and grant revoke | Accepted (process, contract freeze rule) | T10, T17, T27 |
| ADR-27 | Handler clarifications for draft capability removal and connector revision preconditions | Accepted (process, contract freeze rule) | T10, T17, T27 |
| ADR-29 | Deterministic execution mode for published contracts | Accepted (owner instruction, critical path) | T03, T05, T16, T21 |

Template for each record: Status, Context, Decision, Consequences (positive and negative), Rejected alternatives with reasons, Verification, Revisit trigger. Where H§2 states no rejected alternative, the record says so rather than inventing one.

---

## ADR-01 Frontend stack, REST and SSE

**Status:** Accepted (H§2).

**Context.** The product is browser-first and API-first (H§0). The UI is a projection of server state and is never authority (H§10, H§11). It needs live run updates, graph and chart views, tables and an accessible shell (H§11).

**Decision.** React, TypeScript and Vite as a static frontend. Tailwind, shadcn/ui and Radix for components. React Flow for graphs. TanStack Query and Table for server cache and tables. Recharts for charts, Motion for transitions, Lucide for icons. Transport is REST plus Server-Sent Events. Graph and chart modules load lazily. The UI calls the same public application use cases as the SDK, with no special admin bypass (H§10).

**Consequences.**
- Positive: static assets can be served by FastAPI replicas (H§2 topology). SSE is one-directional, suits replayable event streams with `Last-Event-ID` and works through ordinary HTTP infrastructure. Route-level code splitting supports the frontend size target (a proposed target, H§15).
- Negative: SSE has no client-to-server channel, so commands use REST. Proxy buffering must be disabled and keepalives set (H§10). Browser connection limits and slow clients need bounded buffers. The exact versions of every library are candidates until a spike pins them.

**Rejected alternatives.**
- Frontend orchestration of workflows: rejected because Temporal is the only scheduler (ADR-04, INV-02).
- Heavy desktop client: rejected by H§2; adds distribution cost with no stated benefit.
- WebSocket: rejected unless a bidirectional need is proven (H§2). No such need is recorded.

**Verification.** T20 (SSE reconnect, gap, duplicate, expired auth), T27 (accessibility, states, performance), SPK-06 (SSE `Last-Event-ID` replay and gap resnapshot). TypeScript tests use Vitest and Playwright (H§14).

**Revisit trigger.** A proven requirement for client-to-server streaming; SPK-06 failure; the initial JS size target proving unreachable without removing a named library.

---

## ADR-02 Python FastAPI modular monolith on PostgreSQL

**Status:** Accepted (H§2).

**Context.** The system needs a typed API with generated OpenAPI, strict validation, transactional persistence and a domain that does not depend on frameworks (H§3). API and workers share business rules but must scale and fail separately.

**Decision.** Python with FastAPI, Pydantic, OpenAPI generation, SQLAlchemy and Alembic, and PostgreSQL. One modular monolith codebase. API and workers run as separate processes from the same code. The domain layer has no FastAPI, Temporal, SQLAlchemy or SDK imports. Infrastructure implements ports and is injected at the composition root (H§3).

**Consequences.**
- Positive: one language for domain, API and Temporal workers (Python SDK, ADR-04). Pydantic gives strict schemas for proposals and API. One codebase simplifies contract freezing and migrations ownership (H§16).
- Negative: synchronous model or DB work can block the event loop, so async I/O and worker pools are required (H§15). A monolith needs enforced module boundaries, so import-linter checks are mandatory (T01). Python gives no compile-time boundary protection.

**Rejected alternatives.** None recorded in handoff. H§3 rejects a generic mega-service, inheritance hierarchies, a service locator and duplicated DTOs without reason, and those apply as design constraints within this decision. Round A (RESOLUTION, A1-15) decided not to add alternatives the handoff never weighed.

**Verification.** T01 (import-linter and adapter substitution), SPK-03 (PostgreSQL, Alembic, RLS through the connection pool), OpenAPI and generated client contract tests.

**Revisit trigger.** A measured need to split a module into a separate service; SPK-03 failure; a framework limitation that forces domain imports.

---

## ADR-03 Isolated Pi model gateway, proposal only

**Status:** Accepted (H§2).

**Context.** The model must never be an execution controller (INV-01). A tool loop inside the model layer would create a second agent loop and could reach connectors. The model layer needs strict structured output and token accounting (H§5, H§6).

**Decision.** An isolated Node and TypeScript service using `@earendil-works/pi-ai`. The gateway accepts only a sanitized context envelope and an approved model profile and returns a structured proposal or a typed failure with actual usage. It has no coding-agent shell, no filesystem access, no connector credentials, and may reach only its configured model endpoint, not the database, Temporal, arbitrary URLs or connectors (H§9). Pi Agent Core's tool loop is not used as an execution controller. The gateway is called only by trusted workers. Network isolation is ADR-16 and caller authentication is ADR-20. Strict Pydantic validation in Python runs independently of provider structured-output features (H§5). The actual SDK and provider version, and strict proposal behaviour, are verified before use.

**Consequences.**
- Positive: model output is data, validated and policy-checked before any effect. The gateway can be isolated by network and credentials. A provider change touches one service.
- Negative: a second runtime (Node) in the deployment and an internal service boundary that needs service authentication. Provider structured-output support varies, so a profile may fail with `MODEL_UNSUPPORTED`. The package name and API are unverified until SPK-01.

**Rejected alternatives.**
- Pi Agent Core as the loop controller: rejected because it has its own tool loop and would be a second execution authority (H§2).
- A coding-agent shell or filesystem tool surface: rejected by H§2 and INV-01.
- Silently switching models when structured output fails: rejected by H§5. A fallback is an explicit compatible profile with valid activation.

**Verification.** T04 (actual provider, strict schema, malicious proposal), T07 (injection, zero connector calls), SPK-01, SPK-07 (provider availability and token accounting). Provider cases are skipped without a key and not counted as pass (H§14).

**Revisit trigger.** SPK-01 or SPK-07 failure; a provider that cannot return acceptable structured output; discovery that the package cannot be isolated as described.

---

## ADR-04 Temporal OSS and Python SDK as the only scheduler

**Status:** Accepted (H§2).

**Context.** Runs include human approval waits, retries, signals and recovery after worker restart. Control flow must be durable and replayable (INV-02, H§7).

**Decision.** Temporal OSS with the Python SDK is the only durable scheduler and control-flow authority. Workflow code is deterministic and uses SDK time and IDs. All database, model, policy-with-I/O, randomness, external-time and connector interactions are in activities. History stores opaque IDs and sanitized bounded results. Continue-As-New runs at safe checkpoints only and carries pending command and dedupe references with a stable application run ID. Workflow changes are protected by replay tests and versioned workers (H§7). A namespace is not a substitute for tenant authorization (H§9). Reconciliation and orphan recovery are also workflows (ADR-17).

**Consequences.**
- Positive: built-in durability, signals, timers and history. Approval waits release workers. Worker kill and resume is testable.
- Negative: Temporal has operational overhead and its own databases. Determinism constraints and versioning discipline are required. Measurement is needed before committing to public hosting (H§2). Local dev server is not an HA claim.

**Rejected alternatives.**
- DBOS for the initial release: distributed recovery and licensing constraints require verification (H§2).
- A custom scheduler: Temporal provides durable orchestration, history, signals and activities (H§2).
- LangGraph, CrewAI, ADK, Kafka, Redis: rejected by H§2 as a second orchestration framework or extra infrastructure (INV-02).

**Verification.** T05 (worker kill, resume, replay), T15 (outbox, dedupe, orphan recovery), T14, SPK-02, TS-CH01, TS-CH06.

**Revisit trigger.** SPK-02 failure; SPK-08 showing Temporal cannot be hosted within available resources (see ADR-15); a future review of DBOS after its constraints are verified.

---

## ADR-05 Application Run Store separate from Temporal databases

**Status:** Accepted (H§2).

**Context.** Business records, approvals, receipts and UI projections need relational integrity and RLS. Temporal needs its own persistence. Two sources of truth would drift (INV-03).

**Decision.** PostgreSQL holds the application Run Store (business records, plan, action and approval revisions, intents, receipts, activation, UI projection). Temporal uses separate database(s) with separate credentials (persistence and visibility). Temporal owns control flow. The Run Store owns business truth. There is no dual master and no process memory truth. Changes crossing DB and Temporal use a transactional outbox, with no claim of an atomic transaction spanning systems (H§7).

**Consequences.**
- Positive: clear ownership per state (H§7). RLS and constraints enforce tenant isolation in the application database. Backups can be reasoned about per store.
- Negative: two stores must be reconciled after restore (T25). The outbox and reconciler add moving parts. The projection may lag, so freshness must be exposed.

**Rejected alternatives.**
- Dual master or business truth held in Temporal history: rejected; history holds opaque IDs and sanitized results only (H§7).
- Process memory or the browser as authority: rejected (INV-03).

**Verification.** T10 (CAS and supersession), T15 (outbox and recovery), T25 (restore of both stores), T06, SPK-03.

**Revisit trigger.** Evidence of unresolvable drift between stores in chaos tests; a customer topology requiring a different persistence layout.

---

## ADR-06 Presidio plus data minimization and deterministic DLP

**Status:** Accepted (H§2).

**Context.** Models must not receive unneeded sensitive data. Detection is imperfect (H§2, H§9). Business arithmetic must stay exact.

**Decision.** Presidio analyzer and anonymizer run in the trusted Python worker, combined with field-level data minimization, deterministic allowlists and regex or domain recognizers. Privacy applies on ingress, retrieval, before inference, before dispatch, on output, in storage and in telemetry. A failure of a required privacy component fails closed with no unfiltered fallback. Opaque tenant and run scoped identifiers with protected mapping are used if masking is needed, with no reidentification by the model (H§9).

**Consequences.**
- Positive: layered controls. Measured canary results can be reported (T08).
- Negative: false negatives and false positives are unavoidable and must be reported with their limits. Presidio adds worker memory and startup cost. Recognizer maintenance is ongoing.

**Rejected alternatives.**
- Treating PII detection as universal protection: rejected (H§2).
- An unfiltered fallback when the privacy component fails: rejected (H§9).

**Verification.** T08 (canaries in model payload, ticket payload, Temporal history, trace and logs; recall and false positives), SPK-04, TS-PB07, EVAL-M05.

**Revisit trigger.** SPK-04 showing the analyzer cannot detect agreed canaries; unacceptable recall or false-positive results once the owner sets the thresholds (see EVALUATION_SPEC.md OI-01); a Presidio licence or footprint problem found in SPK-08.

---

## ADR-07 Forge as an internal connector subsystem

**Status:** Accepted (H§2).

**Context.** Enterprise integration needs scoped, versioned, verifiable capabilities rather than arbitrary tools. H§8 notes Forge is RelayForge's own registry, not a dependency.

**Decision.** Forge is an internal subsystem of native Python ports plus approved remote and MCP adapters. Each adapter declares ID, version, capability ID and version, JSON Schema, read or write classification, side-effect semantics, resource resolver, data classification, credential and egress needs, scopes, idempotency and reconciliation support, verification, concurrency, timeout, retry and health method (H§8). Descriptors are immutable and pinned to workflow revisions. Tool metadata never grants permissions. No runtime package installation or arbitrary code from manifests. Adapters expose discovery, validation, health, read, write and reconcile as separate ports where appropriate (interface segregation, H§3).

**Consequences.**
- Positive: least privilege per capability. Contract tests give behavioural substitutability. Fingerprinting detects configuration drift.
- Negative: every integration requires a written descriptor and validation, which slows onboarding. Adapters with weaker guarantees (no fencing, no idempotency) must declare them and be restricted.

**Rejected alternatives.**
- An assumed third-party Forge SDK: rejected by H§2.
- Arbitrary tools and generic unrestricted HTTP clients, model-chosen URLs, hosts, SQL, shell commands or paths: rejected by H§8.

**Verification.** T01 (substitution), T21 (file, REST and MCP abuse), T03 (real file and SQL), T16, SPK-05 (real SQL, file, REST, MCP read-only).

**Revisit trigger.** SPK-05 failure for any adapter family; a requirement for a remote connector worker (P1) that changes the trust boundary.

---

## ADR-08 OpenTelemetry telemetry separate from durable audit

**Status:** Accepted (H§2).

**Context.** Operations need traces and metrics. Compliance needs complete, unsampled audit. Telemetry must not become authority or a queue (H§7, H§13).

**Decision.** OpenTelemetry traces and metrics, sampled and diagnostic, are separate from mandatory durable business audit events. Audit persists before a consequential dispatch and after its result and is immutable to the application role. Audit persistence failure blocks writes. Telemetry exporter failure does not alter business truth. The UI timeline comes from the persisted event projection. No hidden chain-of-thought and no raw PII or prompt logging. Unknown usage or cost is unknown, not zero (H§13).

**Consequences.**
- Positive: telemetry outages do not stop work. Audit completeness is independent of sampling.
- Negative: two pipelines to maintain. Writes depend on audit storage availability. Metric label cardinality needs discipline. GenAI semantic conventions are unversioned candidates until pinned.

**Rejected alternatives.**
- One channel for telemetry and audit: rejected; sampled data cannot be the required record (H§13).
- Telemetry as a queue or authority: rejected (H§7).
- Capturing hidden reasoning or raw content: rejected (H§13).

**Verification.** T22 (audit failure blocks write, telemetry outage does not change outcome), T08 (no PII in traces and logs), TS-CH08, TS-CH10.

**Revisit trigger.** Audit storage availability proving a bottleneck for writes; a customer requirement for tamper evidence beyond the application role (H§9 notes an optional hash chain with a trust anchor).

---

## ADR-09 Bounded PostgreSQL artifact storage behind a port

**Status:** Accepted (H§2).

**Context.** Artifacts (settlement files, reports, context metadata) are needed, but an object store adds infrastructure. Large data must stay out of Temporal history.

**Decision.** First-release artifacts are stored in PostgreSQL with enforced quotas, checksum, sensitivity, content type, TTL and size limits behind the replaceable `ArtifactStore` port. No public raw links. An object store is P1 or P2 (H§1, H§2).

**Consequences.**
- Positive: one fewer service to run and back up. Transactional consistency with metadata. Consistent with a single-host resource budget.
- Negative: database size and backup time grow with artifacts. Large files strain the database. Quotas must be enforced strictly. Migration to object storage later needs a data move.

**Rejected alternatives.**
- Object store in the first release: deferred to P1 or P2 for lack of stated need (H§2).
- Large payloads in Temporal history: rejected (H§7).

**Verification.** T19 (quotas, oversize input), T25 (restore including artifacts), T21 (oversize and malformed files), SPK-08 (disk footprint).

**Revisit trigger.** Measured database growth or backup duration exceeding what SPK-08 or T25 shows is acceptable; a customer requirement for external object storage or retention features.

---

## ADR-10 Hexagonal architecture, SOLID, Docker Compose, GitHub Actions

**Status:** Accepted (H§2).

**Context.** The system must be reproducible and substitutable without claiming HA. Production behaviour must not contain demo code (INV-20).

**Decision.** Hexagonal architecture with SOLID. Narrow Protocol or ABC ports. Contract tests and import-linter. Docker Compose with profiles `dev`, `test`, `demo`, `production`. GitHub Actions for CI (H§14, H§15). Pinned dependencies, pinned image tags or digests, SBOM. No Kubernetes requirement for submission.

**Consequences.**
- Positive: fakes live in test code only. Reproducible clean-clone deployment. Boundary violations fail the build.
- Negative: ports and adapters add indirection and boilerplate. Compose on one host gives no HA, and no HA claim is allowed (H§2, H§15). Production HA is a later topology.

**Rejected alternatives.**
- Kubernetes as a requirement: rejected for the submission (H§2).
- Claiming HA from single-machine Compose: rejected (H§2, H§15).

**Verification.** T01 (architecture), T02 (production image content), T26 (clean-clone deployment), T28 (supply chain).

**Revisit trigger.** A customer HA requirement; a CI limitation of the hosted runner (for example memory) that prevents the integration suite; SPK-08 failing (ADR-15).

---

## ADR-11 PostgreSQL full-text search, optional pgvector

**Status:** Accepted (H§2).

**Context.** Retrieval is limited to tenant-scoped canonical records and authorized artifacts. A vector server adds cost without measured benefit (H§6).

**Decision.** PostgreSQL full-text search initially. pgvector is optional and added only if measured retrieval benefit justifies it (P1). Retrieval returns bounded projections with explicit truncation indicators and citations to authorized row or artifact versions.

**Consequences.**
- Positive: no new service. Same RLS and tenant boundaries as other data.
- Negative: weaker semantic recall than embeddings. The retrieval benefit threshold ("measured") is not defined and needs a measurement design.

**Rejected alternatives.**
- A separate vector server: rejected unless measured need (H§2).

**Verification.** T18 (context, retrieval, cache isolation, supersession), T06 (retrieval isolation). No spike is defined for pgvector.

**Revisit trigger.** A measured retrieval-quality gap on the evaluation dataset that FTS cannot close.

---

## ADR-12 Versioned workflow contracts and evidence-bound activation

**Status:** Accepted (H§2).

**Context.** Adoption needs repeatable onboarding and measured outcomes. Evaluation evidence must not become an authorization shortcut.

**Decision.** Workflow contracts are versioned and immutable once published. Activation is bound to an immutable canonical manifest over the field list in EVALUATION_SPEC.md section 9.1. Evaluation does not authorize individual actions and does not supersede current policy. Activation never replaces action approval. There is no automatic promotion. A material change invalidates the activation before the next admission or write. Security gates are non-waivable (H§12).

**Consequences.**
- Positive: adoption is tied to current verifiable evidence. Drift blocks writes. The activator, reviewer and approver roles remain separate.
- Negative: any manifest field change forces revalidation, which costs evaluation time. Manifest hash rules must be specified exactly (open issue in EVALUATION_SPEC.md). Evidence only covers finite tests.

**Rejected alternatives.**
- Evaluation results that authorize individual actions or override policy: rejected (H§2).
- Automatic promotion from feedback or evaluation: rejected (RF-04, RF-08).

**Verification.** T09 (approval separate from activation), T17 (invalidation, expiry, revocation), T23 (report correctness), EVAL-22..EVAL-28.

**Revisit trigger.** Revalidation cost making the product unusable in practice, to be judged on measured data; a change to the manifest field list (requires a new ADR).

---

## ADR-13 Engineering docs derived directly from the approved handoff instead of the interactive egm-draft flow

**Status:** Accepted by Lead Orchestrator (process decision).

**Context.** The EGM flow normally runs `egm-brainstorm` then `egm-draft` interactively. The handoff states it is the single source of truth, that it is the approved design, and that native specs derive from it (H§0, H§20 header). It prescribes a derived set of documents (PRD, FRD, SRD, HLD, LLD, ADR, and others, H§16 delivery checklist). Interactive Q&A would repeat discovery that the design already answers, which the skill-routing rule also says to avoid.

**Decision.** The engineering documents under `docs/` are derived directly from the handoff by documentation engineers, each owning a set of ID prefixes (README). The interactive `egm-draft` flow is not run for these documents. The handoff wins on any conflict until an ADR records an approved change. Contradictions and gaps found during derivation are recorded as "Open issues for review" with exact H§ references, not resolved silently. The independent review required by H§20 is still performed afterwards, and it is not replaced by this decision.

**Consequences.**
- Positive: no repeated discovery; faster delivery; traceable derivation with H§ citations.
- Negative: no interactive requirement challenge on the way in, so errors in the handoff can propagate until the independent review. Authors derive documents in parallel, so cross-document consistency depends on the README ID ownership rules and later review.

**Rejected alternatives.**
- Running the interactive brainstorm and draft flow again: duplicates answers already in the handoff.
- Treating derivation as a review: not accepted. Author-side checks are not independent EGM review (H§20).

**Verification.** Review records in `docs/reviews/`. Drift and consistency checks between documents and the handoff. See also Open issues (the handoff header says "approved for handoff" while H§20 lists the independent EGM gate as pending).

**Revisit trigger.** The independent review finds structural problems that derivation by prefix ownership cannot fix; the owner asks for the interactive flow.

---

## ADR-14 Upstream EGM reviewer personas vendored under `.kiro/egm/upstream`

**Status:** Accepted (process).

**Context.** H§20 requires independent fresh-context reviewers and the upstream protocol of `google/elephant-goldfish-model`, and says not to invent a compatible interface. The Kiro environment needs the reviewer personas available locally and reproducibly, with the licence and exact version recorded.

**Decision.** Vendor the upstream EGM reviewer personas from `google/elephant-goldfish-model` at commit `d306fb1fe813115d2ee5da11abb3fc949f4962ee` (licence Apache-2.0) under `.kiro/egm/upstream`. The directory keeps the licence text and the commit reference. No secrets are stored there. The personas are used as published and are not rewritten. Any local adaptation is recorded separately from the vendored files.

**Consequences.**
- Positive: reproducible review inputs pinned to one commit. The licence and origin are explicit. Reviews do not depend on network access at review time.
- Negative: the vendored copy can fall behind upstream. Apache-2.0 obligations (licence text, notices, change statements) apply and must appear in the notices (`THIRD_PARTY_NOTICES.md`, T28). Vendored files are third-party text in the repository, so they are excluded from any claim of original work.

**Rejected alternatives.**
- Writing own reviewer personas: rejected by H§20, which says to use the upstream protocol and not to invent an interface.
- Fetching upstream at review time: rejected for reproducibility and offline reviews.

**Verification.** T28 (licence and disclosure checks). Review records name the commit. A check that the vendored files match the pinned commit is an open item.

**Revisit trigger.** An upstream security or protocol change; the owner requesting an update to a later commit (new ADR or amendment recording the new commit).

---

## ADR-15 Constrained local topology: one PostgreSQL instance, three databases, five task queues
**Status:** Accepted (Elephant, Round A). Decision D-A06, with the measurement order of D-A07. Earlier status was "Proposed - needs owner decision" with no chosen option.
**Context.** The development host has 7.9 GB RAM (H§15). Round A (A1-06) found that Docker Desktop's VM defaults to 50% of host memory, about 3.9 GB, because no `.wslconfig` exists on the host (checked 2 Dec 2026), so the budget that matters is the Docker VM limit and not host RAM. The full stack holds FastAPI, a Python worker, the Node gateway, Temporal, PostgreSQL, the example service and its database, an identity provider, two proxies, Presidio and the frontend (H§2, H§15). H§15 says to prefer no new spend and not to fake a live URL. No paid provisioning without owner approval.
**Decision.**
1. One PostgreSQL 16 instance holds three databases: `relayforge`, `temporal` and `temporal_visibility`, each with its own roles and credentials.
2. The example enterprise database is a separate small PostgreSQL container on the demo network. It never joins the network of the shared instance (A1-07).
3. One `temporalio/server` container (not `auto-setup`), prepared by a one-shot `temporal-schema` job that uses `temporalio/admin-tools`. No Temporal UI by default.
4. One Python worker process hosts separate Temporal workers for the task queues `rf-workflow`, `rf-model`, `rf-read`, `rf-write` and `rf-privacy`, each with its own concurrency limit.
5. Memory budgets are compared with the Docker VM limit, not host RAM. SPK-08 runs in phase 0 as a partial measurement (PostgreSQL, Temporal, API, worker, gateway idle) before other spike results are trusted for hosting (D-A07). Full-stack CI uses GitHub-hosted runners (16 GB for public repositories) once the owner authorises the repository (D-A07).
Constraints that hold for every option (kept from the earlier draft): no HA claim; no mock behaviour in production modules; no removal of a Temporal, PostgreSQL or Pi component to save memory without a new ADR; the safety suite is not reduced (H§16); no second orchestration framework (INV-02).
**Consequences.**
- Positive: one PostgreSQL process instead of three. Separate roles keep application, Temporal persistence and visibility credentials apart. The example database stays off the application network. Separate queues allow separate concurrency limits for Presidio, model, read and write work.
- Negative: the three databases share one instance, so memory, disk and availability are shared. One worker process means the Python GIL is shared, so CPU-bound Presidio work can delay workflow tasks even with separate queues (A1-14). SPK-02 therefore measures workflow-task latency while Presidio load runs. With no Temporal UI by default, workflow inspection uses the CLI and the API.
- The hosting decision for the public demo (local self-hosting with safe ingress, free hosting after checking terms, or paid hosting with owner approval) stays governed by H§15 and is not decided here.
- Raising the WSL 2 memory limit would edit the owner's machine configuration. The Elephant escalated it to the owner as optional. D-A06 is designed to fit without it, and SPK-08 decides.
**Rejected alternatives.**
- Example database inside the shared application instance (TRD option C as first written): rejected in A1-07. It forces the shared instance onto the demo network, which defeats the separate demo network (H§2, "separate example service/database on demo network").
- `temporalio/auto-setup`: rejected by D-A06. A1-11 cites the Temporal docker-compose repository, which says production should use `temporalio/server`. The Temporal schema is created by the `temporal-schema` job, so the application `migrate` job needs no Temporal credentials.
- The Temporal CLI development server as the stack's Temporal: A1-15 asked for it to be weighed in the TRD as the lightest non-production option, with limits (SQLite persistence, not a production configuration). D-A06 does not choose it. This ADR records it as weighed and not selected. The TRD records the limits.
- Replacing Temporal or PostgreSQL with lighter substitutes: excluded by ADR-04, ADR-05 and H§0 unless a new ADR is approved.
**Verification.** SPK-08 partial run in phase 0 and full run later (peak memory per container against the Docker VM limit, OOMKilled and restart counts, startup time), and T26 (clean-clone deployment) on this topology.
**Revisit trigger.** SPK-08 shows the topology does not fit the Docker VM limit with margin; SPK-02 shows Presidio load delays workflow tasks (then split process types from the same image); the owner raises or declines the VM memory change.
---
## ADR-16 Egress proxy and internal-only networks for the Pi gateway
**Status:** Accepted (Elephant, Round A). Decision D-A01 (A1-01 Blocker, A3-07).
**Context.** H§9 says the Pi gateway may reach only its configured model endpoint. Compose has network membership and no network policy. Any Compose network that is not `internal: true` gives full external connectivity (A1-01, Docker Compose reference). The draft `model-egress` network contained both the proxy and the gateway, so a compromised gateway dependency or a changed base-URL setting could send the sanitized context or the provider key to any host, and a provider SDK that ignored the proxy setting would still pass the "model call works" test. The pi-ai package has a large dependency surface (A1-01 cites 11 direct dependencies in the npm registry entry for the candidate version).
**Decision.** The Pi gateway joins only internal networks. A dedicated egress proxy container (Squid, hostname allowlist of the configured model endpoint, `CONNECT` only to port 443) is the only member of the outbound `model-egress` network. The gateway reaches the provider only through `HTTPS_PROXY`. Gateway, workers and database never sit on a non-internal network.
**Consequences.**
- Positive: the "provider only" rule is enforced by network topology and by the proxy allowlist, not by configuration alone. A test can prove it.
- Negative: model calls need the proxy to be healthy. The provider SDK path in use must honour `HTTPS_PROXY`, which SPK-01 has to confirm on the pinned Node version (A1-01 step 5). Squid adds a container and memory to the SPK-08 budget.
- Open: D-A01 states that workers never sit on a non-internal network, and the API process needs a path for JWKS fetching. D-A01 does not say how worker connector destinations and the JWKS fetch are reached. A1-01 point 3 suggests allowlisting proxies for them. DEPLOYMENT must specify this (see Open issues OI-12).
**Rejected alternatives.**
- The draft `model-egress` network shared by the proxy and the gateway: rejected in A1-01 because membership of a non-internal network is a default route to the internet.
- Direct egress for `worker` and `api` accepted without a proxy: A1-01 point 3 offered this only if an ADR recorded why. D-A01 instead keeps workers and database off non-internal networks.
**Verification.** Network test in CI smoke and SPK-08 as in A1-01: the gateway is attached only to networks with `Internal: true`, connections to a public IP on 443 and to a non-provider name fail, a provider request through the proxy succeeds with a key or is refused by the proxy without one. T07, T21 and T28 carry the check. SPK-01 confirms proxy handling of the pinned provider path.
**Revisit trigger.** SPK-01 shows the provider path ignores `HTTPS_PROXY`; Squid cannot enforce the allowlist with the chosen provider; the provider hostname set changes.
---
## ADR-17 Temporal as sole control-flow owner, reconciliation workflows, no adapter execution in the API
**Status:** Accepted (Elephant, Round A). Decisions D-A02, D-A03 and D-A18 (A1-02, A1-03, A3-08, A3-13, A3-14, A2-02).
**Context.** INV-02 and ADR-04 make Temporal the only durable scheduler. The first design had a separate reconciler container that called Temporal and adapters directly, ran a periodic job that changed business state, and let the internet-facing API run connector validation and Presidio. That created a second control-flow authority, put connector credentials and an SSRF surface in the public process, and broke ADR-06 (Presidio in the trusted worker).
**Decision.**
1. The outbox relay is a delivery mechanism only. It reads `outbox`, starts or signals workflows, and records delivery. It never calls adapters and never runs timers that change business state.
2. External-effect reconciliation and orphan-run recovery run as Temporal workflows: `ReconciliationWorkflow`, plus a Temporal Schedule for the periodic sweep. Their activities run on the worker. There is no separate reconciler container.
3. The public API process never runs adapters, connector validation, Presidio or model calls. Connector validation, shadow runs and evaluation runs are Temporal workflows started through the outbox. The API holds no connector credentials. The API never calls Temporal. Only the relay (as client) and the worker do.
4. Workflow start uses ID reuse policy REJECT_DUPLICATE with conflict policy USE_EXISTING, and `WorkflowAlreadyStarted` counts as delivered. A closed run workflow is never restarted under the same ID. Post-close reconciliation uses the distinct workflow ID `recon:<tenant>:<action_id>:<n>`. Exact SDK names are confirmed in SPK-02 (D-A18).
**Consequences.**
- Positive: one control-flow owner. Connector credentials exist only in the worker. A2-02's duplicate-start case has a defined result. Reconciliation is replayable and visible in workflow history.
- Negative: the relay is the single path that starts workflows, so relay failure delays starts and signals (the outbox keeps the rows). Workflow history for reconciliation carries IDs and sanitized results only (ADR-04). The Schedule is one more Temporal object to version and test.
**Rejected alternatives.**
- A separate periodic reconciler process that detects problems and writes commands and outbox rows (A1-02 correction, compared with a Schedule-triggered reconciliation workflow): not chosen. D-A02 selects the Schedule so that no second timer authority exists and no extra container is needed.
- Connector validation and Presidio inside the API (the first COMP-15 caller list): rejected in A1-03 and A3-08. They would put connector credentials and enterprise connections in the internet-facing process (B5, SEC-46).
**Verification.** T15 (outbox delivery, duplicate start, kill the relay between database write and delivery, exactly-once by command ID), T12 (crash after write, concurrent reconciliation yields one verification transition), T05, SPK-02 (names of the start policies, Schedule behaviour). Dependency check: the API entry point does not import `relayforge.forge` (A3-08).
**Revisit trigger.** SPK-02 shows a Schedule cannot run the sweep reliably; the relay becomes a throughput bottleneck.
---
## ADR-18 Presidio spaCy model baked at image build, fail closed
**Status:** Accepted (Elephant, Round A). Decision D-A05 (A1-05).
**Context.** Presidio's default configuration names `en_core_web_lg` and its spaCy engine downloads a missing model at load time (A1-05, Presidio source). A worker built with `en_core_web_sm` but default analyzer configuration would install a package at runtime, move into the large-model memory row, and in a container without egress hang or fail. A fail-closed test that removes the model would pass for the wrong reason because the download would run.
**Decision.** Presidio uses an explicitly configured spaCy model installed at image build, `en_core_web_sm` first. `md` is allowed only if SPK-04 recall on the canary set needs it and RAM allows. There is no runtime model download. Startup fails closed if the configured model is absent. SPK-04 records recall per entity type on the canary set.
**Consequences.**
- Positive: no runtime package install (TRD-12). Memory is predictable. Failure to load is a startup failure, not a silent fallback (INV-05, SEC-35).
- Negative: the small model may miss entities. Recall is measured, not assumed, and the product does not claim complete PII protection (SEC-39). Changing the model means rebuilding the image and re-running SPK-04.
**Rejected alternatives.**
- Presidio defaults with runtime download of `en_core_web_lg`: rejected by D-A05 and A1-05 (runtime install, memory, hang without egress).
- `md` as the first choice: not chosen. D-A05 allows it only on measured need and available RAM.
**Verification.** SPK-04 (recall per entity type, fail-closed with an injected analyzer error, as A1-05 step 4). T08 (canaries). T02 (A1-05 step 5: no unchosen spaCy model in the image, no outbound connection to package hosts at startup). T26 (worker starts with network disabled and the model installed, fails when the model package is removed).
**Revisit trigger.** SPK-04 recall on `sm` is insufficient and `md` does not fit the SPK-08 budget; Presidio changes its model configuration behaviour.
---
## ADR-19 Dex OIDC for dev and demo, JWKS validation, same-origin session
**Status:** Accepted (Elephant, Round A). Decision D-A08 (A1-09, A3-06).
**Context.** H§9 requires separate operator and reviewer identities from a configured identity provider and shows self-approval being rejected (T09). The draft left the demo provider as "external, or an optional container (open issue)" and named no ADR. Without one, the likely shortcut is a dev login, a locally seeded password store or a persona header, which conflicts with SEC-06 and weakens the approval invariant (A3-06). A1-09 also found that a self-hosted identity container was on no network, so login would fail or the container would need its own public port, against DEP-04.
**Decision.** Dev and demo use Dex (OIDC provider, Apache-2.0, small footprint) with static users. The bcrypt hashes come from an environment-provided config file that an admin script creates. Operator, reviewer and admin accounts are separate. No default passwords exist in the repository. Production configures any OIDC IdP. The backend validates ID tokens through JWKS (issuer, audience, expiry, algorithm allowlist) and issues a same-origin HttpOnly session cookie with a CSRF token.
**Consequences.**
- Positive: real OIDC flow with distinct identities in the demo. The same backend code path serves production with another IdP. Self-approval rejection is testable with two accounts.
- Negative: one more container in the SPK-08 budget. Static users mean account creation is an admin script, not self-service. The browser redirect to Dex must pass through the reverse proxy, and DEPLOYMENT has to specify that route so that only the proxy is public (A1-09 point 1).
**Rejected alternatives.**
- Dev login, an environment-seeded local password store or a persona header: rejected in A3-06 as conflicting with PRD-NG-12 and with the approval invariant.
- An external free-tier IdP tenant: A3-06 allowed it only with recorded owner approval. D-A08 chooses Dex, which needs no external account.
**Verification.** T09 (requester approval rejected with 403, two identities), T22 (token validation, CSRF, session expiry and revocation), T26 (clean clone has no default password). Phase 0 spike step: OIDC login for two users, JWKS validation, CSRF session (A3-06).
**Revisit trigger.** Dex cannot meet the SPK-08 memory budget or the T22 session tests; the owner provides an external IdP for the demo.
---
## ADR-20 Service authentication (HS256 gateway token), Temporal internal network, Caddy reverse proxy
**Status:** Accepted (Elephant, Round A). Decision D-A09 (A1-09, A3-07).
**Context.** H§9 says a private network alone is not authentication and asks for service identity or a restricted network for Temporal, with "documented production mTLS/auth namespace isolation as appropriate". The draft left the gateway authentication, the Temporal demo level and the proxy product open (A1-09). With Temporal on the same network as the API and no authorizer, the public API process could terminate or reset any workflow (A1-09 point 2).
**Decision.**
1. Worker to gateway: a short-lived HS256 token signed with a per-deployment secret. Audience `pi-gateway`, 60 s expiry, an operation claim. The gateway verifies it on each request.
2. Temporal in dev and demo is reachable only on the internal `control` network, by the worker and the relay. The API is not on it (ADR-17). Temporal has no authentication in dev and demo. Production mTLS is documented and not claimed.
3. Reverse proxy: Caddy, with TLS, HSTS, CSP headers and SSE response buffering off.
**Consequences.**
- Positive: a mechanism that fits the single-host time budget and removes the "network position is the only authentication" gap for the gateway. The API cannot reach Temporal at all.
- Negative: HS256 is symmetric. Anyone holding the signing secret can mint tokens, so the secret is a high-value credential for worker and gateway and rotation must be documented. Any process on the `control` network can use Temporal without a service identity in dev and demo. This is a stated limitation, not a security claim. Edge rate limiting depends on the proxy product and A1-09 notes some candidates need an extra module, so DEPLOYMENT must confirm what Caddy needs for rate limits.
**Rejected alternatives.**
- Mutual TLS with a locally generated CA plus a namespace-level authorizer for Temporal in demo and production (A1-09 correction): not applied in dev and demo. D-A09 keeps it as a documented production requirement.
- A static per-service bearer token (A3-07): D-A09 chose a short-lived signed token with an operation claim instead.
**Verification.** T22 (a gateway call without a valid token returns 401; an expired token or wrong audience or operation is refused), T26 (from the `api` container the Temporal frontend is unreachable; only the proxy is public), T20 and SPK-06 (SSE through Caddy with buffering off).
**Revisit trigger.** The deployment moves beyond a single host; a requirement for per-service Temporal identity; the gateway gains callers other than the worker.
---
## ADR-21 Deterministic `compute.*` capability family and baseline as an existing process
**Status:** Accepted (Elephant, Round A). Decision D-A13 (A3-03 Blocker).
**Context.** The primary demonstration needs deterministic decimal matching of settlement records against operational records, and a shadow baseline to compare against. No component owned either. The implementer would write matching code inside worker modules (example logic in production, breaking INV-20) or let Pi do the arithmetic (breaking the rule that the model is not trusted with business results, PRD-G-02). Either way the shadow comparison would not be independent of the candidate (A3-03).
**Decision.** Deterministic business computation is a built-in, generic Forge capability family `compute.*`. For P0 it contains `compute.match_records`: keyed join, exact decimal comparison with a declared tolerance and a currency check, and unmatched, missing and duplicate counts. It lives in production code, is example-agnostic and is configured by the contract. The baseline is the customer's existing process. In the example it is a script under `examples/financial-reconciliation/baseline/` whose output file is read through the file adapter. Expected outcomes are authored independently under `evals/`. The model never does arithmetic.
**Consequences.**
- Positive: matching is deterministic, testable and example-free in `src/`. The baseline needs no new RelayForge component and stays outside production images. The candidate's unmatched set comes from `compute.*`, and Pi explains it and proposes the next capability.
- Negative: the capability family must stay generic, or example logic leaks into production code. The contract configures it by name and parameters only, never by code (RF-02.10). The baseline script is example content and needs its own provenance and tests.
**Rejected alternatives.**
- Matching code inside worker modules: rejected in A3-03 (example logic in production modules, T02 image check).
- Pi performing the matching: rejected in A3-03 (non-deterministic arithmetic, shadow comparison not independent).
- A baseline served by a SQL view or REST endpoint in the example services (A3-03 point a) and a set of generic step types with a separate executor component (A3-03 point b): D-A13 chose the existing-process script with file-adapter read and the `compute.*` family. RESOLUTION gives no further reason.
**Verification.** T02 (no example code in the production image), T03 (unmatched set produced by `compute.*` with no inference span between the reads and the comparison), T23 (baseline and expected outcomes independent, EVALUATION_SPEC EVAL-36 and EVAL-37).
**Revisit trigger.** A second workflow needs a computation `compute.*` cannot express; tolerance or currency rules outgrow the declared parameters.
---
## ADR-22 P0 release ladder L1/L2/L3 with write-capability registration gate
**Status:** Accepted (Elephant, Round A). Decision D-A15 (A3-01 Blocker, A3-11, A2-20).
**Context.** P0 listed about 20 release items with no order and no safety classification. A team short of time could ship the write path to the public demo without T12, T13 or T17 passing, which H§16 forbids ("never ship an unsafe write path"), or spend the time on breadth first (A3-01). FRD, SRD and DATA rows had no tier (A3-11, A2-20).
**Decision.** Inside P0 there are three levels. **L1 Shadow**: read-only path, evaluation and UI read views. **L2 Governed write**: approval, dispatch, receipt and reconciliation. **L3 Breadth**: remaining menu slices, MCP and operations. Items outside P0 are `P1` and `P2`. The write capability is not registered in any deployment until T09, T12, T13, T14, T16, T17 and T22 are VERIFIED. Every FRD, SRD, DATA and API requirement row carries a `Tier` column with the value `L1`, `L2`, `L3`, `P1` or `P2`.
**Consequences.**
- Positive: the minimum safe release is defined. Scope cuts fall on L3 first. "Unsafe" becomes checkable through a registration rule.
- Negative: the gate must be enforced in configuration and CI, not by convention. Teams must keep tier columns in step with the PRD. If any gate test is not VERIFIED the release is L1 only, and that outcome must be disclosed (H§1 release discipline).
**Rejected alternatives.**
- One undifferentiated P0 where every item has equal weight (the first PRD): rejected in A3-01.
- Tiers named `P0-slice`, `P0-breadth` and `P1` (A2-20 proposal): D-A15 uses L1, L2, L3, P1 and P2 instead.
- The ladder gate list proposed in A3-01 (which also named T05, T10 and T15): D-A15's list is the binding one.
**Verification.** The gate tests T09, T12, T13, T14, T16, T17 and T22. A CI check that fails the demo build when the profile registers a write capability while a gate test is not VERIFIED (A3-01 acceptance test). Document check: every requirement row has exactly one tier.
**Revisit trigger.** A gate test is found not to protect the write path; the owner changes the release scope.
---
## ADR-23 GitHub Actions hosted runners as the temporary test laboratory
**Status:** Accepted (owner instruction, 2 Dec 2026).
**Context.** The development host has about 1.1 GB free RAM and a stopped Docker daemon (STATUS.md). The full stack (PostgreSQL, Temporal, worker with Presidio, gateway, Caddy, Dex, example services) does not fit locally (TRD RAM estimate, SPK-08).
**Decision.** Resource-intensive verification runs on standard `ubuntu-24.04` GitHub-hosted runners using the same Compose files as the demo profile. Local development covers editing, unit tests, linting and type checks. The full stack is not started locally until the owner confirms adequate resources. CI is a test environment only and not a hosting platform. No approved technology, security control or architecture boundary changes. Details: [CI_STRATEGY.md](CI_STRATEGY.md).
**Consequences.**
- Positive: real PostgreSQL, Temporal, Presidio, gateway, adapters, MCP and browser tests run without local RAM. Evidence is attached to a commit.
- Negative: slower feedback than local runs. Hosted runner specifications can change, so CI resource figures are measured and recorded per run, never assumed. A model-provider key is required for live evaluations. Without it those tests are BLOCKED.
**Rejected alternatives.** Replacing components with lighter substitutes for local runs (violates H§0 and INV-20). Running credential-dependent tests in pull request workflows (exposes the secret to untrusted code).
**Verification.** The workflows under `.github/workflows/` and `scripts/ci/`. T26 is verified from the CI stack run. A hosted-runner result does not verify a requirement about a different host.
**Revisit trigger.** Local resources become adequate, or SPK-08 shows the stack does not fit a standard runner.

---

## ADR-24 Typed resource schemas replace the skeleton contract
**Status:** Accepted (process). Changes the provisional contract freeze of [TASKS.md](TASKS.md) section 1, which requires an ADR and a note in the affected tasks.
**Context.** The reviewed OpenAPI contained 89 schemas, 24 of them empty `x-relayforge-skeleton` objects (`Connector`, `Contract`, `ModelProfile`, `Policy`, `Activation`, `Artifact`, `AuditEvent`, `WorkspaceSettings` and others). The frontend integration (PR #28) had to parse every one of them defensively and could not type request bodies. Several request bodies (`ContractDraft`, `ActivationCreate`, `AuditExportCreate`) carried fields with no type or no name.
**Decision.** API_CONTRACTS.md section 4.1 defines each resource, create, update and nested schema with typed fields, required fields, enums, formats, bounds and `additionalProperties: false`. Fields follow DATA_MODEL.md (minus `tenant_id`, secret material and lease fields) and the backend domain types (`PolicyRule` follows `domain/policy/model.py`, including the default-deny rule for ALLOW and APPROVAL). Secrets appear only as `SecretRef { provider, ref, version }`. JSON documents that DATA_MODEL stores as `jsonb` without a fixed shape use `JsonDocument` or `JsonValue`, which are bounded and carry `x-relayforge-json-document` with the reason. A bare `type: object` without that marker, and any `x-relayforge-skeleton`, fail the CI test. The generator no longer creates stubs for unknown names. It fails the build when a request or response cell names no schema. Section 4.1 field names are compared with the generated schemas in `tests/ci/test_openapi_contract.py`.
**Consequences.**
- Positive: the generated client has real types. Review of a field change happens in one table. Secrets and tenant IDs cannot be added as a field without failing a test.
- Negative: the contract is larger (177 schemas) and every later handler must match it. A handler that needs a different field changes section 4.1 first (additive in `/v1`, otherwise `/v2`, API-C-01).
- Contract-first limits: the schemas of operations that are not yet served are binding for the handler packages. The event `data` shape of 19 of the 26 event types is still the scalar `RunEventDataOther` until their emitters exist.
**Rejected alternatives.** Keeping skeletons until each handler lands (the frontend stays blocked and handlers would define the contract by accident). Generating the contract from Pydantic models only (the handlers do not exist yet for most resources, and API-C-02 already makes the doc the review surface until they do).
**Verification.** `python scripts/gen_openapi.py --check`, `tests/ci/test_openapi_contract.py` (Typed, Session, GapDecisions, StreamEnvelope), `tests/contract/test_api_conformance.py` for the served operations.
**Revisit trigger.** A handler package finds a field that DATA_MODEL cannot persist, or the first breaking change needs `/v2`.

---

## ADR-25 Cookie-session workspace switch rotates the session, logout joins the contract
**Status:** Accepted (process).
**Context.** The console must let a user change workspace (UI-26, UI-57, THR-33). The backend reads `X-Workspace` only for bearer calls, matches a slug, and the cookie branch ignores it (PR #28 comment 1). FRD OI-FRD-08 lists the switch and logout as missing from H§10 and says the API must be extended or the UI must show them as absent. `POST /auth/logout` exists but is not in the contract (PR #28 comment 7).
**Decision.** Add API-006 `POST /v1/session/workspace` with body `{ workspace_id }` (the ID from `GET /v1/workspaces`, never a body tenant, API-C-03) and API-007 `POST /auth/logout`. API-006 works for cookie sessions only. It requires the session cookie, the CSRF header and an allowed origin. In one transaction it checks an ACTIVE principal and an ACTIVE membership of the target tenant (status ACTIVE), revokes the current session row, creates a new session with a fresh token and CSRF binding for the target tenant, and sets both cookies. A missing workspace and a workspace without membership return the same 403 `WORKSPACE_NOT_PERMITTED`, written to `security_audit_events` (DATA-T60). Both tenants get a `session.workspace_switched` audit event. Open streams of the old session end at the next recheck with `SESSION_REVOKED` (API-S-08). Both routes are exempt from `Idempotency-Key` with a stated reason, because their responses set or clear cookies and a stored response must not be replayed. Logout is outside `/v1` because it mirrors the cookie flow of ADR-19. `GET /auth/login`, `GET /auth/callback` and `POST /auth/session/rotate` stay outside OpenAPI.
**Consequences.**
- Positive: no context of the previous workspace survives a switch. Session fixation across tenants is closed, and the browser needs no sign-in round trip.
- Negative: API-C-08 gains two documented exceptions. The identity layer needs a method that creates a session for a chosen workspace and revokes the old one atomically (backend change request).
**Rejected alternatives.** `?workspace=` on `/auth/login` (the browser does not control the callback and the user would sign in again). Keeping the session and changing the tenant claim in it (reuses the prior session context, which UI-57 and THR-33 forbid). Accepting a slug (the slug is not an identifier in `Workspace.id` and the list already returns the ID).
**Verification.** T06 and T09 (a non-member and a revoked member are denied, the old cookie is rejected after the switch), T22 (audit events and the denial row), T27 (purge sequence), `tests/ci/test_openapi_contract.py` Session.
**Revisit trigger.** A session model that carries several workspaces at once.

---

## ADR-26 Additive routes for contract detail, draft from published, validation status and grant revoke
**Status:** Accepted (process).
**Context.** PR #28 listed missing operations. Each was checked against FRD, UI_UX_SPEC and SRD. Four are required by approved text, two are explicitly later features, and others are listed as unavailable in OI-FRD-08 and OI-UI-01.
**Decision.** Add API-017 `GET /v1/connectors/{id}/validations/{validation_id}` (API-C-10 promises a status link and UI-M04 polls it), API-027 `GET /v1/contracts/{id}` (RF-02.13 requires inspect), API-028 `POST /v1/contracts/{id}/draft` (published revisions are immutable, so a next revision needs a new DRAFT row, RF-02.01, RF-02.03), and API-117 `POST /v1/grants/{id}/revoke` (DATA-T04 has `status` and `revoked_at`, RF-09.21 requires revoked grants to be enforced). Record NOT_IN_SPEC for the model compatibility test runner (UI_UX_SPEC 8.5, later P1 fallback), the policy outcome preview (UI_UX_SPEC 8.6, SEC-25), and for the run steps list, tenant-wide event stream, global search and capability enablement (OI-FRD-08, OI-UI-01). Section 5.9 of API_CONTRACTS.md carries the table with references. `step.started` and `step.finished` join the event catalogue because the worker already emits them.
**Consequences.**
- Positive: the console can start a next contract revision, poll validation and revoke grants. Each NOT_IN_SPEC item has a citation, so adding it later is a reviewed ADR and not a guess.
- Negative: four more routes and their handlers (backend change requests). The affected tasks are the contract, registry and governance handler tasks. Their owners need a note that these routes exist (TASKS.md section 1).
**Rejected alternatives.** Adding all gaps as routes (the preview and the compatibility runner have no approved semantics, and SEC-25 forbids a preview from authorizing). Merging draft creation into `POST /v1/contracts` (that route creates a contract and its first draft, a second draft path would hide the CAS on the contract).
**Verification.** `tests/ci/test_openapi_contract.py` Session and GapDecisions, T10 and T17 once the handlers exist.
**Revisit trigger.** The owner confirms the P1 model fallback or the Governance preview for a release.

## ADR-27 Handler clarifications for draft capability removal and connector revision preconditions
**Status:** Accepted (process).
**Context.** The handlers for contracts, connectors and grants met three points where the approved text and the committed database grants (migration 0003) do not line up. `rf_api` has no DELETE on `contract_revision_capabilities`. `connector_revisions` has no `revision` counter, but API-016 asks for `If-Match` on the revision. A connector revision stores its configuration in the `manifest` column (DATA-T09 names it the adapter descriptor).
**Decision.** (1) `PUT /v1/contracts/{id}/draft` (API-022) may add capabilities to a draft. A request that removes one answers `501 NOT_IMPLEMENTED` until the migration owner grants `DELETE ON contract_revision_capabilities TO rf_api`. The route lists 501 in the contract. (2) The `If-Match` of API-016 carries the revision of the owning connector (`connector_instances.revision`, the `ETag` of API-012 and API-013), because a connector revision row is immutable apart from its lifecycle columns. Creating a revision bumps that counter, so a revoke that was prepared against an older connector state fails with 412. (3) `ConnectorRevision.config` is the `manifest` column and `manifest_hash` and `config_hash` are SHA-256 digests computed by the API. `adapter_fingerprint` is `registered:<protocol>:v1` and `trust_state` is `UNVERIFIED` until the validation workflow runs.
**Consequences.**
- Positive: every route in the contract has a handler that matches the committed grants, and no migration is edited by the handler task.
- Negative: removing a capability from a draft is unavailable until the grant exists. The ETag of a connector revision is shared with its connector.
**Rejected alternatives.** Replacing the whole draft by a new row (breaks the stable `revision_no` and the draft ETag). Editing migration 0003 in the handler change (the migration owner owns it). A per-revision counter column (needs a migration and a column the contract does not expose).
**Verification.** `tests/integration/api/test_contracts.py`, `tests/integration/api/test_connectors.py`, `tests/contract/test_api_conformance.py`.
**Revisit trigger.** The migration owner adds the DELETE grant, then the 501 is removed.
---
## ADR-28 Handler decisions for the second operation group (profiles, run reads, audit, administration, feedback)
**Status:** Accepted (process).
**Context.** The remaining P0 operations of API_CONTRACTS section 5 meet the committed migrations (0001 to 0004) and need a few clarifications that the contract text leaves open. This ADR lists each one. No migration is edited by the handler task. Needs that a migration must meet are listed in `docs/interface-requests/api-handlers-g2.md`.
**Decision.**
1. Model profiles and prompt versions (API-030..033). A version is created `APPROVED`, as policies are (no contract route approves one). A name that exists and a request without `base_version_no` answers `409 DUPLICATE_NAME`. A stale `base_version_no` answers `409 REVISION_CONFLICT`. API-033 lists the same two 409 codes as API-031. A profile without structured output answers `422 MODEL_UNSUPPORTED` (ERR-080). A prompt `template_ref` is an `ACTIVE` artifact of kind `PROMPT_TEMPLATE` or `ATTACHMENT` with content type `text/plain`, because the upload route (API-101) creates only `INPUT_FILE` and `ATTACHMENT`.
2. Run reads (API-046..048). An action view carries no arguments. `destination` is the capability descriptor's `destination` or its key, and `resource_versions` are the resources bound by the latest approval. `GET /v1/runs/{id}/artifacts` lists the artifacts the run produced (`source_run_id`) and the input artifact it was admitted with.
3. Context Inspector (API-047). The stored envelopes hold more than `ContextEnvelopeView` listed: the dependency vector, the budget ledger, sanitization counters, the destination class, the estimator, retrieval decisions and the model calls that used the envelope. The view gains these additive response fields: `dependency_revisions`, `budget` (`ContextBudgetView`), `sanitization`, `destination_class`, `estimator` and `model_calls` (`ContextModelCall`, with `Usage`). `ContextNote.kind` gains `RETRIEVAL`. A retrieval note shows the method and counts, never the query text. A usage figure the provider did not report is `UNKNOWN` with a null value. Existing fields are unchanged, so a consumer of the earlier shape keeps working. The frontend schema regenerates from `contracts/openapi.json`.
4. Reconcile (API-055). The request answers `202` after it writes one `reconciliations` row (PERSISTED) and one `START_RECONCILIATION` outbox row (workflow ID `recon:<tenant>:<action>:<request_no>`, `ref_id` is the request). It never changes the action. `RECONCILIATION_NOT_ALLOWED` (409) covers an action that is not `OUTCOME_UNKNOWN` and a `CONFIRM_*` request without evidence. A second request while one is open answers `STATE_CONFLICT`. The run requester and the approval maker cannot attest (`SELF_ATTESTATION_FORBIDDEN`, A2-18). `rf_api` has no `FOR UPDATE` on `action_proposals`, so the revision check is a plain read and a concurrent duplicate loses on the unique request number.
5. Artifacts (API-100, API-101). A download is always `application/octet-stream` with `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff` and `X-Checksum-SHA256`. It re-checks the stored checksum and answers 500 `INTERNAL_ERROR` on a mismatch (DATA-ART-03). It is audited as `artifact.downloaded`, and a metadata read is not. An upload is a multipart form or a raw body. A raw body takes its type from `Content-Type` (allowlist only), with kind `ATTACHMENT` and sensitivity `CONFIDENTIAL`. The bytes must fit the declared type (UTF-8 text without NUL, parsable JSON, a PDF signature). The hard cap of one artifact is 8 MiB (DATA-ART-06) and a workspace quota can only lower it. A workspace whose artifact quotas are NULL cannot upload (429 `QUOTA_EXCEEDED`, DATA-ART-02). The request body limit of the middleware is raised for `POST /v1/artifacts` only.
6. Audit (API-090..092). A query returns the sanitized audit fields, drops any top-level `value`, `secret`, `password`, `token` or `api_key` key of `data` at read time and writes its own `audit.queried` row. `audit_exports` has no `format` column, so the request is stored in the `filter` column as `{"criteria": ..., "format": ...}`. No worker job produces the export file (the outbox has no kind for it and `rf_worker` cannot discover the requests of a tenant). The export stays `REQUESTED` and reads as `EXPIRED` once `expires_at` passes. It never reads as `RUNNING` or `READY` unless the producing role wrote that state.
7. Memberships (API-110..112). A membership is a role label and a status. It grants nothing (SEC-11): a new member authenticates and is denied everything until grants exist. `role_key` is one of the keys of `application/provisioning/roles.py` (`operator`, `reviewer`, `integration_engineer`, `auditor`). The request's principal reference must name the configured issuer, and a principal that does not exist yet is created as an ACTIVE `HUMAN`. A principal with an ACTIVE membership answers `409 DUPLICATE_NAME`. The maker and checker roles cannot be held together (SEC-27, `422`). A revoked membership is final (`422`) and its sessions end at once. Create and update bump the tenant revocation epoch. The revision check of `PATCH` is `If-Match` on the membership revision.
8. Workspace settings (API-115, API-116). One revisioned row per tenant, created by provisioning (a missing row answers `404`). `PATCH` merges the named quota keys (an explicit `null` clears a quota). It replaces `run_budget_ceilings` and `retention_days` as whole maps when they are present. An empty body is `422`. Bounds beyond the contract: one artifact is at most 8 MiB (the hard cap of DATA-ART-06) and cannot exceed the total quota, and a ceiling is a decimal that is not negative. Retention days are 1 to 3650 (the contract range).
9. Operations (API-093, API-003). The summary reports only figures `rf_api` can read, over the window it states (default `24h`, from 1 minute to 31 days, else `422`). `sample_count` is the number of runs created in the window. A figure with nothing to measure (a percentile without latency rows, a ratio without a denominator, a token sum without reported usage) is `null` with state `UNKNOWN`, never zero. The outbox and the reconcile queue report `UNKNOWN` depth because `rf_api` can only insert into them. `recovery_status.pending_reconciliations` counts actions in `OUTCOME_UNKNOWN` and open reconcile requests. Nothing is cached (`freshness.max_age_seconds` is 0). The health detail lists the components the API process can probe (database, schema, connectors, recovery mode) and reports the workflow engine, the model gateway and the relay as `unknown`, because their own processes probe them. It writes `ops.health_detail_read`.
10. Feedback (API-080..082). The API runs no Presidio (ADR-16), so it screens the text deterministically (`application/feedback/screen.py`: emails, phone numbers, card numbers that pass the Luhn check, IBANs, national IDs, long digit runs, API keys, JWTs, secret assignments, private keys, long hex strings). A hit answers `403 PRIVACY_BLOCKED`, which is the status of ERR-051. API-080 listed `422` for it, so its status text now reads `201, 403 PRIVACY_BLOCKED, 422`. The refused text is never stored or echoed, and the audit row `feedback.submitted.blocked` holds categories and counts only. A stored annotation is `sanitized = false` and `PENDING`. A reviewer other than the submitter accepts (optionally with a cleaner text, screened the same way) or rejects, and only an accepted annotation is marked sanitized. The submitter reviewing their own feedback answers `403 SELF_APPROVAL_FORBIDDEN`. The reason of a review is kept in the audit row because the table has no column for it.
**Consequences.**
- Positive: every operation of the group is served by a handler that matches the committed grants.
- Negative: see the interface requests for what the schema cannot yet provide.
**Rejected alternatives.** Editing a migration in the handler change (the migration owner owns it). Inventing a second contract (the contract stays `docs/API_CONTRACTS.md`, regenerated by `scripts/gen_openapi.py`).
**Verification.** `tests/contract/test_api_conformance.py` and `tests/integration/api/test_*.py`.
**Revisit trigger.** A migration or a contract change that touches one of the points above.
## ADR-29 Deterministic execution mode for published contracts
**Status:** Accepted (owner instruction: complete one real workflow, with a narrowly scoped change).
**Context.** A run reaches its steps through the planner: with no steps, `RunWorkflow` calls the model. The settlement reconciliation of the example application is fully deterministic (ADR-21): read two inputs, match with `compute.match_records`, compare with the baseline. The planner added a model call that the business result does not need and that cannot be replayed without a provider key. `_UnboundShadowState` still refused every shadow read, and no step persisted the business outputs of a read.
**Decision.**
1. Opt in by the contract. `contract_revisions.step_graph` carries `execution_mode: "deterministic"` and a `deterministic` block (`application/shadow/plan.py`): the capability keys of `file`, `query` and `match`, the approved named query, the baseline format (the mapping from baseline categories to candidate categories), the digest fields, the field names, `tolerance` (a decimal string), `max_rows`, `explain` and `exact_fields`. A missing key means the planner path, unchanged. Any other `execution_mode`, or a malformed block, fails the run closed with `DETERMINISTIC_PLAN_INVALID`. A contract that needs AI planning is never turned into a deterministic one.
2. Steps come from the stored step graph, once. When no step is ready, the patched branch of `RunWorkflow` (`workflow.patched("run-deterministic-plan")`) calls `run.deterministic_plan`. It writes plan revision 1 (`created_by_kind` is `PLANNER` because the column allows no other value for a plan that no operator wrote, and `plan.source` says `deterministic_contract`) and three steps with `expected_versions.deterministic_role`: INPUTS (kind READ), COMPUTE (READ) and COMPARE (VERIFY). They run through the existing `run.execute_step`, so reservation, settlement, events, pause, cancel, deadline and the terminal rules are those of every run. Histories recorded before the marker replay on the old path (`tests/fixtures/histories`, plus the new `run_deterministic.json`).
3. Every step loads its binding again from stored state (`worker/activities/shadow_binding.py`): the published revision, the approved current policy version (and its `dependency_versions` row), the requester's active membership and `capability:read` and `connector:read` grants minus `run_capability_revocations`, the latest connector revision of each capability in VALIDATED or SHADOW_READY, no REVOKED dependency, and the run's inputs from `runs.input_refs`. A revocation or a newer connector revision therefore stops the run at the next step boundary. The Forge registry is built from those stored descriptors and manifests. A file root is a logical name that the operator maps to a directory (`RELAYFORGE_FILE_ROOTS`), so a manifest never names a path. The unbound state is gone from the worker. `shadow.run_comparison` loads the same binding (`spec_ref` is a run id), and an unsupported protocol, a missing root or a missing grant refuses with a typed code.
4. Persistence is idempotent and carries provenance. Each output is an artifact whose id derives from (tenant, run, name): the first write wins, a retry returns it, and a read verifies `checksum_sha256`. The INPUTS step stores the privacy-filtered baseline, settlement, snapshot and ledger rows, the COMPUTE step stores the candidate with the hash of its exact arguments, and the COMPARE step runs `run_shadow` over those stored values, so both sides of the comparison saw the same snapshot and nothing is read twice. Audit rows and run events carry a transition key (once per logical event). History holds ids and status only.
5. Results. DISAGREEMENT and AGREEMENT complete the run. INCONCLUSIVE (changed input, truncated or altered input, a refused read) ends it FAILED with `SHADOW_INCONCLUSIVE` and the stored report with the reason codes. The run never claims a verdict it does not have.
6. Privacy. The Forge output filter is Presidio. A natural-language model reads `168400.02` as a phone number, so masking would corrupt the business result. The contract declares `exact_fields` (column and key names). `StructuredFieldFilter` scans every other string, parses file bodies by suffix and returns a body byte for byte when no scanned cell changed. A scanned cell that is masked changes the body, the content hash no longer matches, and the comparison is INCONCLUSIVE (`INPUT_ALTERED`). The declaration is stored in each artifact. An empty list leaves everything to Presidio.
7. AI explanation is a separate, optional step. It exists only when `explain` is true: a PLAN-kind step with role EXPLAIN runs `shadow.explain_unmatched` over the stored report, after the deterministic steps and before `run.finish`. Without a provider the step ends SKIPPED with `MODEL_UNAVAILABLE` in the audit row. It is never DONE, never changes the outcome and never invents text.
8. Validation of the credential-free protocols. FILE and BUILTIN revisions had no validation target and could not reach SHADOW_READY, so a contract could not be published against them. `validation_local.py` runs every required check against the real adapter through the same Forge path (a timeout is observed with `wait_for`, a byte or record limit with a tight adapter, least privilege by Forge refusing a WRITE registration). Their revisions declare `read_secret_ref.provider = none`, and `_read_only_surface` requires that for these protocols instead of a credential.
9. Policy vocabulary. The API stores policy data classes upper case (`INTERNAL`). The evaluator compares `DataClass` lower case, so an API-created rule never matched. `policy_from_rules` lower-cases them.
**Consequences.**
- Positive: the settlement reconciliation runs on a real Temporal worker with no model call, against the real legacy database and files, with persisted, hashed, audited and independently checked results. Existing planner contracts, histories and tests are unchanged.
- Negative: contracts that declare `exact_fields` accept that PII inside those fields is not detected. An operator reviews the list at publication. Capability rows still come from provisioning (amendment 1). A worker that runs the new workflow code without the new activities retries until it is registered, so the worker registry (`worker/registry.py`) is the only place that lists them.
**Amendments (wave 2).**
1. HTTP carries the plan. The API `StepGraph` has two optional fields, `execution_mode` (`planner` or `deterministic`) and `deterministic` (`DeterministicBlock`, API_CONTRACTS section 4.1). A contract is drafted with `POST /v1/contracts` and published with `POST /v1/contracts/{id}/publish`. `ContractStore` validates a deterministic plan with the parser of the run (`parse_plan`) and checks that the plan's capability keys are capabilities of the contract. A malformed plan answers `422 VALIDATION_FAILED` with `DETERMINISTIC_PLAN_INVALID` at publication. The run still fails closed on a revision that was published before this check.
2. READ capabilities have one writer. `application/connectors/capabilities.py` (`CapabilityService`, stored by `infrastructure/db/capability_store.py`) derives the descriptor from the manifest of the exact connector revision (`config.capability`) and inserts one READ capability (version 1, `credential_class` READ). The validation target needs the stored capability, so the row is written while the revision is REGISTERED. A contract can use it only after the revision is VALIDATED or SHADOW_READY (`ContractStore`). A later call returns the stored row. No API route writes capabilities. Provisioning and the journey test both use the service.
3. The demo and CI workspaces build the business workflow through the stores behind the API (`application/provisioning/settlement_workflow.py`, `infrastructure/provisioning/workspace_steps.py`): the integration engineer registers the connectors, creates the approved versions and drafts the contract, a resource-scoped publisher publishes it, and the operator admits the shadow run (`ensure-demo-workspace --start-shadow-run`). The worker executes the run. The command waits (bounded) for validation and reports the real state when it is not finished. The integration engineer role gained `profile:write`, `policy:write`, `privacy:write` and `artifact:write` for this. It still holds neither `contract:publish` nor `run:create`.
4. The worker binds `PgPolicyEvaluator` for dispatch. The WRITE gate (ADR-22) stays closed, so `dispatch.action` is not registered and the evaluator decides nothing for a write.
5. Round B (privacy and runtime). `exact_fields` exempt declared scalar leaf values only, never a container, and
   containers and free-text names are refused. Structural envelope names are exempt at the top level of the
   known adapter envelopes only. The CSV header row is scanned. Publication needs an approved privacy version
   with an `EXACT_FIELD` rule per name (the revisit trigger below is partly taken: the contract still carries
   the list, the privacy version approves it). A deterministic contract with planner steps, a planning
   context, an approval requirement or a non-READ capability is refused at publication and at run time.
   `run.execute_step` retries at most five times and never for stored-data faults, which end the step with a
   typed code (`workflow.patched("run-bounded-step-retry")`). A failed explanation ends its step SKIPPED
   (`workflow.patched("run-explain-skip")`, activity `run.deterministic_skip_explain`). The explanation
   artifact id derives from (tenant, run, step). TOOL_CALLS is charged per read (INPUTS 4, COMPUTE 1). Derived
   artifacts are at least CONFIDENTIAL and at least as strict as their inputs. A FILE manifest must declare
   `max_bytes` up to a 16 MiB ceiling (engineering default, owner decision pending). The demo steps run as
   `rf_api`.

**Rejected alternatives.**
- A second execution engine or a separate workflow type for deterministic runs: rejected, it duplicates the pause, cancel, budget and recovery rules that `RunWorkflow` already owns.
- Calling the planner and ignoring its answer: rejected, it adds a model dependency and a failure mode the result does not need, and it hides which mode ran.
- Putting the comparison in one activity that reads, computes, compares and returns the report to history: rejected, the report is a business payload (REC-W-02) and a crash would repeat the reads against a source that may have changed.
- Disabling the privacy filter for deterministic runs: rejected (INV-05). The declared exact fields are the narrowest exception that keeps the numbers intact.
**Verification.** `tests/integration/journey/test_deterministic_shadow_journey.py` (real Temporal, PostgreSQL, API, Presidio, example database and files; oracle `evals/tools/oracle.py`; changed ledger, changed file, revoked grant, invalid plan, planner contract, cancel, worker kill and resume), `tests/reliability/run` (replay of the recorded histories), `tests/unit/worker/test_deterministic_plan.py`, `tests/unit/worker/test_shadow_privacy.py`.
**Revisit trigger.** A second deterministic workflow needs a different step shape. The privacy version (`classification_rules`) can drive `exact_fields` instead of the contract. A write step is added to a deterministic contract.
---
## Open issues for review

| ID | Issue | H§ reference |
|---|---|---|
| OI-01 | The handoff header says the architecture baseline is "approved for handoff" and H§20 says the independent EGM gate is "pending, mandatory" and that no implementation begins until critical issues are resolved. ADR-13 treats the handoff as the approved design. The two statements need an owner clarification of what "approved" covers. | H§20 header and gate, H§0 |
| OI-02 | H§2 names `@earendil-works/pi-ai` and H§19 links to `earendil-works/pi`. Behaviour and the pinned version are unverified until SPK-01. ADR-03 depends on them. Pre-spike facts reported by A1-18 from the npm registry entry (candidate, not pinned): version 1.7.0, MIT licence, repository `earendil-works/pi`, Node engines `>=22.19.0`, dependencies include `@earendil-works/pi-telemetry` and provider SDKs. SPK-01 inspects `pi-telemetry` for network behaviour and requires a Node base image of 22.19.0 or later. | H§2, H§19, H§16 phase 0 |
| OI-03 | H§2 ADR-12 says evaluation does not authorize individual actions, but H§12 says an activation allows a bounded workflow. The boundary between "bounded workflow allowed" and "action authorized" is stated in RF-04 (activation never replaces approval). Confirm that the phrase in H§9 ("Activation allows a bounded workflow") is the intended wording. | H§2, H§9, H§12, RF-04 |
| OI-04 | H§2 ADR-04 says "no Redis" and "no Kafka" while H§7 requires bounded queues and backpressure. The handoff does not say where rate limiting state lives. Assumed: PostgreSQL and in-process limits per replica, which may not give exact cross-replica limits. | H§2, H§7 |
| OI-05 | H§2 ADR-09 and H§6 require erasure and retention, while object storage is deferred. Backup and Temporal history retention vs erasure is acknowledged in H§6 but has no procedure. Owner: DEPLOYMENT.md and SECURITY.md. | H§6, H§13, H§2 |
| OI-06 | ADR-14 vendors third-party content (Apache-2.0). H§0 says to disclose pre-existing work and H§3 lists `THIRD_PARTY_NOTICES.md`. The notice entry and a check that the vendored content equals the pinned commit are not yet defined. | H§0, H§3, H§20 |
| OI-08 | ADR-11 says pgvector only if "measured retrieval benefit". No measurement method or threshold exists. | H§2, H§6 |
| OI-09 | ADR-08 says GenAI semantic conventions are version-sensitive. H§19 says to version conventions but no pinned version exists. Resolve in TRD. | H§13, H§19 |
| OI-10 | The handoff gives no recorded alternatives for ADR-02, ADR-07 (beyond the assumed SDK), ADR-08 and ADR-10 apart from those quoted above. This document records "none recorded in handoff" instead of inventing alternatives (RESOLUTION, A1-15: limited fix). Alternatives for ADR-15 to ADR-22 come only from RESOLUTION and the Round A reports. | H§2 |
| OI-11 | H§17 and H§14 refer to "Testcontainers" and H§2 does not list it among frozen technologies. It is a test tool, not a runtime dependency. Treated as allowed under H§14. | H§14, H§2 |

| OI-12 | ADR-16 keeps workers and the database off non-internal networks (D-A01), but the decisions do not say how worker connector destinations and the API's JWKS fetch reach the outside. A1-01 point 3 suggests allowlisting proxies for them. DEPLOYMENT owns the answer. | H§9, H§2 |
| OI-13 | ADR-20 uses a symmetric signing secret for the gateway token. Secret rotation procedure and where the secret is mounted (SecretResolver, D-A11) are specified in SECURITY and DEPLOYMENT. | H§9 |

Closed in Round A: OI-07 (CI runner memory) by D-A07, which names GitHub-hosted runners (16 GB for public repositories) once the owner authorises the repository. ADR-15 moved from Proposed to Accepted by D-A06. A1-09 is closed by ADR-16, ADR-19 and ADR-20. The "ADR required" phrases in TRD, HLD and DEPLOYMENT for the proxy, identity provider, egress control and service authentication should cite ADR-20, ADR-19 and ADR-16 (edits owned by CA-2). Not covered by an ADR: Temporal worker versioning mechanism, backup encryption and key custody, TLS certificate source (also listed in A1-09). They stay with TRD and DEPLOYMENT, and RESOLUTION made no decision on them.

## Cross-references
- Round A: [reviews/round-A/RESOLUTION.md](reviews/round-A/RESOLUTION.md) (D-A01..D-A23). ADR-15..ADR-22 cite the decision IDs above.
- Handoff: H§2 (primary), H§0, H§1, H§3, H§5..H§9, H§12, H§13, H§14, H§15, H§16, H§19, H§20.
- README.md: INV-01..INV-20, SPK-01..SPK-08, ID ownership, ADR rules.
- TEST_STRATEGY.md: T01..T28, TS-CH01..CH10, TS-PB01..PB08.
- EVALUATION_SPEC.md: EVAL-22..EVAL-28 (activation manifest, gates), EVAL-M05, OI-01, OI-03.
- TRD.md: spike results and version pinning. HLD.md: components and topology. LLD.md: STM, DSP, OBX, REC. DATA_MODEL.md: RLS and tables. SECURITY.md: SEC and THR. DEPLOYMENT.md: Compose profiles, backup. SRD.md: NFR targets. REQUIREMENTS_TRACEABILITY.md: ADR to test mapping. `.kiro/egm/upstream`: vendored personas (ADR-14).

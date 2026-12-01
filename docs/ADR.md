# RelayForge architecture decision records

Source: H§2 (frozen technology and boundaries), with H§0, H§3, H§5..H§9, H§12, H§15, H§16, H§20.
Handoff: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md). Document map: [README.md](README.md).
This document owns `ADR-01..ADR-12` (elaboration of H§2) and `ADR-13` onward.
Rule from H§0 and H§16: the handoff wins until an ADR records an approved change. The engineering owner accepts changes only with an ADR and tests. A spike failure stops the affected path and leads to a proposed ADR, never a silent replacement (H§16 phase 0).
Status vocabulary: Accepted (from the handoff), Accepted (process), Proposed - needs owner decision.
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
| ADR-15 | Resource-constrained local topology if SPK-08 fails | Proposed - needs owner decision | SPK-08, T26 |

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

**Rejected alternatives.** H§2 records none. H§3 rejects a generic mega-service, inheritance hierarchies, a service locator and duplicated DTOs without reason, and those apply as design constraints within this decision.

**Verification.** T01 (import-linter and adapter substitution), SPK-03 (PostgreSQL, Alembic, RLS through the connection pool), OpenAPI and generated client contract tests.

**Revisit trigger.** A measured need to split a module into a separate service; SPK-03 failure; a framework limitation that forces domain imports.

---

## ADR-03 Isolated Pi model gateway, proposal only

**Status:** Accepted (H§2).

**Context.** The model must never be an execution controller (INV-01). A tool loop inside the model layer would create a second agent loop and could reach connectors. The model layer needs strict structured output and token accounting (H§5, H§6).

**Decision.** An isolated Node and TypeScript service using `@earendil-works/pi-ai`. The gateway accepts only a sanitized context envelope and an approved model profile and returns a structured proposal or a typed failure with actual usage. It has no coding-agent shell, no filesystem access, no connector credentials, and may reach only its configured model endpoint, not the database, Temporal, arbitrary URLs or connectors (H§9). Pi Agent Core's tool loop is not used as an execution controller. The gateway is called only by trusted workers. Strict Pydantic validation in Python runs independently of provider structured-output features (H§5). The actual SDK and provider version, and strict proposal behaviour, are verified before use.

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

**Decision.** Temporal OSS with the Python SDK is the only durable scheduler and control-flow authority. Workflow code is deterministic and uses SDK time and IDs. All database, model, policy-with-I/O, randomness, external-time and connector interactions are in activities. History stores opaque IDs and sanitized bounded results. Continue-As-New runs at safe checkpoints only and carries pending command and dedupe references with a stable application run ID. Workflow changes are protected by replay tests and versioned workers (H§7). A namespace is not a substitute for tenant authorization (H§9).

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

## ADR-15 Resource-constrained local topology if SPK-08 shows the host (7.9 GB RAM) cannot run the full stack

**Status:** Proposed - needs owner decision.

**Context.** The development host has 7.9 GB RAM. The full stack contains FastAPI, a Python worker, the Node reasoning worker, Temporal services, PostgreSQL with separate application and Temporal databases, the example service and database, the frontend, optional telemetry, Presidio models and (in tests) Testcontainers and a browser (H§2, H§15). SPK-08 measures memory, CPU and disk and verifies the hosting path (H§16 phase 0). No measurement exists yet. This ADR applies only if SPK-08 shows the full stack does not fit. H§15 says that if the budget is insufficient, choose authorized local self-hosting with safe public demo ingress or verified free infrastructure, not a fake live URL, and prefer no new spend. No paid provisioning without owner approval.

**Decision.** None yet. Options are listed without a recommendation:

1. Staged local profiles: run the stack in smaller Compose profiles (for example core runtime, then example and browser tests separately), keeping every component but not all at once.
2. Reduce footprint inside the same architecture: lower worker and pool sizes, smaller or lazily loaded Presidio models, fewer replicas, tighter container resource caps, and run the frontend as static files only. All architecture boundaries and INV rules stay.
3. Use a separate host for part of the stack (for example CI runner or another authorized machine) for tests and the demo, with local development on a reduced profile.
4. Authorized local self-hosting of the demo with a safe public ingress, as H§15 permits.
5. Verified free hosting infrastructure, after checking terms, sleep or ephemeral storage limits, TLS and lifetime through judging (H§15).
6. Paid hosting. Requires owner approval (H§15).
7. Run heavy suites (chaos, performance, full Playwright) only in CI and scheduled jobs, with a reduced PR suite locally.

Constraints that hold for every option: no HA claim; no mock behaviour in production modules; no removal of a Temporal, PostgreSQL or Pi component to save memory without a new ADR; the safety suite is not reduced (H§16: never ship an unsafe write path); no second orchestration framework (INV-02).

**Consequences.** Not assessable until the option is chosen. Each option shifts risk differently: options 1, 2 and 7 trade speed and local coverage; options 3 to 6 trade cost, availability and demo reliability.

**Rejected alternatives.** None recorded. Replacing Temporal or PostgreSQL with lighter substitutes is excluded by ADR-04, ADR-05 and H§0 unless a new ADR is approved.

**Verification.** SPK-08 results (peak memory, CPU, disk, startup time) from the performance plan (TEST_STRATEGY.md section 9), and T26 (clean-clone deployment) on the chosen topology.

**Revisit trigger.** SPK-08 completes: if the full stack fits with margin, close this ADR as not needed. If not, the owner chooses an option and records the decision here.

---

## Open issues for review

| ID | Issue | H§ reference |
|---|---|---|
| OI-01 | The handoff header says the architecture baseline is "approved for handoff" and H§20 says the independent EGM gate is "pending, mandatory" and that no implementation begins until critical issues are resolved. ADR-13 treats the handoff as the approved design. The two statements need an owner clarification of what "approved" covers. | H§20 header and gate, H§0 |
| OI-02 | H§2 names `@earendil-works/pi-ai` and H§19 links to `earendil-works/pi`. Package existence, version and behaviour are unverified until SPK-01. ADR-03 depends on them. | H§2, H§19, H§16 phase 0 |
| OI-03 | H§2 ADR-12 says evaluation does not authorize individual actions, but H§12 says an activation allows a bounded workflow. The boundary between "bounded workflow allowed" and "action authorized" is stated in RF-04 (activation never replaces approval). Confirm that the phrase in H§9 ("Activation allows a bounded workflow") is the intended wording. | H§2, H§9, H§12, RF-04 |
| OI-04 | H§2 ADR-04 says "no Redis" and "no Kafka" while H§7 requires bounded queues and backpressure. The handoff does not say where rate limiting state lives. Assumed: PostgreSQL and in-process limits per replica, which may not give exact cross-replica limits. | H§2, H§7 |
| OI-05 | H§2 ADR-09 and H§6 require erasure and retention, while object storage is deferred. Backup and Temporal history retention vs erasure is acknowledged in H§6 but has no procedure. Owner: DEPLOYMENT.md and SECURITY.md. | H§6, H§13, H§2 |
| OI-06 | ADR-14 vendors third-party content (Apache-2.0). H§0 says to disclose pre-existing work and H§3 lists `THIRD_PARTY_NOTICES.md`. The notice entry and a check that the vendored content equals the pinned commit are not yet defined. | H§0, H§3, H§20 |
| OI-07 | H§2 ADR-10 says GitHub Actions. The hosted runner's memory and the CI time budget are not measured, which affects the Testcontainers and Playwright plan (TEST_STRATEGY.md OI-03, OI-10). | H§2, H§14 |
| OI-08 | ADR-11 says pgvector only if "measured retrieval benefit". No measurement method or threshold exists. | H§2, H§6 |
| OI-09 | ADR-08 says GenAI semantic conventions are version-sensitive. H§19 says to version conventions but no pinned version exists. Resolve in TRD. | H§13, H§19 |
| OI-10 | The handoff gives no recorded alternatives for ADR-02, ADR-07 (beyond the assumed SDK), ADR-08 and ADR-10 apart from those quoted above. This document records "none in handoff" instead of inventing alternatives. | H§2 |
| OI-11 | H§17 and H§14 refer to "Testcontainers" and H§2 does not list it among frozen technologies. It is a test tool, not a runtime dependency. Treated as allowed under H§14. | H§14, H§2 |

## Cross-references

- Handoff: H§2 (primary), H§0, H§1, H§3, H§5..H§9, H§12, H§13, H§14, H§15, H§16, H§19, H§20.
- README.md: INV-01..INV-20, SPK-01..SPK-08, ID ownership, ADR rules.
- TEST_STRATEGY.md: T01..T28, TS-CH01..CH10, TS-PB01..PB08.
- EVALUATION_SPEC.md: EVAL-22..EVAL-28 (activation manifest, gates), EVAL-M05, OI-01, OI-03.
- TRD.md: spike results and version pinning. HLD.md: components and topology. LLD.md: STM, DSP, OBX, REC. DATA_MODEL.md: RLS and tables. SECURITY.md: SEC and THR. DEPLOYMENT.md: Compose profiles, backup. SRD.md: NFR targets. REQUIREMENTS_TRACEABILITY.md: ADR to test mapping. `.kiro/egm/upstream`: vendored personas (ADR-14).

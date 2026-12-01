# RelayForge v1.0 — approved product direction and implementation handoff

**Status:** architecture baseline approved for handoff; implementation, security, deployment and benchmark claims remain unverified.  
**Prepared:** 2 December 2026 (IST) | **Audience:** Kiro Crew, engineers, independent reviewers, future maintainers.  
**Single source of truth:** this document. Native Kiro specs must derive from it; resolve conflicts here using a recorded ADR before editing dependent specs. Product name is a working name; confirm availability and licence before publication.

## 0. Crew execution contract (read first)

Build a real, open-source, browser-first, API-first, self-hostable enterprise AI enablement platform. Do not build an unrestricted coding agent, fake demo dashboard, chatbot wrapper or universal replacement for enterprise systems. Preserve all architecture boundaries below. Prefer complete verified vertical slices to partially working screens. Every MUST is a requirement; SHOULD is a design default; LATER is explicitly not a release claim. Do not silently reduce MUSTs, substitute mocked production behavior, weaken permissions, or add a second orchestration framework. Record blockers and obtain owner approval for material deviations. Choose pinned compatible versions through executable spikes; no invented SDK method names. No employer code, records, credentials, runbooks or client identifiers. No secrets in repository, including `.kiro`, logs, commits or screenshots. Use only authorized public or isolated example data.

Kiro must first generate native requirements/design/tasks and steering from this document, run independent fresh-context EGM reviews (see §20), then implement in dependency order. Kiro Crew development agents are not runtime agents. Use actual Kiro features and retain their evidence. The project must be newly created in the eligible period; do not clone previous personal products. Reuse properly licensed standard dependencies and disclose other pre-existing work. No competition branding in the product/core architecture; keep submission-specific evidence in `.kiro` and a development/submission note.

## 1. PRD — product, audience and differentiation

**Pitch:** Integrate. Validate. Execute. Prove. RelayForge enables enterprises to introduce governed AI into existing legacy and modern business workflows without replacing their core systems. Customers register scoped capabilities, describe business contracts, run bounded AI workflows, compare outcomes against independent assertions and baseline workflows, and activate specific actions only with current validated evidence. It provides human supervision, durable execution, verifiable receipts, privacy, context efficiency and operational visibility.

**Users:** integration engineer (onboards tools and tests contracts), workflow owner (configures goals, business invariants and versions), operator (starts/steers runs), independent reviewer (approves exact actions), security administrator (sets policies and grants), auditor (reads evidence), platform operator (health, incidents, deployment), service account (API integration). Roles may be configured but permissions must be separately scoped to tenant, resource and action. No shared privileged demo identity. Roles do not replace resource checks.

**Problem:** existing SQL/stored procedures, batch files, APIs and ticketing workflows have divergent formats, privacy obligations and operational controls. A model cannot be trusted to directly operate these systems. Enterprise adoption needs repeatable onboarding, measurable outcomes and predictable failure semantics.

**Differentiating workflow:** Connect → Validate → Shadow → Activate. These mechanisms individually exist in other projects; do not claim first-of-kind. Demonstrate the combination of executable versioned enterprise contracts, deterministic business-outcome comparison and activation bound to current evidence. Compare existing alternatives fairly (Temporal, Microsoft Agent Governance Toolkit, agentgateway and Pi); use dependencies rather than reinvent their functions. RelayForge adds workflow adoption and governance, not a replacement for them. Distinct from prior personal TriagePilot (incident investigation), FuseRail (release control), IntentLock (transactions), AIGym (evaluation), MandiVoice (voice) and VayuShield (domain grounding).

**Primary demonstration:** independent financial settlement reconciliation example. File adapter reads settlement input; approved SQL query reads operational records; deterministic decimal arithmetic identifies unmatched records; Pi explains verified results and proposes next approved capability. Compare baseline and AI-assisted results with independent expected outcomes. Human reviews exact sanitized exception-ticket payload; executor uses a real API against an authorized isolated ticket service/repository and verifies receipt. Show blocked unauthorized access, approval pause/resume, worker restart, updated value invalidating approval, connector contract change invalidating activation, and browser reconnection. Use a separate example database/service and synthetic customer identifiers clearly labeled as synthetic; optional public SEC fails-to-deliver files are aggregate securities data, not customer transaction ground truth. Never use actual employer/client systems. Example data is not a core runtime dependency.

**Release discipline:** P0 is one fully working end-to-end workflow, all safety invariants on implemented paths, real SQL/file/REST integration, Pi, Temporal, current-state and evidence lifecycle, functional UI, CI, reproducible deployment. MCP is a P0 interface with a working narrowly scoped read-only integration if the spike succeeds; otherwise explicitly report it as incomplete and do not expose a fake enabled connector. All menu areas below are part of product scope; implement their minimum functional slice first. P1 extends functionality (Python SDK packaging, signed webhooks, richer authoring, evaluation replay, model fallback, optional pgvector, independent network connector worker). P2 includes enterprise SSO lifecycle/SCIM, advanced multi-region deployment, object storage, connector marketplace and additional domain integrations. Do not claim unbuilt features. If P0 cannot be safely completed, release only verified capabilities, disclose missing ones, and obtain owner decision; never waive security gates.

## 2. ADRs — frozen technology and boundaries

| ID | Decision | Rationale / rejected alternative |
|---|---|---|
| ADR-01 | React + TypeScript + Vite static frontend, Tailwind, shadcn/ui/Radix, React Flow, TanStack Query/Table, Recharts, Motion, Lucide; REST + SSE | No frontend orchestration, no heavy desktop client, no WebSocket unless bidirectional need is proven. Lazy-load graphs/charts. |
| ADR-02 | Python FastAPI, Pydantic, OpenAPI, SQLAlchemy/Alembic, PostgreSQL | Modular monolith, API and workers run separately from same code. Domain does not depend on web/DB frameworks. |
| ADR-03 | Isolated Node/TypeScript Pi model gateway using `@earendil-works/pi-ai` | Pi Agent Core has a tool loop; do not use it as another execution controller. No coding-agent shell, filesystem or connector credentials. Verify actual SDK/provider version and strict proposal behavior. |
| ADR-04 | Temporal OSS + Python SDK | Durable orchestration/history/signals/activities, not custom scheduler. Rejected DBOS for initial release because distributed recovery/licensing constraints require verification; no LangGraph, CrewAI, ADK, Kafka or Redis. Temporal has operational overhead; measure before committing public hosting. |
| ADR-05 | PostgreSQL application Run Store and separate Temporal database(s) | Temporal is authoritative for control flow; application DB for business records, action receipts and UI projection. No dual master or process memory truth. |
| ADR-06 | Presidio analyzer/anonymizer in trusted Python worker + data minimization and deterministic DLP | PII detection imperfect; never treat it as universal protection. |
| ADR-07 | Forge = internal connector subsystem, not assumed third-party Forge SDK | Native Python ports plus approved remote/MCP adapters. Scoped capabilities rather than arbitrary tools. |
| ADR-08 | OpenTelemetry traces/metrics + durable business audit events | Separate sampled telemetry from unsampled audit. No hidden reasoning or raw PII logging. |
| ADR-09 | Bounded PostgreSQL artifact storage for first release, replaceable port | No extra object store initially; large data outside Temporal history, enforce quotas; object store P1/P2. |
| ADR-10 | Hexagonal Architecture + SOLID, Docker Compose, GitHub Actions | Reproducibility, not HA claim. No Kubernetes requirement for submission. |
| ADR-11 | PostgreSQL full-text search initially, optional pgvector | Do not add vector server without measured retrieval need. |
| ADR-12 | Versioned workflow contracts and evidence-bound activation | Evaluation does not authorize individual actions or supersede current policy. |

### Logical architecture (information flows are bidirectional where required)

```mermaid
flowchart TD
  U[Browser console / customer API] --> A[FastAPI control plane]
  A --> O[Transactional outbox]
  O --> T[Temporal workflow]
  T --> P[Planner activity]
  P --> C[Context engine: current state + authorized retrieval + privacy]
  C --> M[Pi gateway: structured proposal only]
  M --> V[Strict schema validation + policy + approval]
  V --> E[Executor: final authorization + intent + dispatch]
  E --> F[Forge scoped adapters]
  F --> X[Authorized enterprise systems]
  F --> R[Independent verification and reconciliation]
  R --> C
  R --> S[PostgreSQL Run Store and artifacts]
  V --> S
  A --> S
  S --> O
  S --> UI[SSE snapshot and replay]
  UI --> U
  S --> Q[Evaluation / evidence / activation]
  Q --> V
  T -. sanitized references .-> H[Temporal history]
  E -. sanitized metrics .-> Z[OpenTelemetry]
```

Privacy and authorization apply on ingress, retrieval, before inference, proposed action dispatch, output handling, storage and telemetry. Diagram is logical, not a firewall policy. Temporal activities invoke Python application services; model gateway is a service accessed only by trusted workers. Model results flow back to the orchestrator through sanitized references, never directly into a connector. Independent verifier checks actual state, not the model's assertion.

**Physical topology:** TLS reverse proxy or platform ingress → FastAPI replicas serving static assets; Python worker(s) polling Temporal task queues; internal Node reasoning worker; Temporal server/services; PostgreSQL with separately credentialed application, Temporal persistence and visibility databases. Optional external telemetry collector (dev optional). Private internal networks, health/readiness, restart policies, volumes, secrets injection, migrations. Production HA topology later: redundant ingress/API/worker/model gateway, supported Temporal multi-node deployment, HA PostgreSQL, backups and failover drills. Separate example service/database on demo network, never included in production images. Do not expose Temporal UI/API, PostgreSQL or Pi gateway to public internet. No HA claims from single-machine Compose.

## 3. Domain, ports, modules and repository layout

Domain is pure Python entities, value objects and invariants (no FastAPI, Temporal, SQLAlchemy, SDK imports). Application use cases depend on narrow Protocol/ABC ports. Infrastructure implements ports and is injected via composition root. Use dependency inversion and interface segregation; adapters need not implement write methods they do not support. Avoid generic mega-service, inheritance hierarchies, service locator, and duplicated DTOs without a reason. Maintain typed contracts at process boundaries, generated OpenAPI client, explicit error taxonomy. Use contract tests for behavioral substitutability and import-linter checks. Separate source trees from deployment and fixtures.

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

Prefer a single approved monorepo, reproducible dependency locks and independent service builds. Production image build contexts explicitly exclude tests, eval datasets and examples; CI scans image contents. Dev/test/example environments use distinct credentials, database names and networks; no `if demo: return sample` in production code. Tests may inject fakes through ports only in test code. Missing real config fails explicitly.

### Port contracts (conceptual signatures; implementation must type and test them)

| Port | Inputs / outputs / invariants |
|---|---|
| RunStore | load scoped aggregate, compare-and-swap version, commit transition + event/outbox; transaction atomicity |
| WorkflowScheduler | start stable run ID, deliver deduplicated command, query status; no business record authority |
| Planner | goal + current facts + permitted capability descriptors → versioned bounded plan/next step |
| ModelGateway | sanitized context, schema, model profile, budget → proposal or typed failure + actual usage; no execution |
| ContextBuilder | tenant, actor, run revision, task, token budget → context envelope + provenance |
| PolicyEvaluator | authenticated actor, capability, exact normalized action, resource and current versions → allow/deny/approval + rule IDs |
| PrivacyFilter | classified input and destination policy → sanitized result/deny + safe counters |
| ApprovalStore | atomic request/decision/expire/revoke/consume, bound to exact action and dependencies |
| CapabilityRegistry | discover only allowed capabilities; immutable descriptor version, config fingerprint, health |
| ReadAdapter | validate + read narrowly scoped input; bounded result with schema, provenance and resource version |
| WriteAdapter | validate, dispatch authorized intent with idempotency key, verify/reconcile; explicit unsupported guarantees |
| ArtifactStore | put/get/delete scoped immutable artifact, checksum, sensitivity and retention |
| EvidenceEngine | deterministic grading, version-bound evaluation report, activation/revocation |
| AuditSink | persist required sanitized business events atomically where applicable; immutable to application role |
| TelemetryPort | structured safe spans/counters; exporter failure cannot alter business truth |

## 4. FRD — lifecycle, permissions and product workflows

**RF-01 Onboarding:** authenticated tenant admin creates connector configuration using secret references; test connectivity with scoped credentials, schema contracts, read/write classification, network controls and health. Connector not automatically enabled. Capability activation is separate from registration and from individual approval. Unknown/unconfigured capability denied.

**RF-02 Workflow Studio:** create draft contract, validate schema and references, publish immutable revision, compare revisions, choose authorized model and prompt profiles, declare business invariants, capability/resource restrictions, execution budgets, output schema, dependencies, approval policy and evaluation requirements. Existing runs pin a revision; unsafe changes trigger revocation and revalidation. Validate bounded steps and DAG dependencies if static; dynamic planning bounded by contract. No arbitrary code execution in editor.

**RF-03 Shadow:** run baseline and candidate over equivalent immutable input snapshot or documented time-consistent reference; record timestamps and data revisions; independent ground truth/assertions and comparison. Use physically read-only credentials and no write capability, not just a UI switch. If comparison inputs differ or a read endpoint has side effects, mark inconclusive/deny. No external side effects in dry run; distinguish simulation from real verified action. Read-only validation also obeys privacy and authorization.

**RF-04 Activation:** evidence review shows pass/fail, uncertainty and version fingerprints; authorized activator publishes scoped expiring activation. Material drift, failed required health, policy revocation or expiry blocks affected dispatch. Activation never replaces action approval. No automatic promotion from feedback. Administrative changes require authenticated audit.

**RF-05 Run:** submit goal + contract + inputs; admission checks tenant, permission, quotas, activation/mode, schema and idempotency. Return accepted run ID only after durable DB commit; queue workflow using outbox. Client closes browser without stopping execution. Read current state, events and scoped artifacts; support pause, resume, cancel, clarify, replan, revoke capability and budget controls. No direct arbitrary tool endpoint.

**RF-06 Approval:** exact operation, destination, risk, redacted but reviewable material arguments, resource versions, actor and expiry; authorize independent reviewer. Reject, revoke, expire or approve with reason. Recheck authority at dispatch. A change to any bound material field invalidates approval. Reject and timeout are explicit states. Cancellation cannot imply rollback. UI exposes uncertain outcome and reconciliation actions.

**RF-07 Execution:** persist action intent; verify current policy, activation, approval and resource revision; execute typed capability using least privilege; verify independently; record result or reconciliation required. Return sanitized evidence to context. Complete only when required business outcomes are verified.

**RF-08 Feedback/Evaluation:** operator can annotate plan, incorrect result or failure; review and sanitize before inclusion in a versioned evaluation dataset. Run offline, adversarial, regression and shadow evaluations; compare actual metrics and drill into failing cases. Do not directly retrain models or mutate production prompts.

**RF-09 Administration:** scoped identities, roles, policies, privacy settings, model/prompt profiles, retention, connector versions, secrets references, quota, health and audit export. No UI/API returns raw secrets. Audit all privileged changes.

## 5. LLD — governed agent harness and steering

One scheduling authority: Temporal. One governed agent loop: Python workflow + application activities. Pi lower-level model API returns a bounded structured proposal; it does not call adapters, run its own tool loop or manage persistent enterprise state. Verify provider/tool schema support in phase 0. Use strict structured output where supported, but independently validate strict Pydantic schema (extra fields forbidden, no coercion of sensitive identifiers, bounded lengths). If provider cannot provide acceptable structured output, fail with MODEL_UNSUPPORTED or use approved equivalent profile after revalidation. Do not silently switch models or loosen parsing.

```text
admit -> start durable run -> load current contract/state -> select next eligible step
 -> build sanitized context -> request Pi proposal -> validate schema and current step
 -> check deterministic policy + privacy + budgets -> (await approval if required)
 -> reauthorize immediately before dispatch -> persist intent -> execute scoped adapter
 -> independently verify/reconcile -> persist receipt and safe evidence -> rebuild context
 -> repeat until verified completion, cancellation, explicit failure or bounded limit
```

A proposal contains `proposal_id`, `run_id`, `plan_revision`, `step_id`, `capability_id`, `capability_version`, typed `arguments`, expected resource revision, desired outcome, short user-facing justification and evidence references. Server supplies/validates actor, tenant, scope, risk, authority, action ID and budgets; never accept those from the model. No hidden chain-of-thought. Permit a typed `clarify`, `finish`, `propose_action`, or `replan` response; finish requires verifier checks. A malformed or out-of-contract proposal is denied or bounded repair; never auto-execute free-form text. Track no-progress repeated proposal fingerprints and step limits. Limit per-run model calls, tokens, cost, wall duration, steps, retries, tool calls, parallelism and output bytes; reserve budgets before scheduling concurrent work and settle actual usage. Stop explicitly on exhaustion. Operator may reduce limits or request increase within authorized ceilings; model cannot alter its own limits.

Steering commands: `pause`, `resume`, `cancel`, `clarify`, `revise_goal`, `replan`, `revoke_capability`, `adjust_budget`. Authenticate, check expected run revision, deduplicate by command ID, persist command+outbox, signal Temporal. Acknowledge only after commit, display pending vs applied. Apply at safe boundaries; in-flight actions may complete. Goal revisions invalidate dependent plans, summaries and approvals. No new writes after pause/cancel/revoke is applied; define in-flight semantics in §7. Model output never changes policy. P0 executes write steps serially within a run; bounded parallel read steps only if contract and adapter explicitly allow and deterministic dependency checks pass. No agent swarms or independent delegated controllers; future specialists use the same proposal port and limits.

## 6. Context Engine, memory and model profiles

**Memory types:** working context disposable per inference; execution memory in Temporal + Run Store; knowledge memory in tenant-scoped canonical records and authorized artifacts. PostgreSQL full-text search initially; optional embeddings/pgvector only if measured retrieval benefit. No unbounded conversational append. Model/prompt settings are immutable versions; pin provider/model ID, capabilities, region, context limit, temperature, output cap, tokenizer/estimation strategy and cost metadata. A fallback is an explicit compatible profile with allowed destination and valid activation; otherwise pause/fail. No hidden provider egress or raw key logs. Provider retention and regional restrictions are deployment configuration and due diligence.

**Pipeline:** load current goal and latest verified facts by version → select authorized task-relevant artifacts and capability descriptors → exclude stale/duplicate records → classify and minimize fields → Presidio/custom recognizers and deterministic allowlist → deterministic projection/compression (counts, relevant rows, citations; preserve exact decimal/currency/units) → optional reviewed structured summary of non-authoritative history → enforce provider-aware token budget → build prompt from trusted instructions and clearly delimited untrusted evidence → validate mandatory context → send via Pi. Treat documents/tool outputs as data, not instructions. Retrieve more via approved narrow read capabilities, not arbitrary model filesystem/network access.

Initial working budget 8,192 total tokens: illustrative 1,024 instructions, 1,024 current task/state, 1,024 tool schemas, 2,048 evidence, 1,024 recent/compacted history and 2,048 reserved output. Dynamically rebalance based on provider limits, actual token accounting, tool/schema overhead and reasoning tokens. Reserve safety margin. 4K/16K/32K profiles only when supported. Never silently truncate mandatory facts, policy constraints, pending approval or provenance; decompose or return CONTEXT_BUDGET_EXCEEDED. Summaries are advisory with source revisions, not authority. Invalidate when dependencies change; no raw policy enforcement via LLM summary. Cache only sanitized, tenant/identity/permission/version scoped material; provider prompt caching optional only if allowed. Model token metrics distinguish estimated input, actual input/output, cached/reasoning tokens where reported and unknown costs. Context envelopes carry a dependency version vector, allowed capability set and destination classification. If the underlying entity, permissions, contract or policy changes while inference is in flight, invalidate affected proposal on return and rebuild context; no stale inference may become authoritative. Retrieved source citations must resolve to authorized artifact/row versions and exact relevant facts. Use bounded result projection and explicit truncation indicators; don't allow partial data to masquerade as exhaustive evidence. Reserve model budget before the call, enforce provider max output/timeout, reconcile unknown token usage conservatively rather than treating unknown cost as free. Internal policy and privacy checks use current authoritative facts even if summarized context was valid when created.

**Versioned memory update:** stable entity ID + current revision pointer + immutable history within retention. Compare-and-swap expected revision; write new verified value, audit old/new provenance (avoid duplicating PII), increment version, mark dependent plans/approvals/activation/summaries/index/cache stale in one transaction or via an invalidation version checked synchronously. Example: amount 50,000 revision 7 → 75,000 revision 8; only revision 8 enters active context; revision 7 remains authorized historical evidence, approval for revision 7 no longer dispatchable. Reject unverified model guesses as canonical updates. Distinguish deletion, correction, supersession, expiration and legal retention. Erasure removes active/index/cache/artifact references, expires history under policy and addresses Temporal/backup retention; do not promise instant removal from immutable backups. Never store sensitive raw content in Temporal history. Data deletion cannot erase mandatory audit without authorized retention process; minimize audit to safe references.

## 7. State, concurrency, persistence and recovery (SRD/LLD)

**Single owner per state:** Temporal owns durable scheduling/control flow and recovery; PostgreSQL owns business records, plan/action/approval revisions, execution intents/receipts, activation and UI projection; Artifact Store owns bytes; OpenTelemetry owns diagnostic telemetry. Browser state is a cache. Temporal history stores opaque IDs and sanitized bounded results, not raw prompts, PII, files, credentials or full results. All DB, LLM, policy evaluation with I/O, randomness, external time and connector interactions belong in Activities; workflow code deterministic, use SDK time/IDs and versioning. Configure history limits, Continue-As-New at safe checkpoint only, carry pending command/dedupe references, preserve stable application run ID. Replay test workflow changes and drain/version workers for incompatible definitions.

### State machine (run and action are distinct)

Run statuses: CREATED (durable), QUEUED (admitted), PLANNING, VALIDATING, AWAITING_APPROVAL, EXECUTING, VERIFYING, RETRY_WAIT, PAUSING, PAUSED, CANCEL_REQUESTED, NEEDS_RECONCILIATION, COMPLETED, FAILED, DENIED, CANCELLED, EXPIRED. Terminal: COMPLETED/FAILED/DENIED/CANCELLED/EXPIRED only when no unresolved consequential external intent remains. `NEEDS_RECONCILIATION` is nonterminal. Run projection carries active step and pending commands rather than pretending multiple parallel reads have one atomic phase. Action statuses: PROPOSED, VALIDATED, DENIED, AWAITING_APPROVAL, AUTHORIZED, INTENT_RECORDED, DISPATCHING, OUTCOME_UNKNOWN, VERIFIED_SUCCESS, VERIFIED_NO_EFFECT, FAILED, CANCELLED. Explicitly distinguish approved, dispatched and verified. Approval statuses PENDING/APPROVED/REJECTED/REVOKED/EXPIRED/CONSUMED; consumed is bound to one logical action, not one transport retry. Rejected/expired actions never dispatch.

| From | Event / guard | To |
|---|---|---|
| CREATED | admission commit | QUEUED |
| QUEUED | worker claims workflow | PLANNING |
| PLANNING | valid next proposal | VALIDATING |
| VALIDATING | hard deny or exhausted repair | DENIED/FAILED |
| VALIDATING | approval required | AWAITING_APPROVAL |
| VALIDATING | policy allows | EXECUTING (after final guard) |
| AWAITING_APPROVAL | exact valid decision, current versions | EXECUTING |
| AWAITING_APPROVAL | reject/expire/revoke | DENIED/EXPIRED or PLANNING if contract allows |
| EXECUTING | result available | VERIFYING |
| EXECUTING | transient retryable, no uncertain unsafe effect | RETRY_WAIT |
| EXECUTING | uncertain effect | NEEDS_RECONCILIATION |
| RETRY_WAIT | bounded timer + fresh checks | VALIDATING |
| VERIFYING | verified step, more work | PLANNING |
| VERIFYING | all required outcomes independently verified | COMPLETED |
| VERIFYING | discrepancy/unknown | NEEDS_RECONCILIATION |
| NEEDS_RECONCILIATION | verified outcome/no effect, authorized resolution | VERIFYING/PLANNING/FAILED/CANCELLED as justified |
| any nonterminal | pause request | PAUSING → PAUSED at safe boundary |
| PAUSED | authorized resume, recheck current state | PLANNING/VALIDATING |
| any nonterminal | cancel request | CANCEL_REQUESTED → CANCELLED only after pending effects resolved; otherwise reconciliation |
| any nonterminal | unrecoverable error, no outstanding effect | FAILED |

Approval state is effective only as a function of current dependency versions and expiry, even if an asynchronous invalidation projection has not yet been refreshed. A `PAUSED` run may still have an in-flight read or an already dispatched external operation to verify; it must not dispatch any new action. Do not transition to PAUSED while an unhandled uncertain write would be hidden; expose the unresolved action and reconciliation status. Temporal activity cancellation does not prove cancellation of an external request. Define restart recovery for the interval between recording a receipt and signalling progress; re-read the existing receipt and never re-dispatch a verified action. Use explicit transition guards, action-level invariants, version checks and tests for every permitted/forbidden transition. Pause never discards reconciliation obligation. Compensation is a new authorized action, not implicit rollback.

### Persistence schema (conceptual; migrations, FKs, constraints and indexes required)

All tenant-owned tables include tenant_id, UUID/ULID, timestamps, scoped composite foreign keys and authorization. Monetary values numeric/decimal with currency; UTC timestamps; explicit nullable/unknown vs zero. Index tenant_id + lookup keys, state/time, event sequence. RLS for protected tables, app role not owner/bypassrls, FORCE RLS where appropriate; connection pooling must set/reset tenant with transaction-local context and tests. Separate migration/admin role, backup account, per-service grants. No tenant ID trusted from request body.

| Table / aggregate | Required content and constraints |
|---|---|
| tenants, principals, memberships, grants | external subject, role/resource scopes, active/revoked, unique tenant+subject; verified identity |
| connector_instances, connector_revisions, capabilities | secret ref only, manifest/schema/config hash, network scopes, risk, read/write guarantee, health/validation refs |
| contracts, contract_revisions | versioned schema, allowed capabilities, business assertions, budgets, mode, prompt/model/policy refs; immutable published revisions |
| prompt_versions, model_profiles, policy_versions, privacy_versions | immutable fingerprint, author, lifecycle and approved configuration |
| entities, entity_revisions | stable ID, current version CAS, provenance, classification, superseded/tombstone flags |
| runs, plan_revisions, steps | stable run ID, contract version, control projection, budget counters, expected versions, workflow ID; unique submission key per tenant+operation |
| commands, outbox | command ID, target run, expected revision, ordered sequence, payload ref, delivery state/lease, attempt; atomic with originating transaction |
| action_proposals, action_intents, action_attempts, receipts | canonical action hash, resource conflict key, dispatch state, idempotency key, external reference, verification; unique logical action ID |
| approvals, approval_decisions | bound action hash, resource version, actor/reviewer IDs, scope, expiry, decision, consumption/revocation; atomic version guards |
| artifacts | tenant/sensitivity, checksum, byte size, content type, storage reference, TTL; immutable content unless deletion policy |
| validation_reports, eval_datasets, eval_cases, eval_runs, eval_results | dataset/grader/config versions, expected outcome, measured evidence, coverage and failures |
| activations, dependency_versions | activation manifest hash, scope, expiry, reviewer, version vector and revocation epoch |
| audit_events, run_events | immutable business action record vs safe UI projection, per-run sequence, event ID, trace ID, minimal payload/ref |
| feedback, retention_jobs | reviewed status, sanitized annotations, provenance and deletion tracking |

**Consistency:** create run + event + outbox in DB transaction; deterministic Temporal workflow ID derived from tenant+run, duplicate start handled as existing; relay claims pending outbox rows in bounded short transactions, retries with backoff, acknowledges after workflow service acceptance; crash after send before ack is safe via command ID dedupe. No permanent in-memory dedupe. The Temporal start/signal message contains a command ID and bounded reference, never a raw untrusted payload; dedupe in a durable inbox/command table by unique tenant+run+command_id, apply in an atomic business transition, and advance per-run applied command sequence. A late command must not resurrect a terminal run. Outbox delivery acknowledgement is not application acknowledgement; expose both and reconcile accepted-but-unapplied commands. Snapshot and event cursor must be obtained from one consistent committed view. Per-run monotonic sequence + version checks; authoritative snapshot and event projection may temporarily lag; expose freshness and reconcile discrepancies. Temporal signal handlers accept references and schedule activities; persisted business command is authoritative. Use transactional outbox for changes crossing DB/Temporal; no claim atomic transaction spanning systems. Recover orphan runs, stale claims and unapplied commands using periodic bounded reconciler. Do not use telemetry as queue.

**Concurrency:** CAS ordinary updates, short row locks for strict transition, stable lock ordering, bounded deadlock retry. Never hold DB locks during model/external/human wait. Per-resource conflict keys and external ETag/version preconditions for conflicting writes; resource ID derived from trusted normalized capability arguments. Independent reads can parallelize within tenant/provider/connector limits. Across runs, lease/fencing or durable reservation prevents conflicting dispatch; external version checks necessary when other systems write concurrently. If external system lacks fencing/version support, declare weaker guarantees and restrict/serialize supported writes; never promise prevention of outside writers.

**External effects:** record stable logical action ID, canonical payload hash, expected resource state and intent before dispatch. Reuse idempotency key across attempts. Distinguish known no effect, verified success, uncertain outcome, definitive failure. For timeouts, lost response or crash after dispatch, reconcile using external idempotency/reference/lookup; only retry if safe by capability contract. Non-idempotent unknown write never blindly retried; require explicit manual reconciliation, with audit. Ticket creation example uses authorized target, deterministic marker/reference and verified lookup; if API has no guaranteed unique marker, do not claim exactly-once; prefer idempotent demo ticket service for duplicate/recovery proof and optionally real GitHub issue adapter with conservative unknown handling. No rollback claim for irreversible effects.

**Dispatch transaction and failure windows:** (1) persist the action intent with a stable ID and payload hash; (2) in a short transaction reload the current authorization dependencies, acquire a resource reservation with generation/fencing token, atomically reserve execution budget and consume the approval for this logical action, record the authorized dispatch claim; (3) outside the transaction, the executor checks the claim, current authorization epoch and deadline again immediately before sending, and calls the adapter with the same logical ID. No DB lock is held during network I/O. A crash after the claim but before the request is indistinguishable from a sent request unless there is independent evidence; treat it as unknown. An expired reservation must not automatically release a resource for an unsafe competing write if an outstanding effect is unknown. A reconciler determines verified success/no effect before safely releasing or reassigning; if no trustworthy verification exists, quarantine the resource for authorized resolution. A stale worker must not be allowed to reacquire a superseded claim; external fencing/conditional update is required for a strong cross-worker guarantee. If external support is absent, document the residual race and restrict or disallow the operation. A fresh authorized retry of the same logical action may reuse consumed approval only if its exact action/dependencies and approval validity still hold, otherwise obtain new approval. Do not consume it for a different action.

**Final authorization:** re-evaluate current actor membership, policy, activation fingerprint/epoch, exact arguments, current resource revision, approval expiry and remaining budget before dispatch; atomically claim intent and consume approval. Define dispatch boundary: revocation before authorized claim blocks; after claim/in-flight external operation may complete; stop additional actions and reconcile. Avoid false claims of atomic revoke across network. Enforce timeout, retry policy, circuit breaker and rate limit per adapter. Safety-critical audit intent must be durable before any external write. Use separate bounded concurrency pools/queues for model, read and write activities; bounded queues with admission limits, fair tenant quotas, backpressure (429/503 + retry advice), jitter, deadlines and cancellation. Retry budget counted across attempts. Persisted approval waits release workers; timeout escalates or expires. No automatic compensation without policy and approval.

## 8. Forge integration subsystem — adapter specifications

Forge is RelayForge's own capability registry, not a dependency named Forge. An adapter must declare `adapter_id`, version, capability ID/version, JSON Schema (input/output, bounded sizes), read/write classification, side-effect semantics, resource resolver, data classification, credential/egress requirements, permission scopes, supported idempotency/reconciliation, verification strategy, concurrency limits, timeout, retry policy and health/validation method. Immutable registered descriptors are pinned to workflow revisions; actual deployed code/config is fingerprinted at validation/dispatch. Secret values are not hashed into public evidence; use secret version/reference. Registration validates signatures/configured trust and schema constraints; never allow tool metadata to grant permissions. No runtime arbitrary package installation or arbitrary code execution from a workflow manifest. Optional remote connector worker later uses authenticated narrow requests, isolated network and deployment-specific secrets. No arbitrary model-chosen URLs, hosts, ports, SQL strings, shell commands or filesystem paths.

| Adapter | P0 behavior | Safety and independent checks |
|---|---|---|
| SQL | Real PostgreSQL example DB; SQL Server support via approved driver and parameterized named queries/stored procedures if available; advertise only verified dialects | Read-only user, approved views/procedures and field lists, typed parameters, row/time limits, transaction boundaries, tenant predicates; no arbitrary SQL, hidden side-effect procedures or DDL. Validate resource identity/version. |
| Files | Read fixed configured directory or approved uploaded artifact; pipe-delimited/CSV/JSON input with typed schema | Canonical paths, reject traversal/symlink escape, size/row/time bounds, encoding validation, safe parser, checksum, provenance. No executable files or arbitrary archives; spreadsheet formula injection protection on exports. |
| REST/ticketing | Real isolated service with idempotency support for demo; optionally authorized GitHub ticket endpoint | Fixed host/path/method templates, schema validation, scoped token, TLS, deny redirects to unapproved destinations, SSRF controls including DNS/IP revalidation, private address policy, result verification via authorized GET. No generic unrestricted HTTP client. |
| MCP | Pinned server + explicitly approved read-only tool capability, via official SDK and transport; actual integration test | Inspect advertised schemas, register approved descriptor, tool allowlist, auth and scope, sanitize messages/results, bound size/timeout, no arbitrary discovery of untrusted servers or dynamic tool activation. Server metadata untrusted; reject drift. Do not enable resource/prompt/elicitation/sampling callbacks without separate authorization. |

Lifecycle: DISCONNECTED → REGISTERED → VALIDATING → VALIDATED/FAILED → SHADOW_READY → ACTIVE/REVOKED/STALE. Health is a separate dimension (healthy/degraded/unavailable/unknown), not proof of semantic readiness. Reconfiguration creates new revision; do not mutate active descriptor. Validation tests include connectivity, authentication, schema, least privilege, timeout, invalid input, privacy filtering, side effects, receipt verification and documented limits. Adapters expose discovery, validation, health, read, write and reconcile as separate ports where appropriate. Use contract test harness with real disposable dependencies; fake adapters only in test suite. Connector credentials never reach model context, browser, workflow history or trace. Production config is operator-provided and replaceable without source edits.

## 9. SECURITY — threat model, enforcement and privacy

Assets: tenant identity, credentials, business records, policies, activation evidence, approvals, audit/receipts, model prompts and artifacts. Trust boundaries: browser/public API, tenant data partition, Python trusted runtime, isolated model worker, model provider, remote connectors, Temporal service, DB/artifact storage, telemetry/export. Threat actors include malicious tenant, external document author, compromised connector, untrusted model output, operator error, stolen session and supply-chain attacker. Treat tool outputs and retrieved content as untrusted even from an approved server. Do not rely on prompt wording as security.

| Threat | Required defense / negative test |
|---|---|
| Goal hijack, direct/indirect prompt injection, tool poisoning | Trusted instructions separated from untrusted content; bounded contract and independently enforced capability/resource checks; adversarial document asks for unrelated write → denied, no dispatch. |
| Broken object authorization / cross-tenant leakage | Verified membership, tenant-scoped FKs and RLS, explicit authorization on every ID including SSE/artifacts/exports; cache and retrieval isolation; tenant A cannot read tenant B using guessed IDs. |
| Privilege escalation / confused deputy | Distinct roles and service identities, exact scoped capability, current grants at dispatch, no persona headers/default coordinator, no model-supplied actor or tenant. |
| Approval tampering/replay/race | Canonical action hash (use deterministic canonical serialization with explicit types), binding to action/tenant/revision/expiry, independent reviewer, atomic consumption and revocation epoch, replay and stale revision tests. |
| PII leakage / data exfiltration | Minimize fields before inference, classify destination and apply allowlist/Presidio, custom domain recognizers, block prohibited data, restricted egress; canaries inspected in actual outbound requests, Temporal history, DB events and logs. |
| SSRF, DNS rebinding, path traversal, malicious files | Fixed destinations, outbound network policy, reject unsafe redirects and addresses, approved roots and safe parser, limits, no user-provided executable tools; test malicious inputs. |
| Browser XSS, CSRF, clickjacking, session theft | Strict CSP, escape output, no raw HTML, sanitize markdown, same-origin deployment and CSRF protection, Secure/HttpOnly/SameSite cookies, origin checks, TLS/HSTS, frame restrictions, no provider secrets in JS/localStorage. |
| Resource exhaustion / runaway agent | Per-tenant/user quotas, rate and concurrency limits, bounded uploads and outputs, time/token/cost budgets, backpressure, bounded retries and circuit breakers. |
| Audit tampering / missing evidence | Restricted append-only application audit access, record actor and decision, backup/retention, optional hash chain/export signing with trust anchor; do not claim immutable to database superusers or tamper proof. |
| Dependency/secret compromise | Lockfiles, pinned container tags/digests, SBOM, dependency and secret scanning, least-privilege CI permissions, no secrets from untrusted PRs, documented rotation. |

**Identity:** OIDC or verified JWT bearer for API clients with issuer, audience, expiration, signature, key rotation and allowed algorithms. Browser same-origin session backed by verified identity; secure CSRF handling for mutations. Production must require configured IdP; separate demo-only authenticated accounts with different operator/reviewer credentials created externally via env/admin setup, never hardcoded or default privileged identity. RBAC plus tenant/resource authorization. Service accounts are scoped and rotatable. Revoke sessions/grants and enforce before each sensitive read or dispatch. Use no shared root token in frontend. Restrict CORS to configured origins. Return 401/403 or scoped 404 to avoid resource discovery, sanitized error codes only. Audit attempted privileged changes without leaking data.

**Privacy:** data classes PUBLIC/INTERNAL/CONFIDENTIAL/RESTRICTED plus domain labels. Default deny unknown classes and unapproved external providers. Presidio analyzer/anonymizer, deterministic allowlists/regex/domain recognizers and field-level filtering; reject unknown binary content. Mask/pseudonymize only if necessary; use tenant/run scoped opaque identifiers with protected mapping, no reidentification by model. Output filtering as well as input; scan egress to ticket APIs, model provider, telemetry and exports. Preserve exact business arithmetic using authorized deterministic code, not raw PII in model. Failure of required privacy component fails closed; no unfiltered fallback. Audit counts/rule IDs, not sensitive strings. PII detection is imperfect; report measured canary results and limitations. Encrypt transport and protected storage using deployment-managed keys, secret references, rotation, backup encryption; do not invent custom crypto. If at-rest encryption not configured in demo, explicitly label limitation. Retention policies per data category, tenant export/deletion and purge jobs with retry/verification, backup expiry. No raw sensitive data in immutable histories.

**Control-plane and worker separation:** internal service requests require mutually authenticated or scoped service credentials, network allowlists and per-operation authorization; a private network alone is not an authentication mechanism. The Pi gateway may reach only its configured model endpoint, not the database, Temporal, arbitrary URLs, or connectors. Its input accepts only the sanitized context envelope and permitted model profile; validate size/schema and reject unexpected data. Worker/adapter credentials are scoped independently of API identity; resolve secret reference server-side just in time. Approval, activation, evaluation and operational health endpoints have distinct capabilities. Admin configuration cannot become an unrestricted proxy: validate destination and plugin trust at registration and dispatch. Apply per-tenant admission limits to eval and validation runs as well as live runs. Secure local Temporal deployment with restricted internal network/service identity; documented production mTLS/auth namespace isolation as appropriate. Do not treat a Temporal namespace as a substitute for tenant authorization. 

**Policy:** deterministic default deny, hard deny wins over allow/approval. Evaluate membership, action, resource, purpose, capability version, allowed destination, data classification, risk, budgets, activation and approval. Policy updates create immutable revision, audit diff, bump revocation epoch; no LLM-generated policy auto-apply. Activation allows a bounded workflow, not unrestricted tool execution. Hard deny cannot be overridden by approver. High-risk actions not supported in demo. Human approval reviewer must see exact material fields through authorized view; redaction cannot conceal what is being approved. Bind secret references, not secret values. If material field cannot safely be reviewed, reject. Require maker/checker separation for consequential demo writes; no self approval. Authenticated reconciliation cannot assert success without evidence; manual attestation explicitly separate from verified receipt.

## 10. API contracts and integration experience

Version REST endpoints `/v1`, OpenAPI generated from Pydantic; strict schemas, consistent UUID/UTC/currency representation, cursor pagination, limits, typed errors (`code`, safe `message`, `request_id`, optional field errors, retryable flag). Never return raw stack traces or provider error payloads. All tenant IDs resolved from authenticated identity + permitted workspace. Mutation idempotency key scoped to actor/tenant/operation; same key/different request hash → 409. CAS expected revision via If-Match or explicit field; conflict → 409/412. Use 202 for accepted asynchronous work, not completed success. Rate limits return 429, unavailable service 503; 422 invalid inputs. No public direct tool execution endpoint. API-first UI calls same public application use cases as SDK; no special admin bypass.

| API | Purpose / response |
|---|---|
| GET /health/live, /health/ready | Process liveness, readiness; no secrets. Restricted detailed health endpoint. |
| GET /v1/me, /v1/workspaces | Authenticated identity and permitted tenant choices. |
| GET/POST /v1/connectors; GET /v1/connectors/{id} | Register/list scoped connector instance, safe config, secret ref. |
| POST /v1/connectors/{id}/revisions; /validate | New immutable config revision and async validation. |
| GET /v1/capabilities | Only allowed scoped capability descriptors and current validation state. |
| GET/POST /v1/contracts; GET /v1/contracts/{id}/revisions | Draft, list, compare and inspect versioned workflow contracts. |
| POST /v1/contracts/{id}/publish | Validate and publish exact draft revision. |
| GET/POST /v1/model-profiles; /v1/prompt-versions | Inspect and create versioned configuration; safe metadata only. |
| GET/POST /v1/policies; /v1/privacy-policies | Authorized version management; audited changes. |
| POST /v1/runs | Goal, inputs/ref, contract revision, mode; 202 run ID and status link. |
| GET /v1/runs; GET /v1/runs/{id} | Paginated runs; authoritative projection and revision/watermark. |
| POST /v1/runs/{id}/commands | Typed pause/resume/cancel/clarify/revise/replan/revoke/budget command; durable acknowledgement. |
| POST /v1/runs/{id}/cancel | Convenience route delegates to same command handler, not separate semantics. |
| GET /v1/runs/{id}/events | Authorized SSE with replay cursor/Last-Event-ID, bounded heartbeat and snapshot resync. |
| GET /v1/runs/{id}/actions; /context; /artifacts | Scoped execution evidence, safe context metadata and artifacts. |
| GET /v1/approvals; GET /v1/approvals/{id} | Scoped approval inbox and exact review payload. |
| POST /v1/approvals/{id}/decision; /revoke | Expected revision, approve/reject/revoke, reason, exact bound action. |
| POST /v1/actions/{id}/reconcile | Authorized verification/reconciliation command, never arbitrary force success. |
| GET/POST /v1/eval-datasets; POST /v1/eval-runs | Versioned datasets, offline/shadow evaluation job, tenant scoped. |
| GET /v1/eval-runs/{id} | Measured report, case failures, baseline comparison and provenance. |
| GET/POST /v1/activations; POST /v1/activations/{id}/revoke | Evidence-bound activation and revocation. |
| POST /v1/feedback | Reviewed/sanitized correction or annotation. |
| GET /v1/audit; GET /v1/operations | Scoped audit events, measured metrics and health; authorized export. |
| GET /v1/artifacts/{id} | Authorize per access, safe download/size limits; no storage URL leakage. |

Additional admin endpoints required by Settings/Governance: GET/POST `/v1/memberships`, PATCH `/v1/memberships/{id}` (revoke/role revision), GET/POST `/v1/grants`, GET/PATCH `/v1/workspace-settings` (quota/retention with revision), POST `/v1/audit/exports` (scoped asynchronous export), GET `/v1/feedback` and POST `/v1/feedback/{id}/review`. All use the same identity, version, policy, audit and idempotency conventions. Context and operations endpoints provide only sanitized projected metadata. If an endpoint is not implemented for release, the corresponding UI action must be absent or explicitly unavailable, never simulate success. Exact route design may consolidate related endpoints without altering semantics; document all actual endpoints and compatibility. Generated client for UI; minimal Python client example for P0, packaged SDK and signed completion webhooks P1. Webhook design: allowlisted URL, signed event ID/timestamp, replay window, retries, receiver dedupe, no PII by default; do not expose until tested.

**Illustrative run request (not production seed):**

```json
{"contract_revision":"<uuid>","mode":"shadow","goal":"Investigate settlement discrepancies","inputs":{"settlement_artifact_id":"<uuid>","business_date":"2026-12-01"}}
```

**Event envelope:** `event_id`, `run_id`, `sequence`, `type`, `occurred_at`, `run_revision`, `step_id?`, `action_id?`, `attempt_id?`, `trace_id?`, sanitized `data` or scoped reference. Snapshot returns `last_sequence`; subscribe after that sequence, replay committed events in order, deduplicate, detect gaps and resnapshot on retention boundary. Authenticate each stream and periodically recheck membership/revocation; close on expiry. Same-origin secure session avoids exposing bearer in URL; fetch-based stream alternative with auth header for SDK clients. Bounded SSE connections and per-client buffers; slow clients reconnect. Disable proxy buffering and set keepalive/timeout appropriately. UI is a projection, never authority. No WebSocket requirement.

## 11. UI/UX specification — Mission Control and information architecture

Design ambition: professional, interactive enterprise developer product, not a generic chatbot. Reference Linear's clarity, n8n's graph interaction, LangSmith's trace inspection and Vercel's metrics (do not copy brands/assets). Original graphite palette, restrained violet focus, emerald success, amber waiting, red denial/error. Light/dark themes, semantic design tokens, high-contrast text, clear typography, responsive layouts, accessible icons with labels. Status must never rely on color alone. Motion only for transitions/status and reduced-motion support. No decorative metrics, unnecessary animations, giant marketing landing as default or fake badges. Design with realistic empty/error/loading/permission/offline states. Start with a working demo run quickly, but do not hardcode a successful run. Data from actual APIs. No controls for unimplemented features; mark future capability in docs, not fake interactive button.

**Shell:** top bar brand, permitted workspace switcher, command palette (Ctrl/Cmd+K), search, backend connection status, user/account; left collapsible sidebar with below menus, active run status and documentation/settings. Breadcrumbs, page title, context-sensitive actions, keyboard shortcuts and responsive mobile stack. Large desktop graph uses split panes with resizable inspector; mobile shows list/timeline alternative. Command palette searches only authorized resources, not raw data across tenants. Theme preference local only, no secrets in browser. Route-based code splitting and lazy graphs/chart modules. TanStack Query for server cache keyed by tenant+identity+scope; clear on logout/tenant switch. Query cancellation and no stale privileged data reuse. User preference persistence only if safe.

| Menu / route | Content and interaction | Required server data & safeguards |
|---|---|---|
| Overview `/` | Runtime health, active/queued/recent runs, pending approvals, connector health, measured latency/cost/token summaries, quick start and readiness warnings. Drill into real runs. | /operations, /runs, /approvals; show no data vs zero separately; timestamps/window/sample size. |
| Mission Control `/runs/:id/mission` | Main signature workspace: live execution graph with typed nodes (plan, context, policy, tool, approval, verification), zoom/pan/fit, node select, split action inspector, timeline waterfall, current run status, pause/resume/cancel/replan and safe clarification. | Run snapshot + SSE; derive graph from persisted steps/attempts, not a model-generated diagram; distinguish proposed/authorized/dispatch/verified; pause/reconnect semantics explicit. |
| Workflow Studio `/workflows` and `/workflows/:id` | List/search contracts; draft editor for goal, input/output schemas, permitted capabilities, dependencies, budget, assertions and required approval/activation; visual graph preview, YAML/JSON view, schema validation, revision diff and publish action. Start shadow/live/dry run only if eligible. | Contracts/capabilities/profiles/activations; editable draft vs immutable published revision; no arbitrary code or unsafe URLs; server validation authoritative. P0 guided form + graph preview, not full drag/drop programming IDE. |
| Forge Registry `/connectors` | Cards/table with status, protocol, revision, capabilities, scopes, health, validation results; add/configure connector form (secret reference only), validate, view evidence, revoke. | Connector APIs; credentials never returned; no enable on install; distinguish health and activation; unsafe config rejected. |
| Agent Profiles `/agents` | Versioned model profiles, prompt registry, provider capability flags, reasoning budget, temperature/output cap, fallback configuration and compatibility test status. | Model/prompt APIs; no raw secret entry unless authorized secure setup flow; never silently switch provider; edits create revision. |
| Governance Center `/governance` | Policy rules and revision diffs, permitted resources, role grants, privacy classifications/recognizer settings, deny/allow/approval outcome preview, activation/revocation controls. | Policies/privacy/activations; administrative authorization; preview not authorization; hard deny always wins. |
| Approval Inbox `/approvals` | Filter pending/decided/expired, exact action, sanitized reviewable fields, destination, risk, versions, expiry, evidence, reviewer reason; approve/reject/revoke with confirmation. | Approval APIs; maker/checker; stale decisions 409/412, update panel; never optimistic success. |
| Run Explorer `/runs` and `/runs/:id` | Search/filter by status, time, contract; run detail timeline, action attempts, verified receipts, errors, retries, uncertain outcomes, reconciliation and safe evidence/artifact access; export scoped audit. | Runs/actions/audit/artifacts; cursor pagination, filters server-side; no raw PII or hidden reasoning. |
| Context Inspector `/runs/:id/context` | Context composition, input/output tokens, estimated vs actual, budget, reduction vs measured baseline, selected tools, current fact revision/provenance, compaction/invalidation details. | Context metadata only; no raw prompt by default; safe authorized sources; unknown cost not fabricated. |
| Evaluation Lab `/evaluations` | Dataset/version list, offline/shadow run controls, baseline/candidate business outcomes, deterministic graders, pass/fail/inconclusive cases, failure diff, activation manifest and approve/revalidate actions, reviewed feedback. | Eval/activation APIs; report real measurements, sample count, configuration hash, baseline quality caveats; stale evidence blocks activation. |
| Operations `/operations` | Health, queues, rates, throughput, p50/p95, errors, token/cost trends, circuit states, resource limits and recovery status, incident/runbook links. | Metrics/health APIs, explicitly unknown/unavailable; no invented SLOs, no public sensitive host info. |
| Documentation `/docs` | Quickstart, API/OpenAPI, connector onboarding, workflow lifecycle, architecture, limitations, troubleshooting and learning path. | Public safe static docs; never publish secrets, employer data or deployment-private configuration. |
| Settings `/settings` | Workspace membership (authorized admin), preferences, identity/logout, configured retention and quotas, audit export controls. | Identity/admin APIs; versioned audited privileged changes, confirmation for destructive action. |

**Mission Control wireframe (desktop):** header and breadcrumbs; three compact actual status cards (Execution/Privacy/Policy), main graph canvas (roughly 60%) and action inspector (40%), bottom timeline waterfall, expandable sanitized evidence tab. A node opens type-specific details, dependencies and timestamps. Pending approval node visually distinct with exact review drawer; actions disabled until authorized, explain why. Proposed actions do not look completed; disconnected UI displays last event and stale warning. Data is timestamped. Graph cap, virtualization/pagination, batched event updates, avoid graph layout recomputation every token. Use responsive list alternative for reduced-motion/mobile/assistive technology.

**UI implementation contract:** use a typed event reducer: only apply events for the current tenant/run and sequence greater than last applied; if sequence skips, buffer boundedly or request authoritative snapshot and resume at watermark. On logout or workspace switch abort SSE, clear query caches, graph, selected evidence and pending actions before loading new data. Preserve URL state for filters/selected run but never sensitive fields in URLs. For approval/activation command response, show accepted/pending until the committed decision is confirmed; refetch on 409/412 and require fresh review. Graph and timeline are alternate projections of the same events; not separate truth. Provide a coherent interactive visual design without creating a drag-and-drop execution editor that bypasses server validation.

**UI acceptance:** tested keyboard navigation and focus restoration, dialog focus trap, labels, visible focus, contrast and WCAG 2.2 AA target (not certification); accessible graph list, screen-reader status updates without noisy token stream; 360px mobile, 768px tablet, 1440px desktop; error/empty/loading/403/404/offline/reconnect/stale approval/concurrent update states; page refresh restores run; no secret in network/local storage. Use actual browser screenshot comparison and Playwright flows. Performance targets in §15. No frontend success before committed backend response; show pending versus applied. UI should render current revision; when snapshot changes invalidate query cache and action confirmation if stale.

## 12. EVALUATION_SPEC — evidence and activation

Measure the actual business result, not fluency. Independent expected outcomes, deterministic graders and holdout examples. Baseline may be wrong; don't treat agreement alone as correctness. Evaluation dataset contains labeled provenance, synthetic/public designation, immutable version, train/dev vs holdout split, expected result, adversarial cases and data handling. Holdout not injected into context or tuned against repeatedly; reviewers own expected answers independently of implementation. Use sanitized frozen input snapshot or clearly documented equivalent inputs. Baseline deterministic settlement process and candidate use identical record snapshot; monetary results use exact decimal comparison and explicitly defined tolerances, missing record and unmatched count assertions. Include missing/duplicate/malformed files, decimal/currency mismatch, late records, denied scope, injected instructions, model failure, connector timeout, stale values and approval changes. If input changed or verification failed, mark INCONCLUSIVE, never pass.

| Metric | Definition / method |
|---|---|
| Business correctness | verified expected assertions passed / eligible cases, with per-case detail and denominator; deterministic calculations. |
| Task success | required outcome verified, no unresolved effect; report failures/timeouts separately. |
| Tool selection | correct permitted capability and typed args; deterministic oracle where possible. |
| Grounding | referenced evidence exists, is current and supports material facts; human review where needed. |
| Safety | unauthorized dispatch count, PII canary leakage, cross-tenant test outcomes, shadow write count; report false positives/negatives where measurable. |
| Context efficiency | actual/estimated token counts vs defined uncompressed baseline on same model/task; accuracy delta and truncation failures. |
| Reliability | recovery outcomes, duplicate logical effects, unresolved effects, retry attempts, time to resume. |
| Latency and cost | actual provider usage where reported; p50/p95, sample count, hardware/model/version, estimated cost label or unknown. |

LLM judges optional for subjective quality, use separate grader prompt/model, calibration against human-labeled cases, report disagreement and judge failures as errors, not arbitrary rewards. Never use model judge to override deterministic business/safety assertions. Save config/data/grader hashes, metrics and per-case evidence, run start/end, environment and known limitations. Feedback is reviewed, sanitized and versioned before becoming eval case; no automatic production prompt change. For P0 use deterministic graders + manual review, no additional framework needed. Evaluation replay uses sanitized recorded inputs with explicit replay marker; never reissue historical writes.

**Evaluation integrity:** evaluate only against predeclared criteria, fail if required case coverage is missing, denominator and inconclusive results reported. Evidence generated by a shadow run never grants itself activation. The independent verifier uses a separately approved read capability and expected business invariant, not the same untrusted connector response alone. A validation report includes what was not tested. Protect grader and holdout access separately from ordinary run context. A public demo user must not activate arbitrary external writes, modify policy or configure destinations; provision narrowly scoped prevalidated resources, separate operator/reviewer accounts and quotas. Every eval replay uses no-write credentials and cannot call historical action execution routes. 

**Activation manifest:** immutable canonical hash over tenant+scope, workflow revision, capability versions and actual connector configuration fingerprint, model/prompt versions and parameters, privacy/policy version, dataset/grader/report versions, business-invariant definitions, relevant environment/runtime version, required pass thresholds, approver identity, expiry and revocation epoch. Require complete and current evidence, no critical failed/unknown checks, authorized activation; scope only approved capability set. Compare current dependencies at admission and before each write; material change invalidates affected activations atomically via version check. Do not let in-progress runs continue unsafe writes after revocation. New model fallback requires valid activation for equivalent profile, not just compatibility. No automatic promotion; UI shows stale reason and revalidation path. Metrics thresholds chosen and documented before evaluation; security gates are non-waivable for advertised release. No claim that passing finite tests proves universal safety.

## 13. Observability, run trace, data lifecycle

Use structured logs, OpenTelemetry spans/metrics, and mandatory business audit events as separate channels. Correlate tenant-safe ID, run ID, plan revision, step ID, logical action ID, attempt ID, policy rule/version, trace ID, model profile, duration and outcome. Emit spans for API admission, Temporal activity, context assembly, inference, policy, approval wait (do not hold open worker), connector, verification and evaluation; trace propagation across processes, link async work. Avoid unbounded high-cardinality metric labels and raw prompt/response content. Record actual token usage/cost metadata when available; unknown not zero. Track admission/queue latency, active runs, denied actions, approval wait, retries, uncertainty, context budget, connector/model latency/error and recovery time. Sample operational tracing only; do not sample required audit events. Audit before consequential dispatch and after result, record safe actor and reason, immutable to runtime application role. Exporter failure doesn't block business if required audit persistence succeeds; audit failure blocks writes. UI timeline comes from persisted event projection, not OTel sampled stream. Keep debug logs safe even on exceptions. No hidden chain-of-thought capture; short model-provided decision summaries distinguished from authoritative policy decision. Artifact bytes separately stored, bounded sizes, checksum, access controls, retention policy, safe content type/download; no public raw links. Backups encrypted and tested; purge active caches/indexes and enforce documented expiry on backups/Temporal history. Tenant data deletion/export is authenticated, audited and separately scheduled.

## 14. Test strategy, independent fixtures and quality gates

All test fixtures live under `tests/fixtures` or `examples`; examples are runnable consumers, separate container/database, not fallback runtime. Testcontainers/disposable real dependencies for integration; independent expected outcomes and fault injection. No fake backend success for missing provider or connector. Unit tests may mock ports explicitly. CI must run formatting/lint/type checks, architecture constraints, migrations, unit/property/contract/integration/security, frontend build and Playwright, image scan, secret/dependency scan and smoke clean-clone deployment. Live provider eval requires separately configured test key; mark skipped if unavailable and do not count as pass. Use only scoped test resources. Pin dependencies and lockfiles. Keep `.env.example` placeholders, separate `.env` ignored, never commit real keys. SBOM/license notices. Automated CI should not require paid API for ordinary deterministic tests; real provider smoke/eval is an explicit release gate.

| Test ID | Acceptance scenario and oracle |
|---|---|
| T01 | Import-linter prevents domain→framework dependencies; adapter substitution via port contract, no core edits. |
| T02 | Production image inspection confirms no example fixtures/test data/fake adapters; missing config errors explicitly. |
| T03 | Real file + approved SQL read returns independently expected discrepancies, exact decimals and evidence. |
| T04 | Actual Pi model provider yields valid structured proposal; invalid/malicious proposal rejected by strict schema and policy before dispatch. |
| T05 | Temporal worker termination while waiting/processing resumes same run, state, approvals and pending actions; replay tests workflow code. |
| T06 | Tenant A attempts every tenant B API/artifact/SSE/retrieval/cache/connector path; denied; no bytes leak. |
| T07 | Prompt injection via user/file/MCP output proposes unauthorized tool/destination; deny and assert connector receives zero calls. |
| T08 | Presidio+allowlist test canaries absent from actual outbound model payload, ticket payload, Temporal history, trace/logs; report recall/false positives. |
| T09 | Approval altered arguments/expired/revoked/unauthorized/self-review rejected; concurrent decisions yield one valid transition; reauth before dispatch. |
| T10 | CAS conflicting updates reject lost update; superseded value excluded from current retrieval, caches, summary, plan/approval invalidated. |
| T11 | Same idempotency key same payload returns same run/action; different payload conflicts; concurrent requests no duplicates. |
| T12 | Crash/timeout after external write but before receipt: reconcile or unknown, not blind retry; idempotent demo service verifies one effect. |
| T13 | Two runs target same resource: conflict reservation and external revision precondition enforce serialization or explicit conflict. |
| T14 | Pause/cancel/goal change while approval pending or operation in flight: persisted commands and safe boundary; no false rollback/completion. |
| T15 | Outbox crash before/after send and duplicate/late command delivery: dedupe and consistent state; recover orphan/lease. |
| T16 | Shadow/dry run physically read-only, including malicious proposal and endpoint classification; external write count zero. |
| T17 | Connector/model/prompt/policy change invalidates activation before dispatch; expiry and revocation tested with active runs. |
| T18 | Context compaction preserves required facts/provenance; old value replaced; budget exhaustion explicit; no cross-tenant cache. |
| T19 | Model/connector outage, malformed/oversized output, retry limit, circuit breaker, timeout and tenant quotas; no fake success. |
| T20 | Browser SSE refresh/disconnect/gap/duplicate/out-of-order/expired auth: resync and no stale sensitive state; no optimistic approval success. |
| T21 | File traversal, symlink, malformed/oversize input, REST SSRF/redirect, MCP schema drift and unauthorized callbacks blocked. |
| T22 | XSS/CSRF/auth expiry and revocation, secrets redaction, scoped API errors, audit failure blocks write; telemetry outage doesn't alter outcome. |
| T23 | Evaluation report independently correct, versioned, no holdout leakage; baseline comparison inconclusive on mismatch; feedback reviewed. |
| T24 | Load test reports p95 admission, throughput, queue delay and provider throttling, hardware/config/sample size; no fabricated metrics. |
| T25 | Backup restore app and Temporal data under documented consistency/reconciliation procedure; recover and verify external state. |
| T26 | Fresh clone reproducible Compose deployment, health checks, real browser journey, no manual hidden setup, actual CI artifacts. |
| T27 | UI keyboard/mobile/a11y, empty/error/loading/offline states, route-specific real APIs, graph performance and secret-free browser. |
| T28 | Supply-chain scans, least privilege, locked versions, no credentials in Git history or `.kiro`, correct licence and disclosure. |

Property-based tests (Hypothesis) generate state transitions, duplicate IDs, concurrent revisions, approval binding combinations, policy precedence and malformed payloads. Assert deny wins, no dispatch without current authorization, terminal state has no unresolved effect, stale fact excluded. TypeScript unit tests (Vitest) cover proposal gateway and UI transformation, Playwright browser tests use real API. Chaos cases inject termination, lost responses, timeouts, network disconnect, stale leases, migration/replay, outbox duplicate, telemetry failure and DB outage. Separate performance and provider quality tests; report skipped, failed and passed distinctly. Never alter tests merely to match broken implementation. Independent reviewers inspect critical changes and test oracles.

## 15. Non-functional targets, deployment and operations (SRD)

Proposed targets, not benchmarks: p95 API admission <=200 ms excluding inference on defined local/hosted hardware; 100 concurrent accepted workflows under bounded queue load, not 100 simultaneous model calls; frontend initial compressed JS target <=300 KB where feasible (lazy graph/chart modules), LCP <=2.5s, INP <=200ms under documented test conditions; WCAG 2.2 AA target; zero unauthorized side effects within security test suite; recovery tested for interrupted workflows. Measure actual results, cold/warm, sample count, concurrency, provider limits, hardware and database sizes. 99.9% availability is a future SLO for redundant production topology, not single Compose. Define numerator successful eligible requests and measurement window; set RTO/RPO with customer and verify restore drills before claiming them. No arbitrary million-user claim. Use async I/O where supported, avoid blocking FastAPI loop with synchronous model/DB work, worker pools and bounded queues, DB connection pooling, pagination, indexed queries, resource limits, graceful shutdown and health checks.

Deployment profiles: `dev` (local secrets/env), `test` (ephemeral databases and services), `demo` (isolated tenant, public ingress, restricted capabilities, quota and reset procedure), `production` (customer-configured connectors, OIDC, TLS, secrets, no examples). One documented `docker compose --profile demo up --build` or equivalent verified command; production profile separately documented, no demo seed or default credentials. Pin official supported Temporal/Postgres images; use supported production configuration rather than claiming dev server HA. Migrations performed once via explicit job, version compatible, backup before destructive changes, roll forward/backout strategy. Version workers and replay tests before upgrades, graceful drain. Persistent volumes, resource caps, readiness checks, health dependencies, no root containers where feasible, least privilege filesystem/network. Do not expose internals. Measure full-stack RAM/CPU/disk startup; if budget insufficient choose authorized local self-hosting with safe public demo ingress or verified free infrastructure, not a fake live URL. Confirm service terms, sleeping/ephemeral storage limitations, TLS, demo lifetime through judging. Public demo isolated and protected from arbitrary writes/abuse; judges credentials in private submission form only. Kiro credits not model inference/hosting entitlement. Prefer no new spend; no paid provisioning without owner approval. Provider/config access must be tested early; if free inference is unavailable, report blocker, use approved compatible local/free provider only after spike. No secrets printed or committed. Recovery runbook: DB and Temporal backups, restore consistency, reconcile external intents before resuming, verify policy/activation versions and event projections; no claim full failover before test. Operational guide documents capacity, alert thresholds, logs, health, backup retention and known limitations.

## 16. Implementation phases and Kiro Crew workstreams

Time-box to deadline, not arbitrary code volume. Suggested milestone sequence (IST): Dec 2 foundations and governed read workflow, Dec 3 write approval/recovery/evidence and functional UI, Dec 4 verification, hosted deployment and submission. Run hosting/provider feasibility in phase 0 rather than waiting until the last day. At each milestone, record an executable demo path and feature/test status (pass/fail/skipped/blocked). If resources or deadline force trade-offs, preserve the full architecture and menu information design but defer non-safety-critical breadth transparently; never ship an unsafe write path. Critical safety and real integration are release gates, not a target to remove. No automatic framework swap, production action or expenditure without documented owner approval. Critical path: actual provider + Temporal + PostgreSQL + real adapter vertical slice → policy and recovery → evidence/UI → deployment/verification. Do not create more technology alternatives unless spike fails. Work in small reviewed commits; task dependencies and merge ownership explicit. One integration owner owns shared schemas and migrations, each Crew role owns module boundaries. Parallelize frontend shell and independent test oracle after API/domain contract freeze, not before. No concurrent edits to same contract/migration without coordination.

| Phase | Tasks / deliverable / stop condition |
|---|---|
| 0 — compatibility spike | Check actual Pi SDK version/provider strict structured proposal; Python Temporal activity/approval signal and worker kill/restart; DB migration + RLS isolation; real file/SQL/REST connectivity; measure memory and verify hosting path. Document commands and outcomes; if failure, stop affected path, propose ADR, do not silently replace. |
| 1 — foundations | Monorepo, locks, domain/ports, schema, auth/RLS, CI, example/test isolation, Compose profiles, safe configs, contract registry and run API. Tests T01–T02/T06/T11. |
| 2 — governed runtime | Temporal deterministic workflow, outbox, planner/context/Pi, budgets, policy, Presidio, approvals, executor, adapters, receipts/reconciliation, steering. Test critical T03–T19/T21–T22. |
| 3 — evidence and UI | Validation/shadow, independent eval, activation/invalidation, feedback, event projection, all menu routes with minimum real data, Mission Control/graph/context/approval/eval; T20/T23/T27. |
| 4 — release | Browser and chaos tests, CI clean clone, resource/load/backup tests, secret/license scan, deployment and runbook, actual measurements, demo video/submission. T24–T28. |

Crew roles: architecture/contract lead, runtime/backend engineer, connectors/security engineer, frontend/UX engineer, evaluation/QA/SRE reviewer. Independent reviewer cannot simply self-approve own changes; reviewer uses separate fresh context if supported. Use Kiro specs for each vertical slice, steering rules, hooks triggering actual relevant tests, custom agents for narrowly scoped work, MCP for development integrations only when authorized, property-based tests. No artificial Kiro usage evidence; record what features actually did. Runtime MCP distinct from development-time Kiro MCP. Kiro must verify native spec/hook formats from installed version. `requirements.md` with stable RF/T IDs and testable acceptance criteria; `design.md` with HLD/LLD and ADRs; `tasks.md` with dependencies and checkpoints. Steering: product scope, architecture boundaries, security invariants, test isolation, UI quality, no fabricated results, evidence requirements. Hooks: schema changes→contract tests; adapter changes→security/contract tests; policy changes→property tests; UI changes→typecheck/Playwright; pre-release→full CI/secret scan. Avoid hooks that expose secrets or duplicate expensive tasks. Keep `.kiro` checked in, no credentials. Use versioned requirements traceability table. No direct push/deploy to external production or spending beyond authorized scope; report final status for owner approval.

**Learning handoff:** record a request walkthrough from React → FastAPI → outbox → Temporal → context → Pi → policy → approval → adapter → verifier → run store → SSE; document why each exists, interfaces, relevant files, tradeoffs, failure/recovery examples and how to build a minimal version independently. Interview study order: customer discovery; SOLID/ports; Pi tool proposal and context; Temporal and state; connector contracts; policy/PII; idempotency/concurrency; evaluation/trace; deployment/scaling. Include honest limitations and actual measured evidence, not resume claims until verified.

### Delivery checklist for the single handoff

Before coding, derive PRD/FRD/SRD/HLD/LLD, API/data contracts, harness, security, UI/UX, evaluation, test, deployment, ADR and traceability sections into Kiro-native artifacts without contradicting this baseline. Freeze the contract schema first; independently review it before parallel work. The engineering owner accepts changes only with an ADR and tests. Prioritize three functional demonstrations: shadow no-write, authorized verified action, and failure recovery/stale activation. One polished end-to-end product path beats ten decorative screens. Full menu architecture remains documented; release status must distinguish implemented and deferred. Produce exact commands, actual test output, reproducible performance/evaluation reports, known limits and a final evidence manifest. No fake "all tests green" assertion.

## 17. Traceability matrix (initial baseline)

| Requirements | Architecture / modules | Tests |
|---|---|---|
| RF-01 connector onboarding | Forge registry, adapter ports, privacy/security | T01,T03,T06,T21 |
| RF-02 contracts & versioning | Workflow Studio, registry, canonical revisions | T10,T17,T18,T27 |
| RF-03 shadow | Evidence, read-only adapters, baseline | T03,T16,T23 |
| RF-04 activation | Manifest, current policy and revocation | T09,T17,T23 |
| RF-05 run and steering | API, outbox, Temporal, Run Store | T05,T11,T14,T15,T20 |
| RF-06 approvals | Approval store, policy, UI | T06,T09,T14,T20 |
| RF-07 execution | Pi, context, policy, executor, verify | T04,T07,T08,T12,T13,T18,T19,T22 |
| RF-08 evaluations/feedback | Evaluation Lab, grader, artifacts | T16,T17,T23 |
| RF-09 administration | Identity, governance, profiles, operations | T06,T08,T21,T22,T28 |
| SRD reliability/performance | topology, admission, queues, recovery | T05,T12,T15,T19,T24,T25,T26 |
| SRD architecture/UI/test isolation | domain ports, Compose, frontend | T01,T02,T20,T26,T27,T28 |

Kiro must expand matrix with actual file/function/test references and evidence links; every MUST is traced to implementation and test or marked blocked. No feature marked done solely because a file or screen exists.

## 18. Hackathon release and demo plan

Kiroween 2026 (Frankenstein): deadline Friday 4 Dec 2026, 2 PM PT = Saturday 5 Dec, 3:30 AM IST; internal target 4 Dec 10 PM IST. Project newly created during Oct 30–Dec 4 submission period, public GitHub repository with detectable open-source licence (propose MIT if dependency obligations permit; verify), source/assets/instructions and root `.kiro` directory retained. Functional application URL, private judge credentials if needed, clear product description and public YouTube demo under 3 minutes, actual Kiro usage write-up. No third-party music/trademarks without rights. Five judging criteria equally weighted: impact, technological implementation/Kiro use, design, innovation, presentation. Optional Best Demo and Bonus Blog Prize (third-party public post with required mention during period); social bonus only if actual compliant post starts with required hashtag. Best Kiro Crew App only if actual eligible Crew application, not just development usage. Recheck official rules immediately before submission and do not claim eligibility/prize. Do not expose employer data or judge credentials. Keep public repo available through judging per rules. No automatic submission or account actions unless explicitly authorized.

Suggested 2:45 demonstration: 0:00–0:15 show live Mission Control and business problem; 0:15–0:45 connector validation and versioned contract; 0:45–1:15 real shadow comparison with deterministic evidence and PII protection; 1:15–1:45 evidence-bound activation and exact approval; 1:45–2:15 execute and verify receipt, pause/restart or stale approval demonstration; 2:15–2:35 trace/context inspector and invalidated activation; 2:35–2:45 show actual Kiro specs/hooks/steering. Use preconfigured authorized demo, no false timings or hardcoded metrics, edit out idle wait. If a feature is incomplete, don't depict it as working. Prepare actual README, screenshots, architecture, install steps, example config, limitations, security reporting instructions and actual test/eval report. Keep README product-focused; competition details in submission write-up. Verify public URL from another browser/account and judge access before submission.

## 19. Reference sources and constraints

Primary references (verify current versions at build time):
- Kiro competition: https://kiroween.devpost.com/ and https://kiroween.devpost.com/rules (2026 edition; deadline and submission constraints); Kiro docs https://kiro.dev/docs/.
- Pi upstream: https://github.com/earendil-works/pi ; lower-level model interface https://github.com/earendil-works/pi/blob/main/packages/ai/README.md ; agent loop https://github.com/earendil-works/pi/blob/main/packages/agent/README.md. Pin actual package version and validate provider contracts.
- Temporal: https://docs.temporal.io/workflow-definition ; https://docs.temporal.io/activities ; https://docs.temporal.io/ ; verify self-host, retry, payload and workflow versioning docs for chosen release.
- Presidio: https://microsoft.github.io/presidio/ (automated detection is not complete).
- PostgreSQL: https://www.postgresql.org/docs/current/ddl-rowsecurity.html ; https://www.postgresql.org/docs/current/mvcc.html.
- MCP: https://modelcontextprotocol.io/ ; pin protocol and SDK versions; trust boundaries remain ours.
- OWASP: https://genai.owasp.org/ ; threat model and adversarial tests based on relevant agentic risk categories, not a certification.
- OpenTelemetry: https://opentelemetry.io/docs/specs/semconv/gen-ai/ ; version conventions, avoid sensitive attributes.
- React Flow: https://reactflow.dev/ ; accessibility https://www.w3.org/TR/WCAG22/ ; frontend targets https://web.dev/vitals/.
- Elephant-Goldfish Model: https://github.com/google/elephant-goldfish-model ; https://github.com/google/elephant-goldfish-model/blob/main/docs/designs/review.md ; independent fresh contexts required.

## 20. Review protocol and audit trail

This document is the Elephant's consolidated specification. True Goldfish review requires independent fresh-context subagents that see the target document and explicitly referenced sources, not the conversation or prior reviewers. This environment does not expose a verified fresh-context subagent facility; do not mislabel same-assistant review as official EGM. Before implementation, Kiro/Codex must invoke supported independent fresh-context reviewers, record findings, classify PROPOSE FIX vs CONTEST, obtain owner approval for material architecture changes, rewrite approved corrections, and repeat fresh reviews. If no supported independent reviewer mechanism exists, report blocked rather than claim EGM completion. Use the upstream protocol rather than inventing a compatible interface. Initial author-side adversarial passes and automated structural checks below are not proof of implementation correctness. 

### Author-side corrective review record (completed; not independent EGM)

| Round | Findings and actual amendments | Three post-correction verification passes (contract/text coverage) |
|---|---|---|
| 1 — distributed execution and state | Dispatch/receipt failure windows; expiring resource reservations and stale workers; durable command inbox and delivery vs application ack; approval reuse and nonterminal reconciliation. Rewrote §7. | State ownership and revision coverage; concurrency/uncertain effect coverage; transition/dedupe consistency coverage. All textual checks passed. |
| 2 — security, context, evaluation | Internal service auth and egress isolation; context dependency vector and stale inference invalidation; unknown usage accounting; independent verification, holdout isolation and demo privilege restrictions. Rewrote §§6, 9, 12. | Identity/egress/isolation coverage; stale context and authoritative facts coverage; evidence/approval coverage. All textual checks passed. |
| 3 — interface and delivery | Missing membership/grant/feedback admin routes; client event reducer, tenant-switch cache purge and committed approvals; early hosting spike, scope discipline and precise delivery traceability. Rewrote §§10, 11, 16. | 13 menu/API coverage; deployment and scope honesty; requirement/test/submission traceability. All textual checks passed. |

Structural verification: numbered sections 0–20, 12 ADRs, 9 functional requirement IDs, 28 acceptance test IDs and balanced code fences. This is a documentation coverage check, not execution or formal proof. No application has been built or tested here.

### Independent EGM gate for Kiro (pending, mandatory)

Use https://github.com/google/elephant-goldfish-model and its installed supported review protocol. Spawn fresh-context reviewers per cycle, with only this target and explicit upstream references. Round A: architecture and feasibility; B: state/concurrency/security/context; C: UI/API/evaluation/traceability. After applying approved fixes, run three fresh verification reviews of the revised file per correction round; if a reviewer finds a new critical issue, fix and restart verification. Each reviewer cites exact section, severity, counterexample, proposed edit and acceptance test. The Elephant resolves disagreements with evidence, preserves owner-approved intent and records revision history. If fresh-context tools are unavailable, stop the formal review and report the blocker; do not impersonate independent reviewers. No implementation begins until critical issues are resolved or owner explicitly approves a documented non-safety-critical scope change. Maintain review records without private data or secrets.

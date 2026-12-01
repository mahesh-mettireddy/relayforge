# RelayForge SRD: system, non-functional, observability and data-lifecycle requirements

Status: draft for independent review. Derived from the handoff ([handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md), cited as H§n). Where this document and the handoff disagree, the handoff wins until an ADR records an approved change (see [README.md](README.md)).

Nothing in this document is a measurement. Every number is either a target copied from the handoff or a placeholder that a named test must replace with a measured value. No application has been built or run.

## 1. Scope, keywords and conventions

- MUST is a release requirement, SHOULD is a design default, LATER is not a release claim (H§0).
- Row format: `ID | Requirement | Source H§ | Verification (T-ids) | Owner role`.
- ID prefixes owned here: `NFR`, `OBS`, `RET`. Other prefixes (INV, RF, T01..T28, ADR-nn, API, SEC, DATA, STM, HAR, CTX, EVAL, UI) are cited by name and defined elsewhere.
- "Target" means a proposed value from H§15. A target becomes a requirement result only after a test reports a measured value with sample count, hardware and conditions.
- Owner roles use the Crew roles of H§16:

| Code | Role |
|---|---|
| ARCH | Architecture and contract lead |
| RUNTIME | Runtime and backend engineer |
| SECENG | Connectors and security engineer |
| FE | Frontend and UX engineer |
| QA-SRE | Evaluation, QA and SRE reviewer |

- "Hardware note" in this document always means: record CPU count, RAM, disk type, OS, container runtime limits and Docker VM allocation. The measured host used for planning (2 Dec 2026) had 8 logical CPUs, 7.9 GB RAM total with about 1.1 GB free at check time, 35.9 GB free disk, Windows. Those are planning constraints from a one-time check, not benchmark conditions.

## 2. Non-functional requirements (NFR)

### 2.1 Performance and capacity targets (H§15)

All rows in this table are targets. The "Measurement method" column says how the number will be produced. None of these numbers has been measured.

| ID | Requirement (target, not a benchmark) | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| NFR-01 | p95 API admission latency (POST /v1/runs through durable DB commit, excluding inference) MUST be reported against a target of <= 200 ms on defined local and hosted hardware. | H§15 | T24 | RUNTIME |
| NFR-02 | The system MUST sustain 100 concurrent accepted workflows under bounded queue load. The unit is accepted workflows, not simultaneous model calls. | H§15 | T24 | RUNTIME |
| NFR-03 | Initial compressed JavaScript for the first route SHOULD be <= 300 KB where feasible. Graph and chart modules MUST be lazy-loaded. | H§15, ADR-01 | T27 | FE |
| NFR-04 | Largest Contentful Paint SHOULD be <= 2.5 s under documented test conditions. | H§15 | T27 | FE |
| NFR-05 | Interaction to Next Paint SHOULD be <= 200 ms under documented test conditions. | H§15 | T27 | FE |
| NFR-06 | The UI MUST target WCAG 2.2 AA. This is a target, not a certification claim. | H§15, H§11 | T27 | FE |
| NFR-07 | Unauthorized side effects within the security test suite MUST be zero. | H§15 | T07, T16, T21, T22 | SECENG |
| NFR-08 | Recovery of interrupted workflows MUST be tested (worker termination, restart, replay). | H§15, H§7 | T05, T15, T25 | RUNTIME |

Measurement method for NFR-01 and NFR-02 (to be fixed in the performance test plan owned by TEST_STRATEGY and run in T24):

- Load generator on a separate process from the system under test. Record whether it shares the host.
- Warm and cold runs reported separately. Cold means a fresh stack start with empty caches and connection pools.
- Sample: at least the number of requests needed to state a p95 with the sample count shown. The minimum sample size is chosen before the run and recorded in the report. No percentile is reported from fewer than 20 samples (placeholder rule; the test plan may raise it).
- Concurrency levels reported as a series (for example 1, 10, 50, 100 accepted workflows), not a single point.
- Report p50, p95 and max, error rate, queue delay, and Temporal task-queue backlog.
- Model calls in T24 use the real provider if a key is configured. Provider throttling (429 and retry advice) is reported as its own line. If no provider is available, inference-free admission and queue measurements are reported and the model-dependent part is marked SKIPPED, never PASS.
- Database size at test time (rows per main table) is recorded, because index and query behaviour depends on it.
- Frontend numbers (NFR-03..05) come from a production build, a stated browser, a stated CPU and network throttle, and at least 5 repeated runs with the median and spread reported.

### 2.2 Reporting and honesty rules

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| NFR-09 | Every reported performance figure MUST carry: cold or warm, sample count, concurrency, provider limits in force, hardware note, database sizes. A figure without these MUST NOT appear in docs, UI or the demo. | H§15, H§12, H§18 | T24 | QA-SRE |
| NFR-10 | The system MUST NOT claim a million-user or other unmeasured scale. | H§15 | T24 | ARCH |
| NFR-11 | The UI Operations menu MUST show "unknown" or "unavailable" for any metric not measured, and MUST NOT display invented SLOs. | H§11, H§15 | T27 | FE |
| NFR-12 | Metrics shown to users MUST show the time window and sample size, and MUST distinguish "no data" from zero. | H§11, H§13 | T27 | FE |
| NFR-13 | Reports of tests MUST list passed, failed and skipped separately. A skipped live-provider test MUST NOT be counted as passed. | H§14 | T24, T26 | QA-SRE |

### 2.3 Availability, RTO and RPO

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| NFR-14 | Availability statement: 99.9% availability is a future SLO for a redundant production topology only. It MUST NOT be claimed for single-machine Docker Compose. Single-host Compose provides reproducibility, not high availability, and no HA claim may be made from it. | H§15, ADR-10, H§2 | T26 | ARCH |
| NFR-15 | Before any SLO is published, the numerator (successful eligible requests), the eligibility rule and the measurement window MUST be defined. | H§15 | review | QA-SRE |
| NFR-16 | RTO and RPO MUST be set with the customer. They MUST NOT be claimed until a restore drill has verified them. | H§15, H§13 | T25 | QA-SRE |
| NFR-17 | No full failover claim MAY be made before a failover test has run. | H§15 | T25 | QA-SRE |

Notes on NFR-14: a production HA topology (redundant ingress, API, worker, model gateway, a supported Temporal multi-node deployment, HA PostgreSQL, backups and failover drills) is LATER (H§2). The demo and development stacks run on one host and have one failure domain for the host, the Docker VM and each single-instance container (see [HLD.md](HLD.md) failure domains).

### 2.4 Resource, concurrency and API behaviour

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| NFR-18 | FastAPI request handlers MUST use async I/O where the library supports it. Synchronous model, database or connector work MUST NOT block the event loop. | H§15 | T24 | RUNTIME |
| NFR-19 | Worker pools, bounded queues, database connection pooling, cursor pagination, indexed queries, container resource limits, graceful shutdown and health checks MUST all be present. | H§15 | T19, T24, T26 | RUNTIME |
| NFR-20 | SSE connections and per-client buffers MUST be bounded. A slow client MUST be disconnected and reconnect. Proxy buffering MUST be disabled for the stream and keepalive and timeouts set. | H§10 | T20 | RUNTIME |
| NFR-21 | Uploads, artifacts, adapter results and model outputs MUST have enforced size and time bounds. | H§9, H§8, H§5 | T19, T21 | SECENG |

## 3. Reliability and recovery requirements

All rows in this section MUST be met on every implemented path (H§0). Behavioural detail (state machines, protocols) lives in LLD; these rows state the requirement and its test.

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| NFR-22 | Restart recovery: after a worker, API or relay process is killed and restarted, in-flight runs MUST resume with the same stable application run ID, state, pending approvals and pending actions. Recovery MUST cover the interval between recording a receipt and signalling progress: the restarted process re-reads the existing receipt and MUST NOT re-dispatch a verified action. (INV-12, INV-13) | H§7 | T05, T12 | RUNTIME |
| NFR-23 | A periodic, bounded reconciler MUST recover orphan runs, stale outbox claims, expired leases and accepted-but-unapplied commands. Each reconciler pass MUST have a bounded batch size and duration. | H§7 | T15 | RUNTIME |
| NFR-24 | The system MUST use a transactional outbox for every change that crosses the database and Temporal. It MUST NOT claim an atomic transaction spanning the two. A crash after send and before acknowledgement MUST be safe through command-ID dedupe in a durable inbox. No permanent in-memory dedupe. | H§7 | T15 | RUNTIME |
| NFR-25 | Outbox delivery acknowledgement and application acknowledgement MUST be exposed as separate facts and reconciled. A late command MUST NOT resurrect a terminal run. | H§7 | T15 | RUNTIME |
| NFR-26 | Backpressure: when admission limits are reached the API MUST return 429 (rate or quota) or 503 (service unavailable) with retry advice, with jitter in the advised interval. It MUST NOT accept work it cannot durably queue. | H§7, H§10 | T19, T24 | RUNTIME |
| NFR-27 | All queues MUST be bounded, with admission limits. An unbounded in-memory queue MUST NOT exist on a request or workflow path. | H§7 | T19, T24 | RUNTIME |
| NFR-28 | Model, read and write activities MUST run in separate bounded concurrency pools or queues, so that model latency cannot starve reads or writes. | H§7 | T19, T24 | RUNTIME |
| NFR-29 | Tenant quotas MUST be fair: one tenant exhausting its quota MUST NOT prevent another tenant's admission within the other tenant's quota. The same per-tenant admission limits MUST apply to evaluation and validation runs. | H§7, H§9 | T06, T19 | RUNTIME |
| NFR-30 | Every outbound call (model, connector, database) MUST have a deadline and be cancellable. Retries MUST be bounded, use jitter, and be counted across attempts as a retry budget. | H§7, H§5 | T19 | RUNTIME |
| NFR-31 | Each adapter MUST enforce timeout, retry policy, circuit breaker and rate limit. | H§7, H§8 | T19 | SECENG |
| NFR-32 | Persisted approval waits MUST release workers. A wait MUST NOT occupy a worker slot or hold a database lock. Approval timeout MUST escalate or expire. | H§7, H§13 | T05, T09, T14 | RUNTIME |
| NFR-33 | Database locks MUST NOT be held during model, external or human waits. Lock ordering MUST be stable and deadlock retry bounded. | H§7 | T13 | RUNTIME |
| NFR-34 | Workflow history MUST be bounded: configure history limits, use Continue-As-New only at a safe checkpoint, carry pending command and dedupe references, and keep the stable application run ID. Large data MUST stay out of Temporal history. | H§7, ADR-09 | T05 | RUNTIME |
| NFR-35 | Workflow code changes MUST be covered by replay tests. Incompatible workflow definitions MUST use worker version drain (see [DEPLOYMENT.md](DEPLOYMENT.md) DEP-RB-04). | H§7, H§15 | T05 | RUNTIME |
| NFR-36 | An outcome that is not known MUST be recorded as unknown and reconciled. It MUST NOT be reported as success or failure without evidence. A non-idempotent write with unknown outcome MUST NOT be retried automatically. (INV-12, INV-13) | H§7 | T12 | RUNTIME |
| NFR-37 | Telemetry MUST NOT be used as a queue or as a source of truth. (INV-03, INV-19) | H§7, H§13 | T22 | RUNTIME |
| NFR-38 | Graceful shutdown: on termination signal a process MUST stop taking new work, finish or hand back in-flight work within a bounded grace period, and release claims. | H§15 | T05, T26 | RUNTIME |
| NFR-39 | A telemetry exporter outage or collector outage MUST NOT change business outcomes. | H§13, H§3 (TelemetryPort) | T22 | RUNTIME |
| NFR-40 | A database outage MUST produce explicit unavailable responses (503), never a fabricated success. | H§14, H§0 | T19 | RUNTIME |

## 4. Scalability bounds

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| NFR-41 | The scalability claim is bounded to: 100 concurrent accepted workflows under bounded queue load (NFR-02). It is not 100 simultaneous model calls. The number of simultaneous model calls is limited by the model pool size and provider rate limits and MUST be reported as a separate measured figure. | H§15 | T24 | RUNTIME |
| NFR-42 | P0 executes write steps serially within a run. Bounded parallel read steps are allowed only where the contract and adapter explicitly allow it and deterministic dependency checks pass. No agent swarms. | H§5 | T13, T19 | RUNTIME |
| NFR-43 | Reads from independent resources MAY run in parallel within tenant, provider and connector limits. Across runs, a lease or fencing token, or a durable reservation, MUST prevent conflicting dispatch. | H§7 | T13 | RUNTIME |
| NFR-44 | Artifact storage in PostgreSQL (ADR-09) MUST enforce per-tenant quotas and size limits. Replacement by an object store is LATER (P1/P2). | ADR-09, H§1 | T19 | RUNTIME |
| NFR-45 | Search is PostgreSQL full-text first (ADR-11). pgvector MUST NOT be added without a measured retrieval need. | ADR-11, H§6 | review | ARCH |
| NFR-46 | A single-host stack has hard limits set by host memory. The footprint MUST be measured (SPK-08) before the stack is claimed to run on any host. See [TRD.md](TRD.md) SPK-08 for the RAM budget estimate. | H§15, H§16 | T26 | QA-SRE |

## 5. Observability requirements (OBS)

Observability uses three separate channels (H§13). They MUST NOT be merged.

| Channel | Purpose | Sampling | Authority |
|---|---|---|---|
| Structured logs | Diagnostics for operators | Level-based filtering only | None. Never used as audit or queue. |
| OpenTelemetry traces and metrics | Operational diagnostics, latency, rates | Sampled for traces. Metrics are aggregated. | None. Owned diagnostic telemetry only (H§7 "OpenTelemetry owns diagnostic telemetry"). |
| Business audit events | Required evidence of actors, decisions and effects | Never sampled | PostgreSQL (audit_events). Immutable to the runtime application role. |

### 5.1 Channels, correlation and safety

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| OBS-01 | The system MUST emit structured logs, OpenTelemetry spans and metrics, and mandatory business audit events as three separate channels. | H§13, ADR-08 | T22 | RUNTIME |
| OBS-02 | Every log line, span and audit event MUST carry, where the value exists: tenant-safe ID, run ID, plan revision, step ID, logical action ID, attempt ID, policy rule and version, trace ID, model profile, duration and outcome. "Tenant-safe ID" means an opaque identifier that does not reveal the tenant name or any customer data. | H§13 | T22 | RUNTIME |
| OBS-03 | Trace context MUST propagate across processes (browser to API, API to outbox relay, relay to Temporal, workflow to activities, Python worker to the Pi reasoning worker). Asynchronous work MUST be linked to the originating trace by span links where a parent-child relationship is not valid. | H§13 | T22 | RUNTIME |
| OBS-04 | Logs, spans, metrics and exceptions MUST NOT contain raw prompts, raw model responses, credentials, PII or hidden chain-of-thought. Debug logging MUST stay safe when an exception is logged. | H§13, H§9 | T08, T22 | SECENG |
| OBS-05 | The system MUST NOT capture hidden chain-of-thought. Short model-provided decision summaries MUST be labelled as model-provided and kept distinct from the authoritative policy decision. | H§13 | T22 | RUNTIME |
| OBS-06 | OpenTelemetry attribute naming SHOULD follow the OpenTelemetry GenAI semantic conventions at a version pinned in the stack decision, and MUST avoid sensitive attributes. The pinned semconv version is recorded in [TRD.md](TRD.md). | H§19 | review | RUNTIME |

### 5.2 Spans

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| OBS-07 | Spans MUST be emitted for: API admission; Temporal activity; context assembly; inference; policy evaluation; approval wait; connector call; verification; evaluation. | H§13 | T22 | RUNTIME |
| OBS-08 | The approval-wait span MUST NOT hold a worker or any open resource. It is a recorded interval between persisted request and persisted decision, not a blocked call. | H§13, H§7 | T05, T09 | RUNTIME |

### 5.3 Metrics and label cardinality

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| OBS-09 | Metrics MUST cover at least: admission latency; queue latency; active runs; denied actions; approval wait time; retries; uncertain outcomes; context budget use; connector latency and error; model latency and error; recovery time. | H§13 | T22, T24 | RUNTIME |
| OBS-10 | Metric labels MUST come from small, bounded sets (for example status, capability ID, outcome class, adapter ID, model profile ID, error code). Run ID, action ID, attempt ID, user ID, tenant ID, trace ID, request path with IDs, prompt text and free-text error messages MUST NOT be metric labels. Those identifiers belong on logs, spans and audit events. | H§13 | T22 | RUNTIME |
| OBS-11 | The set of allowed label keys and their maximum cardinality MUST be declared in code and checked by a test that fails when an unlisted label appears. | H§13 | T22 | QA-SRE |
| OBS-12 | Per-tenant metric breakdowns, if provided, MUST use a bounded tenant count and an opaque tenant-safe ID, or be restricted to the audit and operations projection instead of OTel labels. (Gap: H§13 does not say whether tenant is allowed as a metric label; see Open issues.) | H§13 | T22 | ARCH |
| OBS-13 | Token metrics MUST distinguish estimated input tokens, actual input and output tokens, and cached and reasoning tokens where the provider reports them. | H§6, H§13 | T18, T24 | RUNTIME |
| OBS-14 | Unknown cost or unknown token usage MUST be recorded as unknown, not zero. The Operations and Context Inspector views MUST show "unknown". Budget accounting MUST treat unknown usage conservatively and MUST NOT treat it as free. (INV-17) | H§13, H§6 | T18, T19 | RUNTIME |
| OBS-15 | Metric and trace data MUST NOT be used to enforce policy or budgets. | H§7 | T22 | RUNTIME |

### 5.4 Audit and failure behaviour

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| OBS-16 | Mandatory audit events MUST be persisted before a consequential dispatch and after its result. They record a safe actor and reason. They MUST NOT be sampled. (INV-19) | H§13, H§7 | T22 | RUNTIME |
| OBS-17 | The audit store MUST be immutable to the runtime application role (append-only grants). No document may claim audit is tamper-proof or immutable to database superusers. | H§13, H§9 | T22 | SECENG |
| OBS-18 | If audit persistence fails, the write MUST be blocked. (INV-19) | H§13 | T22 | RUNTIME |
| OBS-19 | If the telemetry exporter or collector fails, business execution MUST continue provided required audit persistence succeeds. The failure MUST be visible as a degraded-telemetry signal in logs and the Operations view. | H§13, H§3 | T22 | RUNTIME |
| OBS-20 | The UI timeline MUST come from the persisted run-event projection, not from the sampled OTel stream. | H§13 | T20, T27 | FE |
| OBS-21 | Operational tracing MAY be sampled. The sampling rate MUST be configuration, recorded in the Operations view, and MUST NOT apply to audit events. | H§13 | T22 | SECENG |
| OBS-22 | Audit events MUST contain safe references and counts or rule IDs, not sensitive strings, and MUST NOT duplicate PII when recording old and new values. | H§9, H§6 | T08 | SECENG |
| OBS-23 | A trace ID MUST be stored on audit and run events so that an operator can pivot from the business record to the trace when the trace exists. A missing trace (not sampled) MUST NOT be treated as an error. | H§10, H§13 | T22 | RUNTIME |
| OBS-24 | Alert thresholds and capacity numbers in the operational guide MUST be derived from measured results (T24, SPK-08). Thresholds not yet measured MUST be listed as "to be set after measurement". | H§15 | review | QA-SRE |

## 6. Data lifecycle: retention, deletion, erasure, export and backup (RET)

H§13 and H§6 define the behaviour but give no retention periods. This section states the requirements and leaves every period as a configurable policy value. No default period is invented here. Each retention period is set per data category by the workspace retention setting (H§4 RF-09, H§10 `/v1/workspace-settings`) and recorded with the policy revision. See Open issues for the gap.

### 6.1 Data categories

| Category | Where it lives | Notes |
|---|---|---|
| Business records and entity revisions | Run Store (PostgreSQL) | Current value plus immutable history within retention (INV-06, INV-07) |
| Audit events | Run Store | Mandatory evidence. Minimal safe references (INV-19) |
| Run events | Run Store | UI projection. Safe payloads only |
| Artifacts | Artifact Store (bounded PostgreSQL storage, ADR-09) | Tenant, sensitivity, checksum, TTL |
| Caches, retrieval indexes, summaries | Run Store, process caches | Derived. Purged on supersession or deletion |
| Temporal workflow history | Temporal persistence and visibility databases | Opaque IDs and bounded sanitized results only (H§7) |
| Telemetry (logs, traces, metrics) | Collector or backend | Sampled, no PII |
| Backups | Backup storage | Encrypted. Expire by policy |
| Evaluation datasets and feedback | Run Store | Reviewed and sanitized before inclusion |

### 6.2 Requirements

| ID | Requirement | Source H§ | Verification (T-ids) | Owner role |
|---|---|---|---|---|
| RET-01 | A retention policy MUST exist per data category (at least those in 6.1), set as versioned workspace configuration. The policy MUST name a period or an explicit "retain until deleted" decision. A category with no policy MUST NOT be silently kept forever. | H§9, H§13 | T25, T28 | SECENG |
| RET-02 | Retention jobs (purge jobs) MUST retry, verify their result, and record the outcome. A purge job that cannot verify deletion MUST report failure. | H§9, H§7 (retention_jobs) | T25 | RUNTIME |
| RET-03 | Deletion, correction, supersession, expiration and legal retention MUST be treated as distinct operations with distinct audit records. | H§6 | T10 | RUNTIME |
| RET-04 | Supersession: a newer verified revision replaces the older value in active context, retrieval, caches and summaries. The superseded revision MUST remain as authorized historical evidence within retention. (INV-06, INV-07) | H§6 | T10, T18 | RUNTIME |
| RET-05 | Erasure MUST remove active data, search and retrieval index entries, cache entries and artifact references. It MUST then expire history according to policy. | H§6 | T10, T25 | SECENG |
| RET-06 | Erasure MUST NOT delete mandatory audit evidence without an authorized retention process. Audit MUST be minimized to safe references so that erasure of the underlying data leaves no sensitive content in the audit trail. | H§6, H§13 | T22 | SECENG |
| RET-07 | The retention process that may remove mandatory audit rows MUST be a separate privileged role and procedure, not the runtime application role, and each use MUST be audited. (Gap: H§7 and H§13 do not name this role; see Open issues.) | H§7, H§13 | T22 | SECENG |
| RET-08 | The system MUST NOT promise instant removal of data from immutable backups. Documentation MUST state the backup expiry period and that erased data persists in backups until they expire. | H§6, H§13 | T25 | QA-SRE |
| RET-09 | Backups MUST be encrypted and tested by restore. Backup expiry MUST be enforced and documented. (See Open issues on demo at-rest encryption.) | H§13, H§9 | T25 | QA-SRE |
| RET-10 | A restored backup MUST NOT re-introduce erased data into active use. After a restore, the retention and erasure log MUST be replayed or re-applied before the system accepts traffic. | H§6, H§13 | T25 | QA-SRE |
| RET-11 | Temporal history MUST NOT contain sensitive raw content. The Temporal namespace retention period for closed workflows MUST be set explicitly (value chosen in SPK-02) and documented. Sensitive data MUST NOT rely on that period for protection, because it is never put in history. | H§6, H§7 | T05, T08 | RUNTIME |
| RET-12 | Erasure and retention MUST address Temporal history and visibility data: the documented procedure states what is deleted when and what remains until namespace retention expires. | H§6, H§13 | T25 | RUNTIME |
| RET-13 | Tenant data export MUST be authenticated, authorized, audited and scheduled as an asynchronous job (`POST /v1/audit/exports` and workspace export). Exports MUST be scoped to the tenant, size-bounded and protected against spreadsheet formula injection. No public raw links. | H§13, H§10, H§8 | T06, T21 | SECENG |
| RET-14 | Tenant data deletion MUST be authenticated, audited and separately scheduled from export. Destructive actions in the UI MUST require confirmation. | H§13, H§11 | T25, T27 | SECENG |
| RET-15 | Artifacts MUST carry sensitivity, checksum, size, content type, storage reference and TTL. Expiry of the TTL MUST trigger deletion through a retention job. | H§7, H§13 | T25 | RUNTIME |
| RET-16 | Log and telemetry retention MUST be configured and documented. Logs MUST contain no raw sensitive data, so telemetry retention is an operational choice, not a privacy control. | H§13 | T22 | QA-SRE |
| RET-17 | Evaluation datasets and feedback MUST be stored only after review and sanitization, with provenance and versions. Deleting a dataset MUST be a recorded operation. | H§12, H§4 RF-08 | T23 | QA-SRE |
| RET-18 | The documentation MUST list data categories that cannot be deleted on request (for example mandatory audit within retention) and the reason. | H§6 | review | SECENG |

## 7. Requirement coverage check

| Handoff area | Rows |
|---|---|
| H§15 targets | NFR-01..08, NFR-14..17 |
| H§7 recovery, concurrency, backpressure | NFR-22..40 |
| H§13 observability | OBS-01..24 |
| H§13, H§6 data lifecycle | RET-01..18 |

This is a text-coverage check, not evidence of implementation.

## 8. Open issues for review

1. H§13 and H§6 set no retention periods, no RTO and no RPO. RET-01 and NFR-16 leave them as configuration and customer decisions. Need an owner decision on demo-profile defaults.
2. H§13 requires backups to be encrypted. H§9 allows the demo to run without at-rest encryption if labelled. The two conflict for demo backups. Proposed reading: backup encryption is required in every profile, at-rest encryption of live volumes may be a labelled limitation in dev and demo. Needs confirmation (ARCH).
3. H§7 and H§13 say audit is immutable to the application role, and H§9 says deletion cannot erase audit without an authorized retention process. No role or procedure for that process is named. RET-07 proposes a separate privileged role. Needs a DATA_MODEL and SECURITY decision.
4. H§13 does not state whether tenant may be a metric label. OBS-12 defers it. Proposed default: no tenant label on OTel metrics.
5. The Temporal namespace retention period for closed workflows is not specified. RET-11 assigns it to SPK-02.
6. H§15 requires "recovery tested for interrupted workflows" but gives no numeric recovery-time target. Only a measurement is required (T05, T25).
7. NFR-03 to NFR-05 depend on a documented browser and throttle profile that no handoff section defines. TEST_STRATEGY should fix it.
8. H§14 lists T04 (actual Pi provider) and T08 as acceptance scenarios, while H§14 also says ordinary CI must not need a paid API. These tests are therefore live release gates that SKIP without a key. No key exists on the planning host, so NFR-13 and the live tests are blocked until one is configured.
9. The measured host has about 1.1 GB free RAM at check time (see [TRD.md](TRD.md) SPK-08). NFR-02 and NFR-46 may not be demonstrable on that host.

## 9. Cross-references

- Source: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md) H§7, H§13, H§15, H§2, H§6, H§9, H§10.
- Invariants INV-03, INV-06, INV-07, INV-12, INV-13, INV-17, INV-18, INV-19: [README.md](README.md).
- Tests T05, T06, T08, T10, T12, T13, T15, T19, T20, T21, T22, T24, T25, T26, T27, T28: H§14, [TEST_STRATEGY.md](TEST_STRATEGY.md).
- Spikes SPK-02 (history retention), SPK-08 (footprint), RAM estimate: [TRD.md](TRD.md).
- Components, failure domains: [HLD.md](HLD.md).
- Profiles, backup and restore runbooks, CI plan: [DEPLOYMENT.md](DEPLOYMENT.md).
- State machines, outbox and reconciler protocol: [LLD.md](LLD.md).
- Tables, roles, RLS: [DATA_MODEL.md](DATA_MODEL.md).
- Privacy and threat model: [SECURITY.md](SECURITY.md).
- Run and event APIs: [API_CONTRACTS.md](API_CONTRACTS.md).
- Context budgets and token metrics: [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md).
- Evaluation reporting: [EVALUATION_SPEC.md](EVALUATION_SPEC.md).
- Menus (Operations, Overview): [UI_UX_SPEC.md](UI_UX_SPEC.md).

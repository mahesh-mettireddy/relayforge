# RelayForge engineering documentation map

Source of truth: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md)
(SHA-256 `785D17F0926BC66D470D9FAE3B4794B3696A919D5CD645C4D98410913E24C7EB`, cited
below as "H§n"). Every document here derives from it. When a document and the handoff
disagree, the handoff wins until an ADR in [ADR.md](ADR.md) records an approved change.

## Document set and ID ownership

Each document owns one or more ID prefixes. Only the owning document may define a new
ID with that prefix. Other documents cite IDs; they do not redefine them.

| Document | Purpose | Owns ID prefixes | Primary handoff sources |
|---|---|---|---|
| [PRD.md](PRD.md) | Product vision, users, scope tiers, success measures | `PRD-G` goals, `PRD-U` user roles, `PRD-NG` non-goals, `REL` release scope items | H§0, H§1, H§18 |
| [FRD.md](FRD.md) | Functional requirements and product workflows | `RF-01`..`RF-09` and sub-IDs `RF-nn.mm` | H§4, H§5, H§10 |
| [SRD.md](SRD.md) | System, non-functional, observability and data-lifecycle requirements | `NFR`, `OBS`, `RET` | H§7, H§13, H§15 |
| [TRD.md](TRD.md) | Technology stack, version pinning, compatibility spikes | `TRD`, `SPK-01`..`SPK-08` | H§2, H§15, H§16 phase 0 |
| [HLD.md](HLD.md) | Components, boundaries, topology, dependency graph | `COMP` | H§2, H§3 |
| [LLD.md](LLD.md) | State machines, dispatch protocol, outbox, recovery flows | `STM`, `DSP`, `OBX`, `REC` | H§5, H§7 |
| [DATA_MODEL.md](DATA_MODEL.md) | Tables, constraints, RLS, roles, ERD | `DATA` | H§7 persistence, H§6 versioned memory |
| [API_CONTRACTS.md](API_CONTRACTS.md) | REST/SSE endpoints, error taxonomy, port signatures | `API`, `ERR`, `PORT` | H§3 ports, H§10 |
| [AGENT_HARNESS.md](AGENT_HARNESS.md) | Governed loop, Pi proposal contract, budgets, steering | `HAR` | H§5, ADR-03, ADR-04 |
| [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md) | Context pipeline, memory, token budgets, invalidation | `CTX` | H§6 |
| [SECURITY.md](SECURITY.md) | Threat model, identity, policy, privacy, isolation | `SEC`, `THR` | H§9, H§8 safety column |
| [UI_UX_SPEC.md](UI_UX_SPEC.md) | Mission Control shell, 13 menus, states, accessibility | `UI` (menus use `UI-M01`..`UI-M13`) | H§11 |
| [EVALUATION_SPEC.md](EVALUATION_SPEC.md) | Evidence, graders, activation manifest | `EVAL` | H§12 |
| [TEST_STRATEGY.md](TEST_STRATEGY.md) | Suites, fixtures isolation, acceptance scenarios T01..T28, CI gates | `T01`..`T28` (defined by H§14), `TS` | H§14 |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Compose profiles, CI/CD, hosting, runbooks | `DEP` | H§15, H§13 backups |
| [ADR.md](ADR.md) | Architecture decisions | `ADR-01`..`ADR-12` (H§2), `ADR-13`+ new | H§2 |
| [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md) | Every requirement ID → design → task → test → status | none (compiled) | H§17 |
| [TASKS.md](TASKS.md) | Dependency-ordered task graph, waves, owners, checkpoints | `TASK` | H§16 |

Forge adapter requirements (H§8) are split: functional behaviour in FRD (`RF-01`), port
signatures in API_CONTRACTS (`PORT`), safety controls in SECURITY (`SEC`).

## Cross-cutting IDs defined here

These IDs are defined in this file because every document cites them.

### Runtime invariants (`INV`)

Each invariant is an executable requirement. Each must map to at least one automated test.

| ID | Invariant | Handoff source |
|---|---|---|
| INV-01 | Pi returns a structured proposal only. It never calls adapters, runs a tool loop, holds connector credentials or controls execution. | H§5, ADR-03 |
| INV-02 | Temporal is the only durable scheduler and control-flow authority. No second orchestration framework. | H§7, ADR-04 |
| INV-03 | PostgreSQL Run Store owns authoritative business state. Browser, process memory and telemetry are never authority. | H§7, ADR-05 |
| INV-04 | Every capability invocation passes deterministic policy evaluation and final authorization immediately before dispatch. Hard deny wins. | H§7 final authorization, H§9 policy |
| INV-05 | Model context is bounded by a token budget, sanitized by the privacy pipeline and carries a dependency version vector. | H§6 |
| INV-06 | A newer verified entity revision supersedes older values in active context, retrieval, caches and summaries. | H§6 versioned memory |
| INV-07 | Superseded revisions and audit evidence remain available as history according to retention policy. | H§6, H§13 |
| INV-08 | Concurrent updates use compare-and-swap or row locks. A stale write is rejected, never silently applied. | H§7 concurrency |
| INV-09 | An approval binds to a canonical action hash, tenant, resource versions and expiry. | H§7, H§9 approval tampering |
| INV-10 | Any change to a bound material field, resource version or dependency invalidates the approval before dispatch. | RF-06, H§7 |
| INV-11 | A capability that is not authorized for the run cannot cause credential resolution. Credentials never reach model context, browser, Temporal history or traces. | H§8, H§9 |
| INV-12 | A dispatch whose outcome is not known enters `OUTCOME_UNKNOWN` / `NEEDS_RECONCILIATION`. It is never reported as success or failure without evidence. | H§7 external effects |
| INV-13 | A retry reuses the logical action ID and idempotency key. A non-idempotent write with an unknown outcome is never retried automatically. | H§7 external effects |
| INV-14 | Shadow and dry-run modes use read-only credentials and expose no write capability. Write count in shadow is zero by construction. | RF-03, T16 |
| INV-15 | A material change to any field in the activation manifest invalidates the activation before the next admission or write. | H§12 activation manifest, T17 |
| INV-16 | Steering commands are authenticated, revision-checked, deduplicated by command ID and committed before acknowledgement. | H§5 steering |
| INV-17 | Per-run budgets for tokens, cost, wall time, steps, model calls, tool calls, retries and output bytes are reserved before use and enforced. Exhaustion stops the run explicitly. | H§5 |
| INV-18 | Tenant isolation holds for database rows (RLS), memory, artifacts, caches, retrieval, SSE streams and connector use. | H§9, T06 |
| INV-19 | Mandatory audit events are persisted before a consequential dispatch and after its result. Audit persistence failure blocks the write. Telemetry failure does not. | H§13, T22 |
| INV-20 | Production modules contain no mock behaviour, sample-data fallback or demo branches. Missing configuration fails explicitly. | H§3, H§14, T02 |

### Mission Control menus (`UI-M`)

| ID | Menu | Route |
|---|---|---|
| UI-M01 | Overview | `/` |
| UI-M02 | Mission Control | `/runs/:id/mission` |
| UI-M03 | Workflow Studio | `/workflows`, `/workflows/:id` |
| UI-M04 | Forge Registry | `/connectors` |
| UI-M05 | Agent Profiles | `/agents` |
| UI-M06 | Governance Center | `/governance` |
| UI-M07 | Approval Inbox | `/approvals` |
| UI-M08 | Run Explorer | `/runs`, `/runs/:id` |
| UI-M09 | Context Inspector | `/runs/:id/context` |
| UI-M10 | Evaluation Lab | `/evaluations` |
| UI-M11 | Operations | `/operations` |
| UI-M12 | Documentation | `/docs` |
| UI-M13 | Settings | `/settings` |

### Compatibility spikes (`SPK`, detailed in TRD.md)

| ID | Spike |
|---|---|
| SPK-01 | Pi (`@earendil-works/pi-ai`) model interface returns a strictly validated structured proposal with token usage |
| SPK-02 | Temporal Python SDK: workflow, activity, approval signal, worker kill and resume, replay test |
| SPK-03 | PostgreSQL + Alembic migrations, RLS with transaction-local tenant setting through the connection pool |
| SPK-04 | Presidio analyzer/anonymizer detects canaries; sanitized payload reaches the model gateway |
| SPK-05 | Real SQL, file, REST (isolated ticket service) and MCP read-only tool integration |
| SPK-06 | Browser SSE reconnection with `Last-Event-ID` replay and gap resnapshot |
| SPK-07 | Model provider availability, rate limits and actual token accounting |
| SPK-08 | Full-stack memory/CPU/disk footprint and hosting feasibility |

## Shared conventions

- Requirement keywords: MUST is a release requirement, SHOULD is a design default, LATER
  is not a release claim (H§0).
- Requirement row format: `ID | Requirement | Source (H§) | Verification (test IDs) | Owner role`.
- Status vocabulary in traceability: `NOT_STARTED`, `IN_PROGRESS`, `VERIFIED`, `FAILED`,
  `BLOCKED`, `DEFERRED`. Only `VERIFIED` with an evidence link counts as done.
- Library versions are candidates until a spike pins them. Documents name no SDK method
  that has not been confirmed against the installed package.
- Diagrams use Mermaid in fenced `mermaid` blocks.
- Plain English. No unmeasured performance claims, no "exactly-once", no HA claim for
  single-host Compose.

## Review records

Elephant-Goldfish review rounds, findings, decisions and verification outcomes live in
[reviews/](reviews/). Upstream EGM reviewer personas are vendored, with licence and
commit, under `.kiro/egm/upstream/`.

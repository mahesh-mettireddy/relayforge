# Round A resolution (Elephant)

Inputs: [A1](A1-design-critic-architecture.md) (1 Blocker, 15 Major, 10 Nit),
[A2](A2-design-critic-contracts.md) (1 Blocker, 20 Major, 16 Nit),
[A3](A3-zoom-out-feasibility.md) (3 Blocker, 9 Major, 5 Nit).

Every finding was read against the handoff (H). Classification rule: a finding is
`PROPOSE FIX` unless listed below as `CONTEST`, `ESCALATE` or `DECLINE`. All Nits are
`PROPOSE FIX` as proposed by the reviewer unless they conflict with a decision below.

## Binding decisions (D-A)

These decisions resolve the Blockers and the Majors that need an architectural choice.
Each one stays inside the handoff's frozen boundaries (no new orchestration framework, no
Kafka/Redis/Kubernetes, no paid service). New ADRs are recorded in ADR.md.

| ID | Decision | Resolves | ADR |
|---|---|---|---|
| D-A01 | The Pi gateway joins only internal networks. A dedicated egress proxy container (Squid, hostname allowlist of the configured model endpoint, CONNECT only to port 443) is the only member of the outbound `model-egress` network. The gateway reaches the provider only through `HTTPS_PROXY`. Gateway, workers and DB never sit on a non-internal network. | A1-01 Blocker, A3-07 | ADR-16 |
| D-A02 | Temporal is the only control-flow owner. The outbox relay is a delivery mechanism only: it reads `outbox`, starts/signals workflows, records delivery. It never calls adapters, never runs timers that change business state. External-effect reconciliation and orphan-run recovery run as Temporal workflows (`ReconciliationWorkflow`, a Temporal Schedule for the periodic sweep) whose activities run on the worker. There is no separate reconciler container. | A1-02, A3-08, A3-13, A3-14 | ADR-17 |
| D-A03 | The public API process never runs adapters, connector validation, Presidio or model calls. Connector validation, shadow and eval runs are Temporal workflows started through the outbox. The API has no connector credentials. The API never calls Temporal; only the relay (client) and worker do. | A1-03, A3-08, A3-14 | ADR-17 |
| D-A04 | Composition: one entry-point package per process (`relayforge.entrypoints.api`, `.worker`, `.relay`, `.migrate`) is the only code allowed to import across layers. import-linter layers: `entrypoints` > (`api`, `worker`) > (`infrastructure`, `forge`) > `application` > `domain`. `api` and `worker` may not import each other. `forge` may not import `infrastructure.db`. | A1-04 | (HLD) |
| D-A05 | Presidio uses an explicitly configured spaCy model installed at image build (`en_core_web_sm` first; `md` only if SPK-04 recall on the canary set needs it and RAM allows). No runtime model download; startup fails closed if the model is absent. SPK-04 records recall per entity type on the canary set. | A1-05 | ADR-18 |
| D-A06 | Constrained topology (resolves ADR-15): one PostgreSQL 16 instance holding three databases (`relayforge`, `temporal`, `temporal_visibility`) with separate roles and credentials; a separate small PostgreSQL container for the example enterprise DB on the demo network; one `temporalio/server` container (not `auto-setup`) with a one-shot `temporal-schema` job using `temporalio/admin-tools`; no Temporal UI by default; one Python worker process hosting separate Temporal workers for task queues `rf-workflow`, `rf-model`, `rf-read`, `rf-write`, `rf-privacy` with separate concurrency limits. Budgets are measured against the Docker VM limit, not host RAM. | A1-06, A1-07, A1-11, A1-14 | ADR-15 (Accepted) |
| D-A07 | SPK-08 runs in phase 0 as a partial measurement (Postgres + Temporal + API + worker + gateway idle) before any other spike's results are trusted for hosting. Each spike has a time box (SPK-01/02/03: 90 min; SPK-04/05/06: 60 min; SPK-07/08: 45 min). Exceeding a box is reported, never silently extended. Full-stack CI uses GitHub-hosted runners (16 GB for public repos) once the owner authorises the repo. | A1-08, A3-05 | (TRD) |
| D-A08 | Identity for dev/demo: Dex OIDC provider (Apache-2.0, small footprint) with static users whose bcrypt hashes come from an env-provided config file created by an admin script; separate operator, reviewer and admin accounts; no default passwords in the repo. Production configures any OIDC IdP. Backend validates ID tokens via JWKS (issuer, audience, exp, alg allowlist) and issues a same-origin HttpOnly session cookie with CSRF token. | A1-09, A3-06 | ADR-19 |
| D-A09 | Service-to-service authentication: worker -> gateway uses a short-lived HS256 token signed with a per-deployment secret (audience `pi-gateway`, 60 s expiry, operation claim). Temporal in dev/demo is reachable only on the internal `control` network by worker and relay; production mTLS is documented, not claimed. Reverse proxy: Caddy (TLS, HSTS, CSP headers, SSE buffering off). | A1-09, A3-07 | ADR-20 |
| D-A10 | Health: liveness checks only the process. API readiness checks only the application DB. Worker readiness checks Temporal and DB. Gateway readiness reports `model_available=false` when no provider key is configured but stays live; the worker does not depend on gateway readiness to start. Absence of a key surfaces as `MODEL_UNAVAILABLE` on model activities, never as fake output. | A1-10, A3-04 | (DEPLOYMENT) |
| D-A11 | Secrets: a `SecretResolver` port. Dev/demo implementation reads files from a mounted secrets directory by reference name (`secretref://<name>`), resolved just-in-time in the worker only. Connector revisions carry separate `read_secret_ref` and `write_secret_ref`; shadow, eval and validation runs resolve only `read_secret_ref` (physically read-only DB role / read-only token). | A1-13, A2-16 | (SECURITY, DATA) |
| D-A12 | MCP: the example MCP server (official MCP Python SDK, one read-only tool, e.g. reference-rate lookup) runs as its own container on the demo network. RelayForge's MCP adapter connects over streamable HTTP. P0 status stays conditional on SPK-05. | A1-12 | (HLD) |
| D-A13 | Deterministic business computation is a built-in, generic Forge capability family `compute.*` (for P0: `compute.match_records` - keyed join, exact decimal comparison with declared tolerance and currency check, unmatched/missing/duplicate counts). It lives in production code, is example-agnostic and is configured by the contract. The "baseline" is the customer's existing process: in the example it is a script under `examples/financial-reconciliation/baseline/` whose output file is read through the file adapter. Expected outcomes are authored independently under `evals/`. The model never does arithmetic. | A3-03 Blocker | ADR-21 |
| D-A14 | Planner: the Planner port is implemented by a `plan_next_step` activity that builds context and calls the ModelGateway. A plan revision is created at run start and on `replan`/`revise_goal`; each loop iteration asks Pi for the next step within the current plan revision. Approvals, summaries and proposals carry `plan_revision`; a new revision invalidates them. | A3-09 | (AGENT_HARNESS) |
| D-A15 | Release ladder inside P0: **L1 Shadow** (read-only path, evaluation, UI read views) -> **L2 Governed write** (approval, dispatch, receipt, reconciliation) -> **L3 Breadth** (remaining menu slices, MCP, ops). The write capability is not registered in any deployment until T09, T12, T13, T14, T16, T17, T22 are VERIFIED. Every FRD/SRD/DATA/API row gets a `Tier` column (`L1`/`L2`/`L3`/`P1`/`P2`). | A3-01 Blocker, A3-11, A2-20 | ADR-22 |
| D-A16 | Missing planning documents TASKS.md and REQUIREMENTS_TRACEABILITY.md are created after Round A corrections, with dated milestones (IST) and decision deadlines. | A3-02 Blocker | - |
| D-A17 | Relay role reads only `outbox` (and `commands` id/status columns via a security-barrier view); it has no SELECT on runs, approvals, proposals, activations or other business tables. | A2-01 Blocker | - |
| D-A18 | Workflow start uses ID reuse policy REJECT_DUPLICATE with conflict policy USE_EXISTING; `WorkflowAlreadyStarted` is treated as delivered. A closed run workflow is never restarted under the same ID; post-close reconciliation uses a distinct workflow ID `recon:<tenant>:<action_id>:<n>`. Exact SDK names are confirmed in SPK-02. | A2-02 | - |
| D-A19 | Commands: the Temporal signal carries only "commands pending" plus a watermark. Authoritative commands live in `commands`. The workflow applies pending commands in `sequence` order only at safe boundaries (never during an in-flight dispatch activity) by an `apply_commands` activity. Outbox rows are independent (no strict per-run ordering), so a failed row cannot block a later cancel. | A2-03, A2-04 | - |
| D-A20 | `runs.control_revision` (changes on status, goal, plan, budget, applied command) is separate from the event `sequence`. Commands check `expected_control_revision`. Cancel intent, pause intent and per-run capability revocations are stored (`runs.cancel_requested_at`, `run_capability_revocations`); a per-run revoke never touches tenant activations. | A2-05, A2-06 | - |
| D-A21 | Independent verification uses a separately approved read capability declared in the write capability's descriptor (`verification_capability_id`), with its own read-only credential; never the write adapter's own response. | A2-15 | - |
| D-A22 | Final authorization re-reads the source revision of every bound resource whose descriptor declares `freshness: source_check` through its read capability before claiming dispatch; a changed value bumps the entity revision and invalidates the approval. | A2-17 | - |
| D-A23 | Manual attestation never yields COMPLETED. It yields `resolution_basis=MANUAL_ATTESTATION` and the run can end at most in FAILED or CANCELLED, or continue planning; a run is COMPLETED only when every required outcome is independently verified. | A2-18 | - |

## CONTEST / DECLINE / ESCALATE

| Finding | Class | Reason |
|---|---|---|
| A3-10 (NFR-02 "MUST sustain 100") | PROPOSE FIX (reworded to target) | H§15 says "proposed targets, not benchmarks". |
| A2-20 N-1 schema / previous-release replay gates | PROPOSE FIX (move to P1) | v1.0 has no previous release; keep replay tests of the current workflow definition (T05). |
| A1-15, A2-21 "Alternatives considered" sections | PROPOSE FIX, limited | Add a short alternatives section to HLD, LLD, DATA_MODEL and API_CONTRACTS that points to ADR.md; do not invent rejected alternatives the handoff never weighed. |
| A3-12 RET-10 erasure-log replay after restore | PROPOSE FIX (move to P1, keep documented limitation) | No ADR needed once it is not a v1.0 claim. |
| A3-04 / A1-10 provider key | ESCALATE to owner | No provider credential exists on the host. Blocks SPK-01, SPK-07, live T04/T08. Not resolvable by the Elephant. |
| A1-06 Docker VM memory (~3.9 GB) | ESCALATE to owner (optional) | Raising the WSL 2 memory limit edits the owner's machine configuration. D-A06 is designed to fit without it; SPK-08 decides. |

## Correction assignment

| Worker | Documents | Findings |
|---|---|---|
| CA-1 | PRD.md, FRD.md, UI_UX_SPEC.md | A3-01, A3-11, A3-15, A3-16, A3-17, tier columns, D-A13, D-A15 |
| CA-2 | SRD.md, TRD.md, HLD.md, DEPLOYMENT.md | all A1 except A1-15 ADR part; A3-04..08, A3-10, A3-12..14; D-A01..12 |
| CA-3 | LLD.md, DATA_MODEL.md, API_CONTRACTS.md | all A2; D-A11, D-A17..D-A23 |
| CA-4 | ADR.md, AGENT_HARNESS.md, EVALUATION_SPEC.md, SECURITY.md | ADR-15..22, A1-09, A1-15, A2-13, A2-15 (EVAL side), D-A08, D-A09, D-A14, D-A21 |

Each worker returns a per-finding table (finding ID, class, edit location) appended to
this file's sibling `CORRECTIONS-<worker>.md`.

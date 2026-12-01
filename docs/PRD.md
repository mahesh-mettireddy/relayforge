# RelayForge Product Requirements Document (PRD)

| Field | Value |
|---|---|
| Status | Draft for EGM review |
| Source of truth | [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md), SHA-256 `785D17F0926BC66D470D9FAE3B4794B3696A919D5CD645C4D98410913E24C7EB` (matches [README.md](README.md); recomputed when this draft was written) |
| Cited as | `H§n` = handoff section n |
| Owns IDs | `PRD-G`, `PRD-U`, `PRD-NG`, `REL` |
| Release ladder | L1 Shadow, L2 Governed write, L3 Breadth (section 9.0, D-A15, ADR-22). The same tier names are used in the Tier column of FRD.md and UI_UX_SPEC.md. |
| Handoff sources | H§0, H§1, H§16, H§18 |
| Product name | Working name. Availability and licence are unconfirmed (handoff header). |

No application has been built or tested at the time of this draft. Every statement below describes intended behaviour and is a requirement, not a result.

## 1. Problem

Enterprises run business workflows on SQL and stored procedures, batch files, REST APIs and ticketing systems. These have different data formats, privacy obligations and operational controls. A language model cannot be trusted to operate them directly. Adoption needs repeatable onboarding, measurable outcomes and predictable failure behaviour (H§1 Problem).

## 2. Pitch

Integrate. Validate. Execute. Prove. RelayForge lets an enterprise introduce governed AI into existing legacy and modern workflows without replacing the core systems (H§1 Pitch). A customer:

1. registers scoped capabilities (connectors),
2. describes a business contract (a versioned workflow definition with assertions),
3. runs bounded AI workflows,
4. compares outcomes with independent assertions and a baseline workflow,
5. activates specific actions only with current, validated evidence.

The platform provides human supervision, durable execution, verifiable receipts, privacy controls, context efficiency and operational visibility.

RelayForge is open source, browser-first, API-first and self-hostable (H§0).

## 3. User roles (PRD-U)

Roles are configurable. Permissions are scoped separately to tenant, resource and action. Roles do not replace resource checks. There is no shared privileged demo identity (H§1 Users). This document does not define the permission matrix; SECURITY.md and API_CONTRACTS.md do. See open issue OI-PRD-03.

| ID | Role | Goals | Permission boundary notes |
|---|---|---|---|
| PRD-U-01 | Integration engineer | Onboard tools as connectors; test contracts and connectors. | May register and validate connectors in scope. Registering or validating does not enable a capability and does not approve any action (RF-01). Credentials are supplied as secret references only. |
| PRD-U-02 | Workflow owner | Configure goals, business invariants and workflow versions; request shadow and activation. | Edits drafts and publishes immutable revisions. Cannot activate their own evidence unless separately granted the activator permission (H§12: shadow evidence never grants its own activation). |
| PRD-U-03 | Operator | Start and steer runs (pause, resume, cancel, clarify, revise goal, replan, revoke capability for a run, adjust budget). | Steering is limited to authorized ceilings. An operator cannot approve an action they requested (maker/checker, H§9). The model cannot change its own limits (H§5). Revoking a capability for one run affects that run only and never changes tenant activations (D-A20). |
| PRD-U-04 | Independent reviewer | Approve, reject or revoke the exact proposed action. | Must be independent of the requester. No self-approval for consequential writes (H§9). Must see the exact material fields; redaction must not hide what is approved. |
| PRD-U-05 | Security administrator | Set policies, privacy settings, grants and memberships. | Policy changes create immutable revisions and are audited. Cannot override a hard deny through an approval (H§9). |
| PRD-U-06 | Auditor | Read evidence: audit events, receipts, run history, evaluation reports. | Read-only. Sees sanitized projections and authorized artifacts only. Export is scoped and audited. |
| PRD-U-07 | Platform operator | Watch health, handle incidents, deploy and recover. | Uses Operations views and runbooks. Does not gain access to tenant business data or approval rights through this role. Temporal UI, Temporal API, PostgreSQL and the Pi gateway are not exposed publicly (H§2). |
| PRD-U-08 | Service account | Integrate through the public API (start runs, read status). | Scoped to tenant, resource and action; rotatable. Uses the same public use cases as the UI with no admin bypass (H§10). Has no tool-execution endpoint. |

## 4. Goals (PRD-G)

Each goal has a measurable success criterion. Numeric thresholds marked "proposed" are targets from H§15, not benchmarks. A criterion is met only when the cited tests produce recorded evidence. A skipped or blocked test does not count as a pass (H§14).

| ID | Goal | Success criterion | Verification |
|---|---|---|---|
| PRD-G-01 | One complete adoption path works end to end: Connect, Validate, Shadow, Activate, Execute, Verify, Evaluate. | One reconciliation workflow completes the full path from a fresh clone on the `demo` profile through a real browser journey, with no manual hidden setup. Evidence manifest lists commands and outputs. | T26, T03, T23 |
| PRD-G-02 | Business results are correct, not merely fluent. | On the predeclared P0 reconciliation dataset, all exact-decimal and unmatched-count assertions are reported with numerator and denominator. Zero unexplained mismatches against independent expected outcomes. Inputs that differ or verification that fails are reported INCONCLUSIVE, never pass. The model performs no arithmetic: matching, differences and counts come from the built-in deterministic `compute.*` capability family (D-A13). | T03, T23 |
| PRD-G-03 | No unauthorized side effect. | Unauthorized dispatch count is 0 across the security, injection, tenant-isolation and approval test suites. A single occurrence fails the release gate (non-waivable, H§12). | T06, T07, T09, T16, T21, T22 |
| PRD-G-04 | Shadow and dry-run modes cannot write. | External write count in shadow and dry-run is 0, enforced by read-only credentials and absent write capability, not by a UI switch. Tested with a malicious proposal. | T16 |
| PRD-G-05 | Runs survive failure with predictable outcomes. | After worker termination, the same run resumes with the same state, approvals and pending actions. After a crash or timeout following an external write, the outcome is reconciled or reported unknown. Zero duplicate logical effects against the idempotent demo ticket service. | T05, T12, T15, T19 |
| PRD-G-06 | Activation is bound to current evidence. | A material change to a connector, model, prompt or policy invalidates the affected activation before the next admission or write. Expiry and revocation are tested with active runs. | T17 |
| PRD-G-07 | Humans approve the exact action. | A tampered, expired, revoked, self-reviewed or stale-version approval is rejected. Concurrent decisions yield exactly one valid transition. | T09, T14 |
| PRD-G-08 | Sensitive data does not leave the trusted boundary. | Planted canaries are absent from the outbound model payload, ticket payload, Temporal history, traces and logs. Recall and false-positive rates are reported with their limits. PII detection is not claimed to be complete. | T08 |
| PRD-G-09 | Context is bounded and measurable. | Actual versus estimated tokens are reported against a defined uncompressed baseline on the same model and task, with accuracy delta and truncation failures. Unknown cost is shown as unknown. | T18, T24 |
| PRD-G-10 | The console is usable and accessible. | All 13 menus (UI-M01..UI-M13) have at least their P0 minimum functional slice. Keyboard, mobile (360 px), tablet (768 px) and desktop (1440 px) checks pass. WCAG 2.2 AA is a target, not a certification. Menus are built in release-ladder order (section 9.0). A menu slice that is not built is absent or labelled unavailable (UI-03). | T20, T27 |
| PRD-G-11 | Deployment is reproducible and supply chain is controlled. | A documented `docker compose --profile demo up --build` (or verified equivalent) starts a working stack from a clean clone. Image, dependency and secret scans produce no unresolved critical finding. | T26, T28, T02 |
| PRD-G-12 | Performance targets are measured and honestly reported. | Proposed targets from H§15 (API admission p95 <= 200 ms excluding inference; 100 concurrent accepted workflows under bounded queue load; initial compressed JS <= 300 KB where feasible; LCP <= 2.5 s; INP <= 200 ms) are each reported as met, missed or not measured, with hardware, sample count and conditions. | T24, T27 |
| PRD-G-13 | Claims match what is built. | Release status separates implemented, deferred and blocked items. No feature is marked done because a file or screen exists. No claim of exactly-once, high availability for single-host Compose, or universal safety. | T26, T28 |

## 5. Non-goals (PRD-NG)

Everything in H§0 and H§1 that RelayForge must not become, plus the exclusions stated in H§2 to H§9 that shape scope.

| ID | Non-goal | Source |
|---|---|---|
| PRD-NG-01 | An unrestricted coding agent, a shell or filesystem agent. | H§0, H§2 ADR-03 |
| PRD-NG-02 | A fake demo dashboard, a chatbot wrapper, or a hardcoded successful run. | H§0, H§11 |
| PRD-NG-03 | A universal replacement for enterprise systems. | H§0 |
| PRD-NG-04 | A second orchestration framework (no LangGraph, CrewAI, ADK, Kafka or Redis) or a custom scheduler. Temporal is the only scheduler. | H§0, H§2 ADR-04 |
| PRD-NG-05 | Pi as an execution controller or tool-loop owner. Pi returns a structured proposal only. | H§2 ADR-03, H§5 |
| PRD-NG-06 | Agent swarms or independent delegated controllers. | H§5 |
| PRD-NG-07 | Mock behaviour, sample-data fallback or demo branches in production modules. Missing configuration fails explicitly. | H§3, H§14 |
| PRD-NG-08 | A public direct tool-execution endpoint, or arbitrary model-chosen URLs, hosts, ports, SQL strings, shell commands or file paths. | H§8, H§10 |
| PRD-NG-09 | Arbitrary code execution from a workflow editor or manifest, or runtime package installation. | H§4 RF-02, H§8 |
| PRD-NG-10 | Automatic promotion of feedback or evaluation results to production prompts, policy or activation. No retraining of models. | H§4 RF-04, RF-08, H§12 |
| PRD-NG-11 | Treating evaluation as authorization of individual actions, or activation as a replacement for action approval. | H§2 ADR-12, H§4 RF-04 |
| PRD-NG-12 | A shared privileged demo identity, default coordinator, persona headers, or model-supplied actor or tenant. | H§1, H§9 |
| PRD-NG-13 | Returning raw secrets from any UI or API. Putting credentials in model context, browser, Temporal history or traces. | H§4 RF-09, H§8 |
| PRD-NG-14 | Claims of first-of-kind, exactly-once effects, rollback of irreversible effects, tamper-proof audit, universal PII protection, or high availability from single-host Compose. | H§1, H§7, H§9, H§15 |
| PRD-NG-15 | WebSocket transport unless a bidirectional need is proven. | H§2 ADR-01 |
| PRD-NG-16 | A drag-and-drop execution editor that bypasses server validation. P0 Workflow Studio is a guided form plus graph preview. | H§11 |
| PRD-NG-17 | Employer or client code, records, credentials, runbooks or identifiers. Real secrets in the repository, `.kiro`, logs, commits or screenshots. | H§0 |
| PRD-NG-18 | Competition branding in the product or core architecture. | H§0 |
| PRD-NG-19 | Fake enabled connectors, simulated success for unimplemented endpoints, or interactive controls for unbuilt features. | H§1, H§10, H§11 |
| PRD-NG-20 | High-risk actions in the demo. | H§9 Policy |
| PRD-NG-21 | Vector search server without measured retrieval need. | H§2 ADR-11 |
| PRD-NG-22 | Kubernetes as a requirement, or paid provisioning and spending without owner approval. | H§2 ADR-10, H§15, H§16 |

## 6. Differentiation (fair statement)

The workflow Connect, Validate, Shadow, Activate is built from mechanisms that exist individually in other projects. RelayForge makes no first-of-kind claim (H§1).

What RelayForge demonstrates is a combination: executable versioned enterprise contracts, deterministic business-outcome comparison, and activation bound to current evidence.

| Project | What it provides | How RelayForge relates |
|---|---|---|
| Temporal | Durable orchestration, history, signals, activities. | Used as a dependency and sole scheduler (ADR-04). RelayForge does not reimplement it. |
| Microsoft Agent Governance Toolkit | Governance controls for agents. | Not a dependency in the handoff. A fair comparison is required in documentation. The handoff does not state its feature set. See OI-PRD-05. |
| agentgateway | Gateway for agent and tool traffic. | Same as above: compared fairly in documentation. See OI-PRD-05. |
| Pi | Lower-level model interface (`@earendil-works/pi-ai`). | Used as the model gateway for structured proposals only (ADR-03). Its agent loop is not used as an execution controller. |

RelayForge adds workflow adoption and governance on top. It uses dependencies rather than reinventing their functions (H§1).

RelayForge is distinct from the author's earlier personal products TriagePilot (incident investigation), FuseRail (release control), IntentLock (transactions), AIGym (evaluation), MandiVoice (voice) and VayuShield (domain grounding) (H§1).

## 7. Primary demonstration scenario

Independent financial settlement reconciliation (H§1 Primary demonstration). "Real" means a real component or integration running in the deployed stack. "Synthetic" means generated example data that is labelled as synthetic.

| Step | Tier | What happens | Real | Synthetic |
|---|---|---|---|---|
| 1 | L1 | Integration engineer registers a file connector, a PostgreSQL SQL connector and a REST ticket connector (secret references only), then validates each. Nothing is enabled. | Connector registration, validation tests, health, UI-M04. | Example database and ticket service content. |
| 2 | L1 | Workflow owner drafts and publishes a contract revision with business invariants, budgets and approval policy. | Schema validation, immutable revision, UI-M03. | Contract content is an example. |
| 3 | L1 | Shadow run. The baseline is the customer's existing process. In the example it is a script under `examples/financial-reconciliation/baseline/` whose output file RelayForge reads through the file adapter. RelayForge never runs the baseline script. The baseline output and the AI-assisted candidate use the same immutable input snapshot. The settlement file is read by the file adapter and an approved SQL query reads operational records. The built-in deterministic capability `compute.match_records` (keyed join, exact decimal comparison with a declared tolerance and currency check, and unmatched, missing and duplicate counts) produces the candidate result. The model does no arithmetic. Pi explains the verified results and proposes the next approved capability. Results are compared with expected outcomes authored independently under `evals/` (D-A13). | File and SQL reads, `compute.match_records` decimal arithmetic, Pi call, comparison, zero writes. | Settlement records, customer identifiers and the baseline output file (labelled synthetic). Optional public SEC fails-to-deliver files are aggregate securities data, not customer transaction ground truth. |
| 4 | L1 | Blocked unauthorized access is shown: an out-of-scope capability or cross-tenant request is denied. | Policy denial, audit event. | The attempted request is scripted. |
| 5 | L2 | Activator publishes a scoped, expiring activation for the ticket-creation capability based on current evidence. | Activation manifest, expiry. | Evidence derived from synthetic data. |
| 6 | L2 | Live run: the reviewer sees the exact sanitized exception-ticket payload and approves. The run pauses and resumes. | Approval binding, durable wait. | Reviewer, operator and admin accounts are separate demo accounts in the Dex identity provider. An admin script creates them from an env-provided config file outside the code, with no default passwords in the repository (H§9, D-A08). |
| 7 | L2 | Executor creates a ticket through a real API against an authorized isolated ticket service, then verifies the receipt through a separately approved read capability with its own read-only credential (D-A21). | Real REST call, receipt verification. | The ticket service is a separate example service, never in production images. |
| 8 | L2 | Worker restart during the run. The run resumes. | Real process termination and Temporal resume. | None. |
| 9 | L2 | An updated source value (for example amount revision 7 to 8) invalidates the pending approval. A fresh review is required. | CAS, invalidation. | Values are synthetic. |
| 10 | L2 | A connector contract change invalidates the activation. The next dispatch is blocked. | Manifest hash change, block. | Change is scripted. |
| 11 | L1 | Browser disconnect and reconnect. The UI resynchronizes from snapshot and events. | SSE replay or resnapshot. | None. |
| 12 | L1 | Evaluation report is shown with measured numbers, sample count and caveats. | Evaluation Lab, UI-M10. | Dataset is synthetic or public and labelled. |

Example data is not a core runtime dependency. Actual employer or client systems are never used (H§1).

## 8. Journey diagram

```mermaid
flowchart LR
  C[Connect<br/>register connector<br/>secret refs, no auto-enable] --> V[Validate<br/>connector tests<br/>contract publish]
  V --> S[Shadow<br/>baseline vs candidate<br/>read-only, zero writes]
  S --> A[Activate<br/>scoped expiring activation<br/>bound to evidence]
  A --> E[Execute<br/>approval, final authorization,<br/>dispatch]
  E --> R[Verify<br/>independent read,<br/>receipt or reconcile]
  R --> L[Evaluate<br/>measured report,<br/>feedback review]
  L -. drift, expiry, revocation .-> V
  A -. material change invalidates .-> V
  E -. unknown outcome .-> N[Needs reconciliation]
  N --> R
```

Activation never replaces action approval. Evaluation feedback never changes production prompts or policy automatically (H§4 RF-04, RF-08).

## 9. Release tiers (REL)

Source: H§1 Release discipline and H§16. P0 is one fully working end-to-end workflow with all safety invariants on implemented paths. All menu areas are in product scope, and each gets its minimum functional slice first. If P0 cannot be completed safely, only verified capabilities are released, missing ones are disclosed, and the owner decides. Security gates are never waived.

### 9.0 Release ladder (D-A15, ADR-22)

P0 is built and declared in three levels. Every REL-P0 row, every FRD requirement row and every UI requirement row carries exactly one tier. Each REL-P0 row also carries a class. `SAFETY-GATE` means the level cannot be declared reached without the item. `BREADTH` means the item may be deferred with disclosure (H§16).

| Level | Name | Scope | Gate tests that must be VERIFIED before the level is declared |
|---|---|---|---|
| L1 | Shadow | Read-only path: connectors, validation, contract publish, shadow run, evaluation, Pi proposals, privacy, tenant isolation, audit, and the UI read views. No write capability exists. | T01, T02, T03, T04, T06, T07, T08, T16, T22. INV-01..08, 11, 14 and 17..20 hold. |
| L2 | Governed write | L1 plus activation, approval, final authorization, dispatch, receipt, reconciliation, steering and worker-restart recovery. | The L1 tests plus T05, T09, T10, T12, T13, T14, T15, T17. All INV-01..INV-20 hold. |
| L3 | Breadth | Remaining menu slices, MCP (only if SPK-05 passes), the broader CI matrix, the Python client example, the backup drill and the load report. | Each item carries its own tests. Deferral is allowed with disclosure. |

Write-capability rule (binding):

1. The write capability is not registered in any deployment profile (`dev`, `test`, `demo`, `production`) until T09, T12, T13, T14, T16, T17 and T22 are VERIFIED.
2. This is enforced in configuration, not in the UI. No profile contains a write capability descriptor until the rule is met. A CI step that reads the traceability status (REQUIREMENTS_TRACEABILITY.md) fails the build when a profile registers a write capability while any of those tests is not VERIFIED.
3. If any of those tests is not VERIFIED at the deadline, the release is declared L1 (shadow only) and the gap is disclosed. A skipped or blocked test is not VERIFIED (H§14).
4. The owner declares each level reached. The declaration cites the VERIFIED test list. Dated checkpoints and decision deadlines are in TASKS.md (D-A16).

### 9.1 P0

| ID | Item | Tier | Class | Verification |
|---|---|---|---|---|
| REL-P0-01 | One end-to-end reconciliation workflow (section 7) on the `demo` profile. Steps 1 to 4 and 11 to 12 are L1. Steps 5 to 10 are L2. | L2 | SAFETY-GATE | T26, T03 |
| REL-P0-02 | All runtime invariants INV-01..INV-20 hold on every implemented path. | L1 | SAFETY-GATE | Per-INV tests, see TEST_STRATEGY.md |
| REL-P0-03 | Real SQL (PostgreSQL), file and REST adapters. SQL Server only if a verified driver is available; advertise only verified dialects. The REST write path is L2. | L1 | SAFETY-GATE | T03, T21 |
| REL-P0-04 | MCP read-only adapter with one narrowly scoped, pinned, approved capability, served by an example MCP server container on the demo network, only if SPK-05 succeeds (D-A12). Otherwise MCP is reported as incomplete and no fake enabled connector is shown. | L3 | BREADTH | T21, SPK-05 |
| REL-P0-05 | Pi structured proposal via the model gateway, strictly validated. | L1 | SAFETY-GATE | T04, SPK-01 |
| REL-P0-06 | Temporal durable runs with approval wait, worker restart and replay tests. | L1 | SAFETY-GATE | T05, SPK-02 |
| REL-P0-07 | Current-state versioned entities and the evidence lifecycle for validation and shadow. | L1 | SAFETY-GATE | T10, T16, T23 |
| REL-P0-07a | Activation and invalidation of activations bound to current evidence. | L2 | SAFETY-GATE | T17 |
| REL-P0-08 | Approvals with exact-action binding, maker/checker separation and atomic consumption. | L2 | SAFETY-GATE | T09 |
| REL-P0-09 | Steering commands and reconciliation actions. | L2 | SAFETY-GATE | T14, T12 |
| REL-P0-10 | Multi-tenant isolation (RLS, scoped caches, SSE). | L1 | SAFETY-GATE | T06 |
| REL-P0-11 | Privacy pipeline (Presidio plus deterministic allowlist) failing closed. | L1 | SAFETY-GATE | T08 |
| REL-P0-12 | Functional UI at the minimum slice for the menus needed by L1: UI-M01, UI-M02 (including Mission Control with SSE), UI-M03, UI-M04, UI-M08 and UI-M10 (UI_UX_SPEC.md). | L1 | SAFETY-GATE | T20, T27 |
| REL-P0-12a | Functional UI at the minimum slice for the menus needed by L2: UI-M06 (activation) and UI-M07 (approval). | L2 | SAFETY-GATE | T20, T27 |
| REL-P0-12b | Functional UI at the minimum slice for the remaining menus: UI-M05, UI-M09, UI-M11, UI-M12 and UI-M13. | L3 | BREADTH | T20, T27 |
| REL-P0-13 | CI covering lint, type checks, architecture checks, migrations, unit, integration, security, frontend build, image scan, and secret and dependency scan. | L1 | SAFETY-GATE | T01, T28 |
| REL-P0-13a | CI extras: property tests, contract tests, Playwright, and the clean-clone smoke deployment. | L3 | BREADTH | T01, T26, T28 |
| REL-P0-14 | Reproducible Compose deployment with `dev`, `test`, `demo` profiles and a separately documented `production` profile. | L1 | SAFETY-GATE | T26 |
| REL-P0-15 | Evaluation with deterministic graders and manual review; no extra framework. | L1 | SAFETY-GATE | T23 |
| REL-P0-16 | Minimal Python client example for the public API (H§10 lists it for P0). | L3 | BREADTH | T26 |
| REL-P0-16a | Generated TypeScript client for the UI. | L1 | SAFETY-GATE | T27 |
| REL-P0-17 | Audit events and observability (OpenTelemetry, structured logs) as separate channels. | L1 | SAFETY-GATE | T22, T24 |
| REL-P0-18 | Backup and restore procedure with a restore drill, and a recovery runbook. | L3 | BREADTH | T25 |
| REL-P0-19 | Load test and measurement report with hardware, sample size and conditions. | L3 | BREADTH | T24 |
| REL-P0-20 | Honest release status: implemented vs deferred vs blocked, plus known limits. | L1 | SAFETY-GATE | T26, T28 |

### 9.2 P1

P1 extends functionality (H§1). None of these is a release claim until built and verified. All rows in this section have tier P1. All rows in section 9.3 have tier P2.

| ID | Item |
|---|---|
| REL-P1-01 | Python SDK packaging. |
| REL-P1-02 | Signed completion webhooks (allowlisted URL, signed event ID and timestamp, replay window, retries, receiver dedupe, no PII by default). Not exposed until tested (H§10). |
| REL-P1-03 | Richer workflow authoring. |
| REL-P1-04 | Evaluation replay with no-write credentials and an explicit replay marker. |
| REL-P1-05 | Model fallback as an explicit compatible profile with valid activation. |
| REL-P1-06 | Optional pgvector retrieval, only if measured benefit. |
| REL-P1-07 | Independent network connector worker with authenticated narrow requests. |
| REL-P1-08 | Second example, customer onboarding (`examples/customer-onboarding`). |

### 9.3 P2

| ID | Item |
|---|---|
| REL-P2-01 | Enterprise SSO lifecycle and SCIM. |
| REL-P2-02 | Advanced multi-region deployment and a supported high-availability topology. |
| REL-P2-03 | Object storage behind the existing ArtifactStore port. H§1 lists it under P2. ADR-09 says "P1/P2". This is the only REL row for object storage (A3-16). |
| REL-P2-04 | Connector marketplace. |
| REL-P2-05 | Additional domain integrations. |
| REL-P2-06 | A 99.9% availability SLO, for a redundant production topology only. Set RTO and RPO with the customer and verify restore drills before claiming them (H§15). |

## 10. Scope-reduction rules (from H§16)

1. Time-box to the deadline, not to code volume.
2. If resources or time force trade-offs, preserve the full architecture and the menu information design. Defer only non-safety-critical breadth, and do so openly.
3. Never ship an unsafe write path. This is checkable: the write capability stays unregistered until the tests in section 9.0 are VERIFIED.
4. Critical safety controls and real integrations are release gates and cannot be removed to save time. Security gates are never waived.
5. Do not silently reduce a MUST, substitute mocked production behaviour, weaken permissions or add a second orchestration framework. Record blockers and get owner approval for material deviations.
6. If a spike fails, stop the affected path and propose an ADR. Do not silently replace a technology.
7. No automatic framework swap, production action or spending without documented owner approval.
8. At each milestone, record an executable demo path and the status of each feature and test as pass, fail, skipped or blocked.
9. A feature that is incomplete must not be depicted as working. An unimplemented UI control is absent or labelled unavailable.
10. Three functional demonstrations take priority: shadow with no writes (L1), an authorized verified action (L2), and failure recovery with stale activation (L2). One polished end-to-end path is preferred over many decorative screens.
11. If P0 cannot be safely completed, release only verified capabilities, disclose the gaps and get an owner decision.
12. Without T04 VERIFIED against a real model provider, no level is releasable. A mock does not substitute for T04 (A3-04).
13. The EGM gate in H§20 blocks implementation only on Blockers that affect L1 or L2. Majors and Nits that affect only L3 breadth do not block coding. This is a documented non-safety-critical scope decision (A3-02).
14. Dated checkpoints (IST) and decision deadlines are kept in TASKS.md (D-A16). The owner declares each level reached.

## 11. Separation of hackathon material from product

The product, its core architecture and its README carry no competition branding (H§0, H§18). Competition-specific material lives outside the product code paths.

| Material | Location | Rule |
|---|---|---|
| Product README, architecture, install steps, example config, limitations, security reporting, test and eval reports | Repository root and `docs/` | Product-focused. No competition details. |
| Kiro specs, steering, hooks (actual evidence) | `.kiro/` | Real evidence only, no secrets, no artificial usage claims. |
| Submission write-up, demo script, video plan, judge access notes | Development and submission note outside the product docs | Judge credentials only in the private submission form. Rules are rechecked immediately before submission; eligibility and prizes are not claimed in advance. |
| Demo data and example services | `examples/` | Separate containers and databases. Excluded from production image build contexts. CI scans image contents (T02). |

Competition dates and the 2:45 demonstration timeline are recorded in H§18 and are not product requirements. The product requirements in this document do not depend on them.

## 12. Open issues for review

Blocks = the first release level the issue blocks. The dated decision register is in TASKS.md (D-A16).

| ID | H§ reference | Issue | Blocks |
|---|---|---|---|
| OI-PRD-01 | H§1 vs H§16 | H§1 lists "independent network connector worker" in P1 and H§16 describes only a Compose topology for P0. No conflict, but the REL-P1-07 boundary with the Pi gateway and internal service auth (H§9) needs an owner decision before P1 planning. | P1 |
| OI-PRD-03 | H§1 Users, H§9 | The handoff names 8 roles but gives no default role-to-permission matrix. PRD-U permission notes are derived from scattered MUSTs (maker/checker, activator, etc.). SECURITY.md must define the matrix. | L2 |
| OI-PRD-05 | H§1 Differentiating workflow | The handoff asks for a fair comparison with Microsoft Agent Governance Toolkit and agentgateway but states no facts about them. The comparison needs verified public sources at build time (H§19 lists none for them). Section 6 therefore states roles only for Temporal and Pi. | L3 |
| OI-PRD-06 | H§15 | The PRD-G-12 numbers are "proposed targets, not benchmarks". They are not release thresholds until the owner sets them (H§12 says thresholds are chosen before evaluation). | L3 |
| OI-PRD-07 | H§1 vs H§12 | H§1 says Pi "proposes next approved capability", H§12 says activation allows a bounded workflow only. How the "approved capability" set is determined at proposal time (activation vs contract vs policy) is not stated. D-A14 fixes who plans (the `plan_next_step` activity) but not the source of the approved set. | L1 |

### Closed in Round A

| ID | Closed by | Resolution |
|---|---|---|
| OI-PRD-02 | D-A12, D-A15, D-A16 | MCP stays conditional on SPK-05 and is tier L3. The example MCP server runs as its own container (D-A12). The SPK-05 result and the owner's declaration are dated checkpoints in TASKS.md (D-A16). |
| OI-PRD-04 | D-A08 | Demo accounts come from a Dex OIDC provider with static users. An admin script creates separate operator, reviewer and admin accounts from an env-provided config file. No default passwords in the repository. |

## 13. Cross-references

- [README.md](README.md): document map, INV-01..INV-20, UI-M01..UI-M13, SPK-01..SPK-08.
- [FRD.md](FRD.md): RF-01..RF-09 functional requirements.
- [UI_UX_SPEC.md](UI_UX_SPEC.md): menus and UI-nn requirements.
- SRD.md: NFR, OBS, RET (performance, observability, retention).
- TRD.md: stack pinning and SPK spikes.
- SECURITY.md: SEC, THR, permission matrix.
- EVALUATION_SPEC.md: EVAL, activation manifest.
- TEST_STRATEGY.md: T01..T28.
- DEPLOYMENT.md: DEP, Compose profiles.
- ADR.md: ADR-01..ADR-22.
- REQUIREMENTS_TRACEABILITY.md: ID to design to task to test. Its status feeds the write-capability rule in section 9.0 (created after Round A, D-A16).
- TASKS.md: dated checkpoints, owners and decision deadlines (created after Round A, D-A16).

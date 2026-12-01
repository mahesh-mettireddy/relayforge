# Round A, reviewer A3: zoom-out and feasibility review

| Field | Value |
|---|---|
| Reviewer | A3, Zoom Out Goldfish (Skeptical Architect persona, `.kiro/egm/upstream/agents/zoom_out.md`), fresh context |
| Mode | REVIEW |
| Standard | `.kiro/egm/upstream/resources/document_standards/zoom-out-standard.md` |
| Baseline | `docs/handoff/RelayForge_Kiro_Handoff.md` (cited H§n, with line numbers as `H:Lnn`), `docs/README.md` ID map |
| Targets | `docs/PRD.md` (259 lines), `docs/FRD.md` (790 lines), `docs/SRD.md` (252 lines), `docs/HLD.md` (454 lines) |
| Cross-checked only | `docs/TRD.md` sections 3, 7.9, 8, 9, 10; `docs/DEPLOYMENT.md` lines 21, 51, 355-356, 518, 524; `docs/SECURITY.md` line 446; `docs/EVALUATION_SPEC.md` lines 149-171; existence of `docs/TASKS.md` and `docs/REQUIREMENTS_TRACEABILITY.md` |

## Scope statement

This review asks whether PRD, FRD, SRD and HLD, read together, describe a system that solves the stated problem (governed AI adoption over legacy SQL, file, REST and ticketing workflows) with the frozen architecture of H§2, and whether the stated P0 can be delivered safely by the internal target of 4 Dec 2026 22:00 IST (H:L451) on one Windows host with 8 logical CPUs and 7.9 GB RAM (about 1.1 GB free at check time, Docker daemon stopped, no model provider key, per SRD:L23, SRD:L235, TRD:L399). The documents were written on 2 Dec 2026, so roughly 2.5 working days remain. The architecture, as a set of boundaries, follows the baseline closely, and the documents are honest about what is unmeasured. The set fails on three points. It has no delivery plan. It has no safety-gated cut line inside P0. It gives no component a home for the deterministic reconciliation computation and the shadow baseline at the centre of the primary demonstration. I checked reuse by code search: the workspace has no source tree (only `.git`, `.kiro` and `docs/`), so reuse was judged against the dependencies the baseline names, not against existing code. Line numbers refer to the files as read on this review.

## Severity counts

| Severity | Count | IDs |
|---|---|---|
| Blocker | 3 | A3-01, A3-02, A3-03 |
| Major | 9 | A3-04 .. A3-12 |
| Nit | 5 | A3-13 .. A3-17 |
| Total | 17 | |

## Overall assessment

- **Problem and architecture fit.** The documents solve the root problem as stated. The Connect, Validate, Shadow, Activate path is traceable from PRD section 7 through FRD RF-01..RF-07 to HLD COMP-01..COMP-27. The documents reuse Temporal, PostgreSQL RLS, Presidio, OpenTelemetry and the Pi model API rather than reinventing them. No second orchestrator, queue or vector store is introduced.
- **Feasibility.** The full P0 as written (PRD REL-P0-01..20, about 190 FRD sub-requirements, NFR/OBS/RET rows in SRD, 27 components, 8 spikes, 28 acceptance tests, 13 menus) cannot be built and verified in about 2.5 days on the stated host. That alone is acceptable, because the baseline expects trade-offs (H§16, H:L413). It becomes a defect because the documents give no ordered plan, no decision deadlines and no rule for which P0 items may be dropped while still keeping the write path safe.
- **Honesty.** Claims are mostly measurable and labelled as targets. The exception is SRD NFR-02, which turns a target into a MUST that the SRD itself says may be undemonstrable.

## Findings

### A3-01 Blocker: P0 has no safety-gated cut line, so a time-pressed release can ship the write path without its safety tests

- **Location:** PRD section 9.1 "P0", lines 154-179; PRD section 10 "Scope-reduction rules", lines 208-220; PRD OI-PRD-02, line 240.
- **Failure scenario:** At 18:00 IST on 4 Dec the ticket-creation write path works in a happy-path demo. T12 (unknown outcome after crash), T13 (resource conflict) and T17 (activation invalidation) are not yet passing. REL-P0-01 (line 160) requires the end-to-end workflow, which includes the write, and PRD rule 10 (line 219) names "an authorized verified action" as a priority demonstration. No document says that the write capability must stay unregistered or unactivatable when those tests have not passed. The team ships the write path to the public demo URL, which rule 3 (line 212, "Never ship an unsafe write path") forbids. Nothing in the documents makes "unsafe" checkable. The opposite failure is also possible. The team spends Dec 3 on the 13 menus (REL-P0-12) and the full CI matrix (REL-P0-13), because the P0 table lists these items with the same weight as approvals and reconciliation.
- **Evidence:**
  - PRD:L154: "P0 is one fully working end-to-end workflow with all safety invariants on implemented paths." The table that follows (L158-179) lists 20 items with no order or safety classification.
  - PRD:L211: "Defer only non-safety-critical breadth". No REL item is labelled safety-critical or breadth.
  - PRD:L163 makes MCP conditional, but OI-PRD-02 (L240) says "The decision point and the owner who declares it incomplete are not named." The same gap applies to every other P0 item.
  - H:L429 prioritizes "three functional demonstrations: shadow no-write, authorized verified action, and failure recovery/stale activation". The PRD repeats this as prose (L219) but does not map REL items or T-ids to these demonstrations.
- **Proposed correction:** Add PRD section 9.0 "Release ladder", owned by the PRD with REL IDs:
  - **L0, shadow-only release:** REL-P0-03, -05, -06, -07 (validation and shadow only), -10, -11, -14, -20. Gate tests: T01, T02, T03, T04, T06, T07, T08, T16, T22. INV-01..08, 11, 14, 17..20 must hold.
  - **L1, governed write:** L0 plus REL-P0-08 and -09 and the write half of -07. Gate tests: T05, T09, T10, T12, T13, T14, T15, T17. Add the rule: "If any L1 gate test is not VERIFIED, the demo and production profiles MUST NOT register a write capability descriptor, and the release is declared L0." Enforce this in configuration, not in UI.
  - **L2, breadth:** REL-P0-04 (MCP), -12 beyond the menus needed by L0/L1, -13 extras, -15, -16, -18, -19. These are deferrable with disclosure.
  - Tag each REL-P0 row with its level and mark it `SAFETY-GATE` or `BREADTH`.
  - Name the person who declares each level reached, and the time of each declaration (see A3-02).
- **Acceptance test:**
  - Every REL-P0 row has exactly one level and one class.
  - A reviewer can name, from the PRD alone, which tests must be VERIFIED before a write descriptor exists in the demo profile.
  - DEPLOYMENT and TEST_STRATEGY cite the ladder.
  - An automated check (for example a CI step that reads traceability status) fails the demo build when the profile registers a write capability while any L1 gate test is not VERIFIED.

### A3-02 Blocker: the set has no time-boxed plan or decision deadlines, and the two documents that should hold them do not exist

- **Location:** PRD section 10, lines 208-220; PRD cross-references, line 259; FRD cross-references, line 790; HLD open issues, lines 426-438; SRD open issues, lines 226-236; README.md document map rows for TASKS.md and REQUIREMENTS_TRACEABILITY.md.
- **Failure scenario:** On 2 Dec the team finishes documentation. H§16 (H:L413) had scheduled "Dec 2 foundations and governed read workflow". H§20 (H:L485) says "No implementation begins until critical issues are resolved", and it requires Round A, B and C reviews, each with resolution and three verification reviews. The four target documents alone carry 39 open issues (PRD 7, FRD 12, SRD 9, HLD 11), and many of them need an "owner decision" or an ADR. No document assigns a deadline to any decision or spike. Review and ADR work take Dec 3. Foundations start on Dec 4. At 22:00 IST nothing beyond spikes is VERIFIED. The baseline fallback in H§1 is "release only verified capabilities, disclose missing ones, and obtain owner decision". That fallback then fires at the deadline instead of at a planned checkpoint.
- **Evidence:**
  - README.md lists `TASKS.md` ("Dependency-ordered task graph, waves, owners, checkpoints") and `REQUIREMENTS_TRACEABILITY.md`. Neither file exists (checked on this review). PRD:L259 and FRD:L790 cite REQUIREMENTS_TRACEABILITY.md.
  - PRD:L210 "Time-box to the deadline" and L217 "At each milestone, record an executable demo path". No milestone is dated in any target document. The only dated items are the hardware note (SRD:L23) and a remark in DEPLOYMENT:L518 that hosting feasibility "cannot be assessed until SPK-08 and SPK-07 run".
  - The "Owner role" columns (FRD:L17-25, SRD:L13-21) are Crew role labels. The human owner who must approve ADRs and scope changes (PRD:L214-216) is not named, and no turnaround time is given.
- **Proposed correction:**
  1. Create TASKS.md before Round B. It needs dated checkpoints in IST tied to the ladder in A3-01. Suggested checkpoints: CP0, spikes SPK-01/02/03/08-step-1 pass or blocked, by 3 Dec 06:00. CP1, L0 VERIFIED, by 3 Dec 22:00. CP2, L1 VERIFIED or write path disabled, by 4 Dec 14:00. CP3, freeze and submission evidence, by 4 Dec 20:00.
  2. Add a "Decision register" table to PRD section 12 or to ADR.md. It lists every open issue that blocks L0 or L1 (at minimum OI-PRD-02, OI-PRD-04, OI-FRD-03, OI-FRD-04, OI-FRD-12, HLD OI-1, OI-5, OI-6, OI-9, SRD OI-8, OI-9) with a decider and a latest decision time. All other open issues are marked "does not block L0/L1, defer".
  3. State in PRD section 10 that the EGM gate in H§20 blocks only on Blockers that affect L0 or L1. Majors and Nits on L2 breadth do not block coding. This is a documented non-safety-critical scope decision, which H§20 allows.
  4. Create a REQUIREMENTS_TRACEABILITY.md skeleton with every REL, RF, NFR, OBS and RET ID at status NOT_STARTED, so that progress can be measured.
- **Acceptance test:**
  - TASKS.md exists, every task has a checkpoint and an owner, and the checkpoint times end no later than 4 Dec 22:00 IST.
  - Every open issue in the four target documents appears in the decision register with "blocks L0/L1: yes/no".
  - The traceability file lists every ID defined in PRD, FRD and SRD. This can be checked by a script that compares ID sets.

### A3-03 Blocker: the reconciliation computation and the shadow baseline, the core of the primary demonstration, have no component, port or capability type

- **Location:** FRD section 3.3 diagram, lines 86 and 95; FRD RF-03 main flow, lines 311-316; FRD RF-02.10, line 295; PRD section 7 step 3, line 121; HLD section 1 component table, lines 11-39; HLD section 7 walkthrough, lines 303-365.
- **Failure scenario:** The implementer of the primary demo needs three things. The settlement file comes from the file adapter, the operational records come from the SQL adapter, and "deterministic decimal arithmetic identifies unmatched records" (H:L23, PRD:L121). The FRD shadow diagram sends `WF->>B: deterministic computation` (FRD:L95) to a "Baseline process" participant (L86). No HLD component is a baseline process or a deterministic transform. The four adapters are read and write I/O, and RF-02.10 (L295) forbids code in contracts. The implementer has two quick options. One is to write the settlement-matching code inside `src/relayforge/worker`. That puts example-specific logic in production modules, which breaks INV-20 and the T02 image check. The other is to let Pi perform the matching, which breaks "deterministic arithmetic" and the rule that the model is not trusted with business results (PRD-G-02). Either way the shadow comparison is not independent of the candidate. H:L95 puts the baseline in `examples/financial-reconciliation/`, which is excluded from production images. No document says how the product reaches it.
- **Evidence:**
  - HLD:L11-39 lists COMP-01..COMP-27. None is a baseline runner or a deterministic transform. COMP-20 (L32) "Evidence engine" grades results but does not produce them.
  - HLD:L303-365 shows only a write step. The read-and-compute path that the demo depends on is described as a "variation" (L305) and never drawn.
  - EVALUATION_SPEC:L151 requires a "baseline process version" but defines no component for it.
- **Proposed correction:** Record an ADR and reflect it in HLD and FRD:
  - (a) The baseline is an external deterministic process that the product reaches only through a registered read capability. For the demo, a SQL view or procedure in `example-db`, or a REST endpoint on an example service, returns the baseline result set. The baseline is therefore versioned by its connector revision and stays outside production images.
  - (b) Add a small set of product-generic, non-Turing-complete deterministic step types to the contract schema, for example `join_on_keys`, `decimal_diff` with currency and tolerance, and `filter`. A pure domain service executes them in the worker (new COMP-28 "Deterministic step executor"). Contracts reference these step types by name and parameters only, which keeps RF-02.10 intact.
  - (c) Add the read-and-compute path to the HLD walkthrough.
  - State that the candidate's unmatched set comes from (b), and that Pi only explains the set and proposes the next capability.
- **Acceptance test:**
  - HLD has a component that owns deterministic computation, with inbound and outbound ports.
  - FRD RF-03 names the capability through which the baseline is obtained.
  - T02 still passes with no example code in `src/relayforge`.
  - A T03 run shows the unmatched set produced by the step executor, with no model call on the arithmetic path. Spans show no inference span between the reads and the comparison.

### A3-04 Major: the model provider key is on the critical path of every P0 level and has no escalation deadline or feasible fallback

- **Location:** SRD open issue 8, line 235; PRD REL-P0-05, line 164; PRD section 10, lines 214-216.
- **Failure scenario:** No key exists on the planning host (SRD:L235), so SPK-01 and SPK-07 are BLOCKED. Pi is required for both L0 and L1, through T04. H§15 (H:L409) allows "approved compatible local/free provider only after spike". A local model will not fit in about 1.1 GB of free RAM next to the 2.5-5 GB stack estimate (TRD:L464). If the key arrives late on Dec 3, SPK-01 runs late, the proposal schema is unvalidated while the harness is being built, and T04 may fail on structured-output support on Dec 4. By then MODEL_UNSUPPORTED leaves no path to any release.
- **Evidence:** SRD:L235 "No key exists on the planning host, so NFR-13 and the live tests are blocked until one is configured." No target document gives a date by which the owner must provide the key or approve a specific free provider.
- **Proposed correction:** Add a decision-register entry (A3-02): "Provider and key for SPK-01 approved by 3 Dec 06:00 IST, or the owner is informed that L0 is unreachable." Require SPK-01 to test at least two candidate profiles so that a structured-output failure has an approved alternative. State in PRD section 10 that without T04 VERIFIED no level is releasable. Do not allow a mock, consistent with TRD:L480.
- **Acceptance test:** The decision register contains the provider decision with a time and decider. SPK-01 `result.md` lists two or more profiles with pass or fail. PRD section 10 contains the "no T04, no release" rule.

### A3-05 Major: footprint and hosting feasibility are scheduled last, contrary to the baseline, and the RAM estimate omits required containers

- **Location:** SRD NFR-46, line 118; SRD open issue 9, line 236; HLD section 3 topology, lines 78-142 (egress proxy at L105 and L140); HLD COMP-23, line 35. Cross-checked: TRD:L131 and TRD:L448-466.
- **Failure scenario:** The full-stack measurement waits for assembled code (TRD:L131, "SPK-08 full measurement runs last"). On Dec 4 the team finds that the stack does not fit in Docker Desktop's VM allocation alongside Kiro, a browser and Playwright. The functional application URL that H§18 requires then has no host. Option A (local self-host, DEPLOYMENT:L355) needs the machine awake through judging. Option B needs an account, which needs owner approval. The owner decision arrives on deadline day. The RAM estimate also under-counts, because it has no rows for the demo OIDC identity provider (HLD COMP-23, DEPLOYMENT:L51 "Self-hosted OIDC provider (open issue)"), the proposed egress allowlist proxy (HLD:L105) or image builds.
- **Evidence:**
  - H:L413 "Run hosting/provider feasibility in phase 0 rather than waiting until the last day." H:L417 phase 0 includes "measure memory and verify hosting path".
  - SRD:L236 "NFR-02 and NFR-46 may not be demonstrable on that host."
  - TRD RAM table, L448-464: no idp row and no egress proxy row.
- **Proposed correction:** In SRD NFR-46, require a phase-0 partial footprint run using the pinned official images (postgres, temporal, chosen IdP, proxy, egress proxy, Presidio worker with the chosen spaCy model) by CP0. Add the missing rows to the TRD estimate. Add a hosting decision to the decision register with a deadline before CP1. HLD section 3 should state which containers are in the demo profile and which are optional.
- **Acceptance test:** TRD section 8 has rows for every container in HLD section 3 that belongs to the demo profile. SPK-08 step 1 has a result dated before CP0. The decision register names the hosting option and approver before CP1.

### A3-06 Major: maker/checker approval in the demo depends on an identity provider that no document chooses

- **Location:** HLD COMP-23, line 35; HLD open issue 9, line 436; PRD OI-PRD-04, line 242; PRD section 7 step 6, line 124.
- **Failure scenario:** The demo needs separate operator and reviewer identities from a configured IdP (PRD:L124, H§9), and has to show that self-approval is rejected (T09). The IdP is "External, or an optional container (open issue)". On Dec 3 the API needs OIDC wiring, and no IdP exists. The likely quick fix is a dev login, an env-seeded local password store or a header-based persona. That conflicts with PRD-NG-12 ("persona headers ... default coordinator") and SECURITY:L446, and it weakens the approval invariant that L1 depends on.
- **Evidence:** HLD:L35 "External, or an optional container (open issue)". PRD:L242 "The creation procedure is not specified." DEPLOYMENT:L524 "the demo identity provider" is not named in any ADR.
- **Proposed correction:** Add an ADR that picks the demo IdP and the account-creation procedure, and add it to phase 0 as a spike step (OIDC login for two users, JWKS validation, CSRF session). Put the IdP container in the HLD demo topology and the RAM table, or record the owner approval for an external free tenant. Mark the IdP as an L1 gate dependency.
- **Acceptance test:** HLD COMP-23 names the product and its placement. A phase-0 result shows two distinct identities logging in, and an approval by the requester rejected with 403.

### A3-07 Major: two H§9 isolation MUSTs, internal service authentication and Pi egress restriction, have no mechanism

- **Location:** HLD section 4 boundary table, B3 and B4, lines 209-210; HLD section 3 note, line 140; HLD open issues 5 and 6, lines 432-433.
- **Failure scenario:** Under time pressure the worker calls the reasoning worker over the Compose network with no credential, because "a private network alone is not an authentication mechanism" (H§9) is not backed by a chosen mechanism. The Pi container can reach any internet host. A compromised dependency in the Node SDK exfiltrates sanitized context to an arbitrary host. Neither T04 nor T07 detects this, because nothing tests egress. INV-01 and the H§9 control-plane separation then hold only on paper.
- **Evidence:** HLD:L209 "Mutually authenticated or scoped service credentials", L210 "Egress limited to the model endpoint. Needs an enforcement mechanism (open issue)". HLD:L433 "The mechanism (mutual TLS or scoped tokens) is not chosen." No SRD row requires an egress test.
- **Proposed correction:** Choose the simplest mechanisms that satisfy H§9 for a single host. Use a static per-service bearer token from the secret store, verified by the reasoning worker, with a scoped audience. Put the reasoning worker on an internal-only network and route its egress through a forward proxy with a one-host allowlist. Record both choices in an ADR. Add an SRD or SECURITY row with a negative test: the reasoning worker gets a connection failure for any host other than the model endpoint, and unauthenticated requests to it get 401.
- **Acceptance test:** The ADR exists. A test inside the reasoning-worker container shows connection refusal to a non-allowlisted host and success to the model endpoint. A request without the service token returns 401.

### A3-08 Major: adapter code and connector credentials are reachable from three processes, including the internet-facing API and a reconciler outside Temporal

- **Location:** HLD COMP-05, line 17; COMP-15, line 27; COMP-20, line 32; zone Z3, line 153.
- **Failure scenario:** COMP-15 is "Called by COMP-07, COMP-05 and COMP-03 (registry, validation)". Connector validation tests connectivity and authentication (FRD:L192), so the API process, which is internet-facing through Z1, resolves connector secrets and opens connections to enterprise systems. An SSRF or deserialization bug in the API then reaches enterprise credentials. Separately, COMP-05 (reconciler) calls "ReadAdapter and WriteAdapter (reconcile)" from its own container, outside Temporal. This creates a second control path for external effects, which conflicts with INV-02 ("Temporal is the only durable scheduler and control-flow authority"). It also duplicates the executor's fencing and audit logic in another process. COMP-20 in the API (activation) also lists ReadAdapter as outbound.
- **Evidence:** HLD:L153 says Z3 "Holds connector credentials by reference". HLD:L152 puts the API in Z2, not Z3. Yet L27 and L32 let Z2 call adapters. FRD:L191 already makes validation asynchronous (202), so nothing requires it to run in the API.
- **Proposed correction:** Make COMP-07 (worker) the only process that loads `forge` adapters and resolves connector secrets. Connector validation and evidence-engine reads run as Temporal activities started through the outbox. The reconciler only detects stale or unknown items and starts or signals a Temporal reconcile workflow. It never calls adapters. Update COMP-05, COMP-15 and COMP-20 inbound and outbound ports. Add an import-linter or dependency check: the API and reconciler entry points do not import `relayforge.forge`.
- **Acceptance test:** In the HLD table only COMP-07 lists adapter ports. A test shows that the API and relay or reconciler images or entry points cannot import `relayforge.forge`. T21 SSRF tests against the API show no outbound connection to connector destinations.

### A3-09 Major: the Planner component and plan revisions have no clear author or caller

- **Location:** HLD COMP-08, line 20; COMP-09, line 21; HLD walkthrough, lines 333-339; FRD OI-FRD-12, line 774; FRD RF-05.13, line 463.
- **Failure scenario:** HLD says COMP-08 calls ModelGateway and COMP-09 is "Called by COMP-08". The walkthrough has `WK->>CTX` and `WK->>PI` (L335, L338) and no Planner participant. One engineer builds plan revisions in the Planner. Another treats each Pi proposal as the plan step. Approvals and proposals carry `plan_revision` (FRD:L470), and goal revision must "invalidate dependent plans" (RF-05.13). If two components can create plan revisions, or none does, a goal revision can leave an approval bound to a plan revision that nobody bumps. The stale approval stays dispatchable, which breaks INV-10.
- **Evidence:** H:L111 Planner port: "versioned bounded plan/next step". FRD:L774: "who authors a plan ... is not specified." The HLD walkthrough omits the component the HLD table makes responsible.
- **Proposed correction:** Decide whether the Planner earns its place. Simplest option: the Planner is the single application service that owns `plan_revisions`. It derives the static step list from the contract DAG, calls ContextBuilder and ModelGateway for the next step, and is the only writer that bumps `plan_revision`. Draw it in the HLD walkthrough. If the decision is instead that the harness owns plans, delete COMP-08 and move the port. Do not keep both.
- **Acceptance test:** Exactly one component in HLD lists `plan_revisions` as owned state, and the walkthrough shows it. A T10 or T14 case shows that a goal revision bumps `plan_revision` and that the old approval is rejected at final authorization.

### A3-10 Major: SRD NFR-02 states a target as a MUST that the SRD itself says may be undemonstrable

- **Location:** SRD section 2.1, lines 29 and 34; SRD NFR-41, line 113; SRD open issue 9, line 236; PRD OI-PRD-06, line 244.
- **Failure scenario:** A release reviewer reads NFR-02, "The system MUST sustain 100 concurrent accepted workflows", as a release requirement. On the 7.9 GB host, T24 does not reach 100, or is not run. The release then either fails a MUST or reports the number without a measurement, which the documents forbid. NFR-41 then calls the 100-workflow figure "The scalability claim", which turns an unmeasured target into a public claim.
- **Evidence:**
  - SRD:L29: "All rows in this table are targets."
  - SRD:L34: "The system MUST sustain 100 concurrent accepted workflows."
  - H§15: "Proposed targets, not benchmarks."
  - PRD:L244: "They are not release thresholds until the owner sets them."
- **Proposed correction:** Reword NFR-02 as follows: "Accepted-workflow concurrency MUST be measured and reported against a target of 100 under bounded queue load. The release reports met, missed or not measured." Reword NFR-41 as follows: "No scalability claim beyond the measured T24 result."
- **Acceptance test:** No SRD row with a numeric target uses "MUST sustain" or "MUST achieve". A grep for "MUST sustain" in docs returns nothing. NFR-41 contains no unmeasured figure.

### A3-11 Major: FRD and SRD requirements carry no release tier, so the P0 boundary cannot be derived and some rows contradict PRD conditions

- **Location:** FRD sub-requirement tables, sections 4-12 (for example RF-01.26 line 245, RF-08.03 line 664, RF-09.22 line 743); FRD line 13; SRD sections 2-6 (RET-01..18 lines 196-213).
- **Failure scenario:** An engineer plans from the FRD, because that is where testable requirements live. Every row is MUST and has no tier. RF-01.26 says "The MCP adapter MUST use a pinned server ... with an actual integration test", with no condition. PRD REL-P0-04 (L163) and FRD:L201 make MCP conditional on SPK-05. RF-08.03 requires "offline, adversarial, regression and shadow evaluations", while H§12 says "For P0 use deterministic graders + manual review". The engineer either builds L2 breadth before L1 safety, or marks a release FAILED for a conditional item.
- **Evidence:** FRD:L245 contradicts PRD:L163 and FRD:L201. The FRD row format (L218) has no tier column. SRD row format (L10) has no tier column either.
- **Proposed correction:** Add a "Level" column (L0, L1, L2 or P1, per A3-01) to every FRD and SRD requirement table. Prefix RF-01.26 and RF-01.27 with "If SPK-05 passes". Mark RF-08.03 regression and adversarial suites L2 unless they are T07 or T16 cases.
- **Acceptance test:** Every FRD and SRD requirement row has a level. No L0 or L1 row depends on an item that the PRD marks conditional or P1. A script that compares tiers between PRD REL items and FRD and SRD rows reports no conflict.

### A3-12 Major: the SRD adds costly requirements beyond the baseline without an ADR or tier

- **Location:** SRD RET-10, line 205; RET-07, line 202; OBS-11, line 154; RET-13, line 208.
- **Failure scenario:** RET-10 requires that "After a restore, the retention and erasure log MUST be replayed or re-applied before the system accepts traffic." This needs an erasure log, a replay mechanism and a startup gate, none of which the baseline specifies. The handoff says only "do not promise instant removal from immutable backups" and "addresses Temporal/backup retention" (H§6). The team either spends scarce time on it, or ships without it and records a FAILED MUST. OBS-11 (label registry with a test) and RET-07 (a new privileged role) have the same problem on a smaller scale. RET-13 adds "workspace export" beyond `POST /v1/audit/exports`.
- **Evidence:** README.md: "When a document and the handoff disagree, the handoff wins until an ADR ... records an approved change". H§0: "Do not silently reduce MUSTs". Adding MUSTs silently is the mirror of that rule. SRD:L176 itself says "No default period is invented here", but it adds mechanisms.
- **Proposed correction:** Reclassify RET-10 as SHOULD at P1, plus a P0 documented limitation: "a restore may reintroduce erased data until the erasure procedure is re-run manually (runbook step)". Reclassify OBS-11 as SHOULD. Keep RET-07 only as a documented procedure for P0. Limit RET-13 to the audit export in H§10. Mark every SRD row that goes beyond the baseline as "derived, not in handoff", so the Elephant can raise an ADR or drop it.
- **Acceptance test:** Every SRD MUST row cites a handoff sentence that contains the obligation, or is tagged "derived" with an ADR reference. RET-10 is not an L0 or L1 gate.

### A3-13 Nit: relay and reconciler are separate containers in HLD but one container in the RAM estimate

- **Location:** HLD COMP-04 and COMP-05, lines 16-17; HLD topology, lines 92-93; HLD open issue 1, line 428. Cross-check: TRD:L458 "Outbox relay and reconciler | relay".
- **Failure scenario:** The demo profile is sized from the TRD single-container row, but Compose defines two Python processes, and the memory limit is exceeded.
- **Evidence:** HLD:L17 has a "`reconciler` container ... (proposed)". TRD:L458 counts one container.
- **Proposed correction:** For P0 (YAGNI), run relay and reconciler as two loops in one `relay` process. Update HLD COMP-05 and the topology to match TRD. Revisit only if measurement shows interference.
- **Acceptance test:** HLD section 3 and TRD section 8 list the same set of containers.

### A3-14 Nit: API queries Temporal directly in the component table but not in the topology, which widens Z2's reach without need

- **Location:** HLD COMP-06, line 18 ("gRPC from COMP-04, COMP-07 and COMP-03 (query)"); topology edges, lines 115-135.
- **Failure scenario:** The API is given Temporal client credentials to answer status queries. The internet-facing process can then reach the orchestration plane. Status could also diverge from the Run Store projection, which INV-03 makes authoritative.
- **Evidence:** No API-to-Temporal edge appears at L115-135. HLD:L392 says "UI projection and run events | Run Store".
- **Proposed correction:** Remove "COMP-03 (query)" from COMP-06. The API reads run status only from the Run Store projection.
- **Acceptance test:** In HLD only COMP-04, COMP-05 and COMP-07 connect to Temporal. A dependency check shows the API entry point does not import the Temporal client.

### A3-15 Nit: the Python client example is P0 in the PRD but SHOULD in the FRD, and is verified by the wrong test

- **Location:** PRD REL-P0-16, line 175; FRD RF-09.23, line 744.
- **Failure scenario:** At release, one document counts the Python client as missing P0 scope and the other counts it as optional. T27 (UI accessibility) cannot verify a Python client.
- **Evidence:** PRD:L175 "Minimal Python client example ... | T27". FRD:L744 "SHOULD be provided for P0 | T26". H§10: "minimal Python client example for P0".
- **Proposed correction:** Align both documents to the H§10 wording (P0, level L2 breadth). Verify it with T26 (clean-clone journey runs the example).
- **Acceptance test:** PRD and FRD use the same keyword and the same test ID for the Python client.

### A3-16 Nit: object storage is listed in both P1 and P2

- **Location:** PRD REL-P1-09, line 195; REL-P2-03, line 203.
- **Failure scenario:** Status reporting double-counts one deferred item, or each tier assumes the other owns it.
- **Evidence:** H§1 lists object storage under P2. ADR-09 says "object store P1/P2".
- **Proposed correction:** Keep a single row, REL-P2-03, citing H§1 and noting ADR-09's "P1/P2" range. Delete REL-P1-09.
- **Acceptance test:** Object storage appears in exactly one REL row.

### A3-17 Nit: owner role codes differ between FRD and SRD

- **Location:** FRD lines 19-25 (`CONN-SEC`, `EVAL-QA`); SRD lines 15-21 (`SECENG`, `QA-SRE`).
- **Failure scenario:** A traceability script or a task-assignment query that groups by owner splits one role into two and under-reports one role's load.
- **Evidence:** The same H§16 roles use different abbreviations in the two documents.
- **Proposed correction:** Define the role codes once in README.md "Shared conventions" and use them in every document.
- **Acceptance test:** A grep across docs finds only one code per H§16 role.

## Items checked and found sound

- No YAGNI violations against the baseline's frozen choices. The documents add no cache, queue, vector store, Kubernetes or second orchestrator. pgvector, object storage, SSO/SCIM and multi-region are correctly kept out of P0.
- State ownership (HLD section 8, lines 382-399) matches H§7 one-to-one.
- Honesty rules (SRD NFR-09..17, PRD-G-13, PRD-NG-14) are specific and testable.
- The module dependency rules (HLD section 5) are enforceable and are not over-specified.

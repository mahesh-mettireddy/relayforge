# Round A verification, reviewer V3: implementation readiness, operational feasibility and test coverage

| Field | Value |
|---|---|
| Reviewer | V3 |
| Persona | Skeptical Architect (Zoom Out Goldfish), `tools/egm-up/agents/zoom_out.md` |
| Mode | REVIEW (verification of prior findings A3-01..A3-17 plus new findings) |
| Standard | `tools/egm-up/resources/document_standards/zoom-out-standard.md` |
| Upstream EGM revision | a05c9c7c53e92188ba2c10f8f63a59eab19a2572 |
| Reviewed commit SHA | d5e55d56f1ef9c8c295530b373ab052f5860cf9b |
| Independence mechanism | Fresh-context Kiro reviewer subagent, no author conversation. Other review reports, CORRECTIONS-* files and author narratives were not read. |
| Scoped input files | Targets: `docs/PRD.md`, `docs/FRD.md`, `docs/SRD.md`, `docs/HLD.md`, `docs/TASKS.md`, `docs/TEST_STRATEGY.md`. Baseline: `docs/handoff/RelayForge_Kiro_Handoff.md`, `docs/README.md`. Prior findings: `docs/reviews/round-A/A3-zoom-out-feasibility.md`, `docs/reviews/round-A/RESOLUTION.md`. Existence checks only (no code review): `docs/REQUIREMENTS_TRACEABILITY.md`, `docs/evidence/*`, `scripts/ci/`, `.github/workflows/`, `deploy/`, `backend/`. Cited but outside the target set: `docs/DEPLOYMENT.md` DEP-05/06 (line 372-373). |
| Environment assumed for feasibility | Cloud sandbox, 8 CPU, 30 GB RAM, no container runtime. Container tests run in GitHub Actions. |

Line references are to the files at the reviewed commit.

## Severity counts

| | Count | IDs |
|---|---|---|
| A3 findings RESOLVED | 12 | A3-03, -06, -08, -09, -10, -11, -12, -13, -14, -15, -16, -17 |
| A3 findings PARTIALLY_RESOLVED | 5 | A3-01 (Blocker), A3-02 (Blocker), A3-04, A3-05, A3-07 |
| A3 findings NOT_RESOLVED / CONTESTED_BY_DECISION | 0 | |
| New Major | 4 | V3-N01 .. V3-N04 |
| New Nit | 2 | V3-N05, V3-N06 |
| New Blocker | 0 | |

## Per-finding verification

| A3 ID (severity) | Status | Evidence and remaining gap |
|---|---|---|
| A3-01 Blocker, no safety cut line | PARTIALLY_RESOLVED | Resolved: ladder L1/L2/L3 at PRD:157-172, every REL-P0 row has Tier and Class (PRD:178-197), write-capability rule at PRD:167-172, HLD COMP-14 (HLD:26) and TASKS:26, 133 repeat it. Remaining: the gate-test lists disagree with each other and with the REL rows (V3-N01), and the "traceability status" that the CI step reads has no defined source for T-ids (V3-N02). Acceptance criterion 4 (automated check fails the build) is not met by any named task. TASK-41 (TASKS:110) is NOT_STARTED, which is expected, but its definition is incomplete. |
| A3-02 Blocker, no time-boxed plan | PARTIALLY_RESOLVED | Resolved: `TASKS.md` and `REQUIREMENTS_TRACEABILITY.md` now exist (D-A16 part 1; traceability lists 1147 IDs, REQUIREMENTS_TRACEABILITY.md:5). Not resolved: D-A16 required "dated milestones (IST) and decision deadlines" (RESOLUTION.md:34). `grep` for dates, "IST", "deadline", "decision register" and "milestone" in TASKS.md returns only the word "Checkpoints" at TASKS:128-134, which are event checkpoints with no time. There is no Owner column in any TASKS table (TASKS:48, 60, 75, 97, 115). PRD:262, PRD:245 (rule 14), PRD:172, PRD:276 and PRD:292 all say the dated decision register lives in TASKS.md. It does not exist. Open Blocker-level criterion: "every task has a checkpoint and an owner, and the checkpoint times end no later than 4 Dec 22:00 IST". Not met. |
| A3-03 Blocker, no home for deterministic computation / baseline | RESOLVED (design) | HLD COMP-31 `compute.match_records` (HLD:43), COMP-24 baseline script (HLD:36), shadow walkthrough with a `CMP` participant and no model on the arithmetic path (HLD:404-425), FRD RF-03 main flow step 3 (FRD:321), RF-03.15/16 (FRD:360-361), RF-07.29 (FRD:644), RF-02.17 (FRD:308), TASKS:87 (TASK-27, deps TASK-22/25/31, exit T03/T16, no model call). Owner of the computation is COMP-31 in the worker. Owner of the baseline is the customer's process reached through the file adapter. The test half of the acceptance criterion is missing: see V3-N04. |
| A3-04 Major, model key on critical path | PARTIALLY_RESOLVED (escalated per RESOLUTION.md:51) | The dependency is now explicit: TASKS:63, 67, 88, 139 show TASK-08, TASK-12 and TASK-55 BLOCKED, and T04 is a gate in the PRD ladder (PRD:163). Not resolved: no deadline for the owner decision, no two-profile fallback and no "no T04, no release" sentence in PRD section 10 (PRD:232-245). TASKS:139 states the blocker without a date. Depends on the TASKS dated register (A3-02). |
| A3-05 Major, footprint scheduled last | PARTIALLY_RESOLVED | SRD:130 (NFR-46) now requires a partial footprint run in phase 0 before other spike results are trusted. TASKS:68 contradicts it: TASK-13 (SPK-08) depends on TASK-16, which is IN_PROGRESS (TASKS:71), and is NOT_STARTED, while SPK-02, 03, 04, 05 and 06 are already marked VERIFIED (TASKS:51, 62, 64, 65, 66). The hosting decision with approver and deadline is not in any target document. The TRD RAM rows requested by A3 are outside the target set and were not checked. |
| A3-06 Major, identity provider unchosen | RESOLVED | Dex named and placed: HLD:35 (COMP-23), PRD:277 (OI-PRD-04 closed), TASKS:79 (TASK-19 depends on TASK-16, TASK-18; exit T22). Self-approval rejection is covered by T09. |
| A3-07 Major, no mechanism for service auth and Pi egress | PARTIALLY_RESOLVED | Mechanisms chosen and placed: HS256 service token (HLD:23), Squid egress proxy (HLD:42), Temporal on internal `control` only (HLD:18), DEP-05/06 (DEPLOYMENT.md:372-373). The A3 acceptance tests (connection refusal to a non-allowlisted host, 401 without token) appear in no T-scenario oracle in TEST_STRATEGY (V3-N04). |
| A3-08 Major, adapters reachable from API and a reconciler outside Temporal | RESOLVED | HLD:15 (API never runs adapters, never calls Temporal), HLD:17 (reconciliation is Temporal workflows, no reconciler container), HLD:19 (worker only), HLD:27 and HLD:32 (API reads registry records only), import contract `api-has-no-adapters-or-temporal` (HLD:279). |
| A3-09 Major, Planner has no author | RESOLVED | HLD:20 COMP-08 is the single owner of plan revisions, implemented by the `plan_next_step` activity; FRD:803 records D-A14; TASKS:85 (TASK-25). |
| A3-10 Major, NFR-02 MUST on a target | RESOLVED | SRD:35 (reported as met, missed or not measured), SRD:125 (NFR-41). `grep -rn "MUST sustain"` over `docs/` outside `reviews/` returns nothing. |
| A3-11 Major, no tier on FRD/SRD rows | RESOLVED | Tier column on all FRD tables (header at FRD:222, 290, 344, 396, 461, 550, 614, 680, 741) and SRD rows (counts: FRD L1 122, L2 86, L3 13, P1 3; SRD L1 47, L2 12, L3 31, P1 2). MCP rows are conditional and L3 (FRD:249-250). RF-08.03 split (FRD:684-685). |
| A3-12 Major, SRD beyond-baseline MUSTs | RESOLVED | RET-10 is SHOULD, P1 with a documented P0 limitation (SRD:217), OBS-11 SHOULD, P1 (SRD:166), RET-07 documented procedure (SRD:214), RET-13 limited with the wider export marked derived (SRD:220). |
| A3-13 Nit, relay and reconciler containers | RESOLVED | No separate reconciler container (HLD:17). |
| A3-14 Nit, API queries Temporal | RESOLVED | HLD:15 and HLD:18 (Temporal reached by COMP-04 and COMP-07 only). |
| A3-15 Nit, Python client tier and test | RESOLVED | PRD:197 (L3, BREADTH, T26), FRD:766 (T26, L3). |
| A3-16 Nit, object storage in P1 and P2 | RESOLVED | PRD:225 is the only REL row. `REL-P1-09` is absent. |
| A3-17 Nit, role codes | RESOLVED | One code set defined at FRD:17-24. `CONN-SEC` and `EVAL-QA` no longer occur in `docs/`. The A3 proposal to host the table in README "Shared conventions" (README.md:99) was not followed. This is harmless. |

## Readiness assessment against the stated environment

The plan now solves the root problem on paper. The Connect, Validate, Shadow path has a named computation owner (COMP-31), the model stays off the arithmetic path, and TASKS.md orders the work by wave with a provisional contract freeze, a security-review gate and a rule that heavy verification runs in GitHub Actions (TASKS:16). That rule fits a sandbox with no container runtime. The sandbox can run lint, type checks, unit tests and spikes that need no container. T02, T06, T12, T13, T15, T24, T25, T26 and anything using Compose, Testcontainers or Playwright can only be verified in CI.

Implementation paths named by TASKS.md exist as scaffolding: `backend/src`, `backend/migrations`, `reasoning-worker`, `frontend`, `spikes`, `deploy/{caddy,dex,squid,compose,postgres,docker}`, `scripts/ci/`, and the workflows `ci-fast`, `ci-integration`, `ci-security`, `ci-browser`, `ci-reliability`, `ci-eval`, `ci-release` plus five spike workflows. No script in `scripts/`, `.github/` or `deploy/` implements the write-capability registration gate (`grep -ril "write.capab"` returns nothing). That is consistent with TASK-41 being NOT_STARTED. It means PRD:170 is a stated rule with no implementation yet and no defined input (V3-N02).

On the P0 cut line, the critical path through TASK-27 (first demonstrable Shadow path, TASKS:132) depends on TASK-22, 25, 31, 18, 19 and 24, all NOT_STARTED. Only the scaffolding, domain model and four spikes are VERIFIED. The path is plausible. It is not demonstrable at this commit.

## New findings

### V3-N01 Major: three different lists define the gate for the same release level, and the L1 list omits tests that the L1 REL rows require

- **Section:** PRD 9.0 ladder table (PRD:163-165), write-capability rule (PRD:169), PRD 9.1 REL rows (PRD:178-197), TASKS waves (TASKS:25-26) and checkpoint 4 (TASKS:133).
- **Counterexample:** PRD:163 declares L1 reached when T01, T02, T03, T04, T06, T07, T08, T16 and T22 are VERIFIED. REL-P0-06 (Temporal durable runs, L1, SAFETY-GATE) is verified by T05 (PRD:183), REL-P0-07 (L1) by T10, T16, T23 (PRD:184), REL-P0-14 (L1) by T26 (PRD:195), REL-P0-15 (L1) by T23 (PRD:196), REL-P0-12 (L1) by T20, T27 (PRD:190). T05, T10, T20, T23, T26 and T27 are not in the L1 gate. The owner can declare L1 with durable runs, evidence lifecycle and the demo deployment untested. The write rule at PRD:169 lists T09, T12, T13, T14, T16, T17, T22. The L2 row at PRD:164 lists T05, T09, T10, T12, T13, T14, T15, T17. TASKS:26 matches PRD:164. TASKS:25 (W2 gate) lists T01, T02, T03, T06, T08, T11, T16, T21, T23 and omits T04, T07 and T22, which PRD:163 requires. A write capability can be registered under PRD:169 while T05, T10 and T15 (outbox and command delivery faults, so a failed row can block a later cancel) are not VERIFIED.
- **Proposed edit:** Derive the gate list by script. Every REL-P0 row with Class SAFETY-GATE and Tier Lk contributes its Verification T-ids to the gate of level Lk and all lower levels. Replace the three hand-written lists in PRD:163-164, PRD:169, TASKS:25-26 and TASKS:133 with a reference to that derived list. Make the write rule equal to the full L2 gate.
- **Acceptance test:** A script (`scripts/ci/`) computes the gate sets from PRD 9.1 and fails `ci-fast` docs when any hand-written gate list in PRD or TASKS differs. The L1 gate set contains T05, T10, T20, T23, T26, T27. The write rule set contains T05, T10, T15.

### V3-N02 Major: the write-capability CI gate has no defined data source, and TASK-41 does not depend on the tasks that produce its inputs

- **Section:** PRD:170 ("a CI step that reads the traceability status"), TASKS:110 (TASK-41), TASKS:3-5 (status rules).
- **Counterexample:** `REQUIREMENTS_TRACEABILITY.md` has one row per requirement ID (INV, PRD-U, DEP, ...). T-ids appear only in the Tests column. No row has the ID `T09`. Statuses move only through `status_overrides.csv`, which currently holds only requirement rows at IN_PROGRESS. "T09 is VERIFIED" has no definition. A CI step cannot evaluate PRD:170 without inventing one. TASK-41 depends on TASK-39 and TASK-40 (both reach TASK-34 and TASK-32 only). T16 (TASK-27), T17 (TASK-37), T14 and T05 (TASK-33), T22 (TASK-19, TASK-40) are not upstream of TASK-41, so TASK-41 can be marked done with those tests NOT_STARTED. The gate would then be a check that fails open until the author adds rows.
- **Proposed edit:** Add a test-status record (one row per T01..T28, status, evidence run link, commit SHA) to `docs/evidence/` and state in PRD:170 that the gate reads it. Define "T-id VERIFIED" as all jobs mapped to it in TEST_STRATEGY section 10 green on the same commit. Add a negative self-test for the gate. Add TASK-27, TASK-33, TASK-37 and TASK-19 to TASK-41's Depends or state that the gate checks the record, not task order.
- **Acceptance test:** With T12 set to NOT_STARTED in the record, the gate job fails when the demo profile contains a write descriptor, and passes when no write descriptor exists. The job's own test is part of TASK-41's exit.

### V3-N03 Major: the declared fallback "release L1 only" cannot pass the release gate defined in TASKS

- **Section:** PRD:171 and PRD:232-245 versus TASKS:38-40 (G3), TASKS:55 (TASK-06), TASKS:125 (TASK-51), TASKS:111 (TASK-42), TASKS:53 (TASK-04).
- **Counterexample:** The provider key never arrives (TASKS:139). TASK-08, TASK-12 and TASK-55 stay BLOCKED, and T04 live cannot be VERIFIED, so L2 and the write path are off, as the ladder says. G3 requires TASK-51, which depends on TASK-42, TASK-55, TASK-38, TASK-39 and 20 other tasks (TASKS:125), and `ci-release` fails on any skipped stage (TASKS:134 and CI_STRATEGY.md:21). TASK-06, which promotes `main`, needs TASK-04, which is BLOCKED until independent review exists. An L1-only release has no gate, no workflow path and no definition of "done". The cut line exists in the PRD and cannot be executed in the plan. The safe outcome (do not ship write) is also the outcome where no release artefact is produced.
- **Proposed edit:** Define gate G3-L1 in TASKS 2.1 with its own prerequisite task list (the L1 gate set from V3-N01 plus the tasks that produce it) and make `ci-release` accept a `level=L1` mode in which L2 and L3 stages are recorded DEFERRED with disclosure, not skipped. State in PRD 9.0 which gate each declared level maps to.
- **Acceptance test:** A `ci-release` dry run on a commit where every L2 and L3 task is NOT_STARTED, and the L1 tasks are VERIFIED, ends green in L1 mode, lists the L2 and L3 stages as DEFERRED, and fails in L2 mode.

### V3-N04 Major: oracle gaps for two Blockers and Majors from A3

- **Section:** TEST_STRATEGY T03 (TEST_STRATEGY:169-178), T01 (TEST_STRATEGY:149-157), T07, T21, T22 (TEST_STRATEGY:209-218, 349-368).
- **Counterexample:** A3-03 acceptance requires proof of "no model call on the arithmetic path". T03's oracle (TEST_STRATEGY:174) checks the discrepancy set against an expected file and checks that only the approved query ran. It never names `compute.match_records` and has no check that the Pi gateway received no arithmetic request. An implementation that asks Pi to produce the unmatched set can pass T03 if the model is right on the synthetic set. A3-07 requires a failing connection to a non-allowlisted host from the gateway and a 401 without the service token. `grep -i "egress\|401\|service token\|squid\|HS256\|audience"` over TEST_STRATEGY finds egress only in the T08 capture setup (TEST_STRATEGY:222). DEP-05 maps to T22 and DEP-06 to T07 and T21 (DEPLOYMENT.md:372-373), whose oracles do not include these checks. The `api-has-no-adapters-or-temporal` import contract (HLD:279) is covered only by T01's generic steps. The A3-01 gate (V3-N02) has no test either.
- **Proposed edit:** Add to T03 oracle: "(6) the shadow report's candidate set is produced by `compute.match_records`; the gateway request log shows no call between the reads and the comparison". Add to T07 or T22 oracle: gateway container cannot connect to any host other than the model endpoint and returns refusal, and a call without the service token returns 401. Add to T01 steps: scratch import of `relayforge.forge` from `entrypoints.api` and `entrypoints.relay` fails the contract.
- **Acceptance test:** Each of the three new oracle lines exists in TEST_STRATEGY and has an assigned CI job in section 10 (`ci-integration` or `ci-security`). A mutation that routes the arithmetic through the gateway makes T03 fail.

### V3-N05 Nit: planning-host description still frames feasibility around a Windows 7.9 GB / Docker Desktop host

- **Section:** SRD:24, SRD:249 (open issue 9), TEST_STRATEGY:547 (OI-10), SRD:130 (NFR-46 "Docker VM allocation").
- **Counterexample:** The current environment is a cloud sandbox with 8 CPU, 30 GB RAM and no container runtime. The text tells a reader that the stack may not fit in 3.9 GB of VM memory and that the owner may need to edit WSL 2 settings. Neither applies. The real constraints are that no container test can run locally, that hosted runner memory (D-A07 gives 16 GB) bounds the full-stack run, and that hosting for the demo URL is undecided. A reader cannot tell which limit governs.
- **Proposed edit:** Add one sentence to SRD hardware note (SRD:24): measurements record the host that ran them; planning-host numbers are historical. State in TEST_STRATEGY OI-10 that container tests run in GitHub Actions and local runs are limited to non-container suites (cite TASKS:16).
- **Acceptance test:** SRD:249 and TEST_STRATEGY:547 name the environment on which the SPK-08 run will be made (hosted runner with its recorded CPU and RAM).

### V3-N06 Nit: qualified "VERIFIED for ..." statuses in TASKS contradict the status definition

- **Section:** TASKS:5 versus TASKS:50, 51, 54, 62, 64-66, 69, 70, 77.
- **Counterexample:** TASKS:5 says a task is VERIFIED only when its exit workflow ran green on the exact commit and the run is linked in `status_overrides.csv`. TASK-01 and TASK-05 are "VERIFIED for checks" with review PENDING. TASK-07 is VERIFIED "as a spike" with the production server image, latency and worker-kill cases not verified. TASK-17 is VERIFIED while per-port contract suites are excluded. `status_overrides.csv` holds only IN_PROGRESS rows for requirement IDs, and `REQUIREMENTS_TRACEABILITY.md:5` reports VERIFIED 0. A reader summing statuses gets two different totals.
- **Proposed edit:** Use `IN_PROGRESS` plus an evidence link for partial results, and reserve `VERIFIED` for the full exit test. Alternatively, add a `VERIFIED_SCOPED` value with its own rule in the vocabulary.
- **Acceptance test:** `check_docs` fails when the Status cell of a task begins with `VERIFIED` and the same cell contains "not verified", "PENDING" or "not part of this result".

## Not in scope or not checked

- TRD RAM table rows for the identity provider and egress proxy (A3-05 sub-point) and TRD SPK-01 two-profile requirement (A3-04). TRD is not a target of this round.
- Code quality of any implementation path. Only existence was checked.
- The reduction for T-ids referenced in `ci-*.yml` job names. The mapping between T-ids and jobs was not traced.

## Verdict

**FAIL.**

Reasons: A3-02 (Blocker) is only partly resolved. The dated milestones, decision deadlines and task owners that D-A16 promised are absent, and four documents point to a register that does not exist (PRD:172, 245, 262, 292). A3-01 (Blocker) is partly resolved. The ladder exists and is the right shape, but its gate-test lists conflict (V3-N01), its enforcement has no input (V3-N02), and the fallback cannot pass the release gate (V3-N03). A3-04, A3-05 and A3-07 remain unresolved Majors, and V3-N01 to V3-N04 are new Majors. A3-03, which was a Blocker, is resolved in design. Its test oracle needs the V3-N04 edit.

Smallest set of edits to reach PASS: add dates, owners and the decision register to TASKS.md; derive and unify the gate lists (V3-N01, V3-N02); add the L1 release mode to G3 (V3-N03); add the three oracle lines (V3-N04); move SPK-08 step 1 ahead of TASK-16 or amend NFR-46.

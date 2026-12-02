Status: resolved (classification and documentation fixes complete; independent re-verification NOT done)

# Goldfish Annotated Review Report

**Target:** `docs/HLD.md`, `ADR.md`, `TRD.md`, `DEPLOYMENT.md`, `LLD.md`, `DATA_MODEL.md`, `API_CONTRACTS.md`, `SECURITY.md`, `PRD.md`, `FRD.md`, `SRD.md`, `TASKS.md`, `TEST_STRATEGY.md` (full file, per finding scope below)

**Reviewed commit:** `d5e55d56f1ef9c8c295530b373ab052f5860cf9b`. Upstream EGM `a05c9c7c53e92188ba2c10f8f63a59eab19a2572`.

**Reviewers:** three fresh-context Kiro `subagent_semantic_reviewer` invocations, one each: V1 (Design Critic, architecture), V2 (Design Critic, security and contracts), V3 (Zoom Out, feasibility). No session IDs were exposed by the tool. Independence: no author conversation, only persona, standard, target documents and the prior Round A report. All three verdicts: FAIL.

**Elephant:** this session (author context, applying `egm-resolve`). Authors cannot approve their own corrections. Nothing below is VERIFIED.

**Counts (one row per finding, V1-04 and A2-08 split in two):** PROPOSE FIX 29, ESCALATE 15, CONTEST 0, DECLINE 1. Total 45. V2-R08 is folded into A2-08 part b.

## Prioritized Findings & AI Suggestions

### [Issue 1] [`zoom_out (V3)`] A3-01 (residual) - Severity: Blocker
*   **Affected Scope:** PRD 9.0 and 9.1, TASKS 25-26, 133 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Release ladder exists, but gate-test lists disagree and the write-capability CI gate has no defined input (acceptance criterion 4 unmet).
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** The gate definitions are owner decisions under D-A15, which is binding. Evidence for changing them lies in the REL-P0 rows, but replacing D-A15's list changes the release scope. Split into V3-N01, V3-N02, V3-N03, each escalated.
*   ***Proposed Edit:***
    *   Location: PRD 9.0 and 9.1, TASKS 25-26, 133
    *   Change: None. See V3-N01..V3-N03.
*   **Status:** OPEN, escalated. Question: Q-V3-N01

### [Issue 2] [`zoom_out (V3)`] A3-02 (residual) - Severity: Blocker
*   **Affected Scope:** TASKS.md (no dates, no Owner column, no decision register) ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** D-A16 promised dated milestones (IST), decision deadlines and owners. TASKS.md has none, while PRD:172, 245, 262, 292 point to that register.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Dates, owners and deadlines are facts only the owner and the lead hold, and the briefing excludes TASKS.md from Elephant edits. The pointers in PRD are correct, the register is missing. Not fixed.
*   ***Proposed Edit:***
    *   Location: TASKS.md (no dates, no Owner column, no decision register)
    *   Change: None in this task. The skill adds no decision rows here.
*   **Status:** OPEN, escalated. Question: Q-A3-02

### [Issue 3] [`design_critic (V1)`] V1-01 - Severity: Major
*   **Affected Scope:** DEPLOYMENT 2 (73, 79-80), 8.4 (299), DEP-06 (373), 13 issue 3; ADR-16 Open; OI-12 ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** Production profile has no path to customer connectors or the IdP, and DEP-06 forbids the only workaround.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** The finding is valid, but both proposed fixes change the network architecture (new proxies and an ADR, or a reference-only production profile). Material architecture change, not decided by the Elephant here.
*   ***Proposed Edit:***
    *   Location: DEPLOYMENT 2 (73, 79-80), 8.4 (299), DEP-06 (373), 13 issue 3; ADR-16 Open; OI-12
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V1-01

### [Issue 4] [`design_critic (V1)`] V1-02 - Severity: Major
*   **Affected Scope:** HLD 5 and 5.1 (265, 275) ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** `layers` permits api and worker to import infrastructure, so the stated port rule is not enforced.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. The diagram and text already say api and worker reach infrastructure only through ports (D-A04), so adding a forbidden contract is a correction inside an approved decision. Code follow-up: add the same contract to backend/pyproject.toml import-linter config (the current config has no `api-and-worker-use-ports`).
*   ***Proposed Edit:***
    *   Location: HLD 5 and 5.1 (265, 275)
    *   Change: HLD contract table: add row `api-and-worker-use-ports`. TEST_STRATEGY T01 oracle (5) tests it.
*   **Status:** DOC_FIXED. Code contract still to add. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 5] [`design_critic (V1)`] V1-03 - Severity: Major
*   **Affected Scope:** HLD COMP-07, COMP-08, COMP-10, sequence 345-350; ADR-15 decision 4; DEPLOYMENT 43 ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** `rf-privacy` queue has no activity of its own if Presidio runs inside the `rf-model` activity, so ADR-15's separate-limit benefit does not hold.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Either option changes the activity split or the queue list (D-A06, D-A14). Architecture choice for the owner.
*   ***Proposed Edit:***
    *   Location: HLD COMP-07, COMP-08, COMP-10, sequence 345-350; ADR-15 decision 4; DEPLOYMENT 43
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V1-03

### [Issue 6] [`design_critic (V1)`] V1-04 - Severity: Major
*   **Affected Scope:** ADR-23 against TRD 7.1, 7.3, 7.9; DEPLOYMENT DEP-18, 11; ADR-15; TASKS:68 ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** ADR-23 (hosted runners as test laboratory) contradicts the TRD and DEPLOYMENT text about where SPK-08 runs and what decides hosting option A.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** The record-keeping defects were split out as V1-04a and fixed. The remaining question (which environment backs which hosting option, and whether ADR-23 supersedes D-A07's phase-0 order) is a scope and plan decision. Same root as A3-05.
*   ***Proposed Edit:***
    *   Location: ADR-23 against TRD 7.1, 7.3, 7.9; DEPLOYMENT DEP-18, 11; ADR-15; TASKS:68
    *   Change: None for the environment question.
*   **Status:** OPEN, escalated (mechanical part fixed as V1-04a). Question: Q-V1-04

### [Issue 7] [`design_critic (V1)`] V1-04a (split from V1-04) - Severity: Major
*   **Affected Scope:** ADR index and heading, HLD 531, TRD 138 and 546 ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** ADR-23 missing from index and cross-reference lists, TRD says new ADRs start at ADR-23, heading glued to `---`.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid and purely mechanical.
*   ***Proposed Edit:***
    *   Location: ADR index and heading, HLD 531, TRD 138 and 546
    *   Change: ADR index row added, `ADR-01..ADR-23` in HLD and TRD, TRD says ADR-24 and later, heading separated. The 1.1 GB versus 0.37 GB figure in ADR-23 is not changed: it is a dated observation (SRD:24 already says so).
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 8] [`design_critic (V2)`] A2-08 (residual) part a - Severity: Major
*   **Affected Scope:** LLD 13, STM-H-01 (303), STM-V-01 (331) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** LLD still writes `EV(...)` (a `run_events` insert) for connector health and activation events that belong to no run.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. DATA-T58 `tenant_events` already exists (approved).
*   ***Proposed Edit:***
    *   Location: LLD 13, STM-H-01 (303), STM-V-01 (331)
    *   Change: LLD side-effect shorthand adds `TEV(x)`. STM-H-01 and STM-V-01 use `TEV(...)`.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 9] [`design_critic (V2)`] A2-08 (residual) part b / V2-R08 - Severity: Major
*   **Affected Scope:** API_CONTRACTS (no API-094), API-S-02 (342); DATA_MODEL 872 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** `tenant_events` cites `GET /v1/events` (API-094), which does not exist. No permission, tenant-scoped SSE rule or negative test.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Adding the endpoint changes the provisional frozen API contract and the generated OpenAPI and frontend types (gen_openapi digests the file). Contract change for the owner. V2-R08 is the same item.
*   ***Proposed Edit:***
    *   Location: API_CONTRACTS (no API-094), API-S-02 (342); DATA_MODEL 872
    *   Change: None. API_CONTRACTS not edited.
*   **Status:** OPEN, escalated. Question: Q-A2-08b

### [Issue 10] [`design_critic (V2)`] A2-12 (residual) - Severity: Major
*   **Affected Scope:** DATA_MODEL 989 (grant matrix), DATA-ROL-04 (964) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** `rf_worker` held S, I, U on all `approvals` columns, so the per-transition role test cannot hold.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. Grants are narrowed in code on PR #35 (tests/security/expectations.py: worker column list; trigger-enforced roles). Matrix text updated to match. The per-transition role test of DATA-ROL-04 is still not present, so this stays open.
*   ***Proposed Edit:***
    *   Location: DATA_MODEL 989 (grant matrix), DATA-ROL-04 (964)
    *   Change: DATA_MODEL grant matrix row `approvals` (worker column list) and DATA-IMM-01 text.
*   **Status:** PARTIAL. Doc fixed, code on PR #35 pending re-verification, DATA-ROL-04 test still missing. Fix commit: 8ff33ec

### [Issue 11] [`design_critic (V2)`] V2-N01 - Severity: Major
*   **Affected Scope:** DATA_MODEL DATA-T38, grant matrix, DATA-IMM-01; LLD STM-P-02,-03,-05 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Approval status writable by `rf_worker` and `rf_api` without database proof of a checker decision.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid, and fixed in code on PR #35 (migration 0004: `approvals_restrict`, `approvals_transition_guard`, deferred `approvals_decision_guard`; narrowed worker grants). Tests: tests/security/test_hardening_0004.py (`test_the_worker_cannot_decide_an_approval_even_with_a_decision_row`, `test_the_api_cannot_approve_without_a_decision_row`, `test_the_api_cannot_consume_an_approval`, `test_what_an_approval_is_bound_to_never_changes_after_insert`, `test_the_approval_catalog_has_the_transition_and_decision_guards`). I did not re-run these here (PR #35 is not merged into this branch) and the author cannot approve their own fix.
*   ***Proposed Edit:***
    *   Location: DATA_MODEL DATA-T38, grant matrix, DATA-IMM-01; LLD STM-P-02,-03,-05
    *   Change: DATA_MODEL DATA-IMM-01 and grant matrix describe the triggers.
*   **Status:** FIX_IN_CODE_PENDING_REVERIFICATION. Code: PR #35 b282f6a (0004 hardening), de837bb, e55ca44. Doc: 8ff33ec. Fix commit: b282f6a, de837bb, e55ca44 (PR #35); doc 8ff33ec

### [Issue 12] [`design_critic (V2)`] V2-N02 - Severity: Major
*   **Affected Scope:** DATA_MODEL DATA-T33, DATA-IMM-01; LLD DSP-03, DSP-06; SECURITY SEC-30 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Approved arguments and canonical hash are not frozen, and dispatch compares stored hashes without recomputing.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. (a) Freeze trigger `action_proposals_freeze` is in 0004 on PR #35, tests `test_an_action_proposal_cannot_be_rewritten_after_insert` and `test_an_action_proposal_still_moves_through_its_lifecycle`. (b) and (c) are documentation: SEC-30 already requires a recompute, LLD did not. Code for the recompute step is not verified by this task.
*   ***Proposed Edit:***
    *   Location: DATA_MODEL DATA-T33, DATA-IMM-01; LLD DSP-03, DSP-06; SECURITY SEC-30
    *   Change: LLD DSP-03 step (1) adds the recompute and equality requirement. DSP-06 builds the request only from the hashed payload.
*   **Status:** FIX_IN_CODE_PENDING_REVERIFICATION (freeze trigger). Dispatch recompute: doc only, code unverified. Fix commit: b282f6a, de837bb, e55ca44 (PR #35); doc 8ff33ec

### [Issue 13] [`zoom_out (V3)`] A3-04 (residual) - Severity: Major
*   **Affected Scope:** PRD 10 (232-245), TASKS:139 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Model-key dependency is explicit, but there is no owner deadline, no two-profile fallback and no 'no T04, no release' sentence.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Deadline and fallback scope belong to the owner (RESOLUTION already escalated this).
*   ***Proposed Edit:***
    *   Location: PRD 10 (232-245), TASKS:139
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-A3-04

### [Issue 14] [`zoom_out (V3)`] A3-05 (residual) - Severity: Major
*   **Affected Scope:** SRD:130 NFR-46 against TASKS:68 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** SPK-08 phase-0 run contradicts TASK-13 depending on TASK-16.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Same root as V1-04 and the task graph is TASKS.md, outside Elephant edits. Needs an owner decision on ordering or on NFR-46.
*   ***Proposed Edit:***
    *   Location: SRD:130 NFR-46 against TASKS:68
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V1-04

### [Issue 15] [`zoom_out (V3)`] A3-07 (residual) - Severity: Major
*   **Affected Scope:** TEST_STRATEGY T22, T07, T01 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Egress refusal and 401-without-token checks appear in no oracle.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid, and mechanisms are decided (ADR-16, ADR-20). Oracle lines added (same edit as V3-N04).
*   ***Proposed Edit:***
    *   Location: TEST_STRATEGY T22, T07, T01
    *   Change: TEST_STRATEGY T22 oracle (8).
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 16] [`zoom_out (V3)`] V3-N01 - Severity: Major
*   **Affected Scope:** PRD 163-165, 169, 178-197; TASKS 25-26, 133 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Three different lists define the L1/L2/write gate and omit tests the REL rows require (T05, T10, T20, T23, T26, T27, T15).
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** D-A15 fixes the lists and is binding. Replacing them with a derived set changes release gate definitions.
*   ***Proposed Edit:***
    *   Location: PRD 163-165, 169, 178-197; TASKS 25-26, 133
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V3-N01

### [Issue 17] [`zoom_out (V3)`] V3-N02 - Severity: Major
*   **Affected Scope:** PRD:170, TASKS:110 (TASK-41), 3-5 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Write-capability CI gate has no data source ('T-id VERIFIED' undefined) and TASK-41 lacks upstream dependencies.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Needs a new evidence record and a changed task graph (TASKS.md). Gate definition, owner decision.
*   ***Proposed Edit:***
    *   Location: PRD:170, TASKS:110 (TASK-41), 3-5
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V3-N02

### [Issue 18] [`zoom_out (V3)`] V3-N03 - Severity: Major
*   **Affected Scope:** PRD:171, 232-245; TASKS 38-40, 53, 55, 111, 125 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Fallback 'release L1 only' cannot pass gate G3 as defined.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Defining G3-L1 and an L1 mode of `ci-release` changes release ladder gates.
*   ***Proposed Edit:***
    *   Location: PRD:171, 232-245; TASKS 38-40, 53, 55, 111, 125
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V3-N03

### [Issue 19] [`zoom_out (V3)`] V3-N04 - Severity: Major
*   **Affected Scope:** TEST_STRATEGY T01, T03, T22 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Oracle gaps: no check that arithmetic bypasses the model, no egress or 401 check, no scratch import check for the API contract.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. The requirements (ADR-21, ADR-16, ADR-20, HLD contracts) already exist, only the oracles were missing. Suite assignment is unchanged (T03 `tests/integration`, T22 `tests/security`, T01 contracts).
*   ***Proposed Edit:***
    *   Location: TEST_STRATEGY T01, T03, T22
    *   Change: T03 oracle (6), T22 oracle (8), T01 oracle (5).
*   **Status:** DOC_FIXED. The tests themselves are not implemented. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 20] [`design_critic (V1)`] V1-05 - Severity: Nit
*   **Affected Scope:** DEPLOYMENT 41-47, 184, 190 ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** One 'Backend image' named for four services conflicts with Presidio being in the worker image only.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: DEPLOYMENT 41-47, 184, 190
    *   Change: Service rows name targets `backend-api`, `backend-relay`, `backend-worker`, `backend-migrate`, one Dockerfile, separate dependency groups.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 21] [`design_critic (V1)`] V1-06 - Severity: Nit
*   **Affected Scope:** HLD 9 (461) ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** HLD claims an API Temporal degraded signal that nobody owns.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: HLD 9 (461)
    *   Change: Replaced with outbox delivery lag in the Operations view, owned by the relay.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 22] [`design_critic (V1)`] V1-07 - Severity: Nit
*   **Affected Scope:** DEPLOYMENT 79 ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** Issuer URL and internal JWKS path not reconciled.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: DEPLOYMENT 79
    *   Change: API compares `iss` with the configured public issuer. The internal JWKS location is a separate setting.
*   **Status:** DOC_FIXED. Pending independent re-verification (T22 test with wrong `iss` still to run). Fix commit: 8ff33ec

### [Issue 23] [`design_critic (V1)`] V1-08 - Severity: Nit
*   **Affected Scope:** DEPLOYMENT 494; LLD ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** Reconcile-only switch not defined, activity-to-queue assignment open.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Defining the setting and deciding whether restored runs may apply commands is a design decision.
*   ***Proposed Edit:***
    *   Location: DEPLOYMENT 494; LLD
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V1-08

### [Issue 24] [`design_critic (V1)`] V1-09 - Severity: Nit
*   **Affected Scope:** ADR 502; DEPLOYMENT 580, 583, 587, DEP-14, DEP-21 ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** Backup encryption, worker versioning and TLS source have no ADR.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. The lower-cost option (restate the MUSTs as pending a mechanism) is not applied in this pass.
*   ***Proposed Edit:***
    *   Location: ADR 502; DEPLOYMENT 580, 583, 587, DEP-14, DEP-21
    *   Change: DEP-14 and DEP-21: add 'mechanism to be decided before the production profile is claimed' and cite the open issue.
*   **Status:** NOT APPLIED, queued

### [Issue 25] [`design_critic (V1)`] V1-10 - Severity: Nit
*   **Affected Scope:** LLD 397 (OBX-I-08), 432 (OBX-11) ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** LLD calls the periodic sweep 'the periodic reconciler'.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: LLD 397 (OBX-I-08), 432 (OBX-11)
    *   Change: Renamed to 'the periodic sweep workflow' in both rows.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 26] [`design_critic (V1)`] V1-11 - Severity: Nit
*   **Affected Scope:** TRD 136, 412-418; TASKS ([source report](V1-design-critic-architecture.md))
*   **Discrepancy Description:** SPK-08 partial box of 45 minutes is unrealistic. Dates deferred to TASKS which holds none.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Time boxes and dates are owner or lead facts.
*   ***Proposed Edit:***
    *   Location: TRD 136, 412-418; TASKS
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V1-11

### [Issue 27] [`design_critic (V2)`] A2-17 (residual) - Severity: Nit
*   **Affected Scope:** LLD 14.5 (628-636) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Sequence diagram still shows the API doing the verified update of E.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid, contradicts DATA-CAS-02.
*   ***Proposed Edit:***
    *   Location: LLD 14.5 (628-636)
    *   Change: LLD 14.5: replace the API step with 'worker refreshes E (DSP-02b)'.
*   **Status:** NOT APPLIED, queued

### [Issue 28] [`design_critic (V2)`] A2-18 (residual) - Severity: Nit
*   **Affected Scope:** DATA_MODEL 610 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Dangling reference to LLD section 3.3 (STM-Q).
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: DATA_MODEL 610
    *   Change: Lifecycle text now states the actual states and points to OBX-I-08, REC-03, REC-06.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: e8509be

### [Issue 29] [`design_critic (V2)`] A2-20 (residual) - Severity: Nit
*   **Affected Scope:** LLD STM, DSP, REC, OBX tables ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** No Tier column in LLD tables.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** DECLINE
*   ***Justification:*** Nit outside the security focus. D-A15 names FRD, SRD, DATA and API tables, not LLD. Recorded, not fixed.
*   ***Proposed Edit:***
    *   Location: LLD STM, DSP, REC, OBX tables
    *   Change: None.
*   **Status:** DECLINED

### [Issue 30] [`design_critic (V2)`] A2-28 (residual) - Severity: Nit
*   **Affected Scope:** LLD 235, 238, 636 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Decision-side lazy expiry not stated.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: LLD 235, 238, 636
    *   Change: State that reads compute `effective_status` and a decision on an expired approval commits the revocation in a separate Tx.
*   **Status:** NOT APPLIED, queued

### [Issue 31] [`design_critic (V2)`] A2-30 - Severity: Nit
*   **Affected Scope:** LLD 294-296, 730, REC-06 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** No sweep covers activation expiry, so a connector shows ACTIVE after expiry.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Adding it extends REC-06 scope.
*   ***Proposed Edit:***
    *   Location: LLD 294-296, 730, REC-06
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-A2-30

### [Issue 32] [`design_critic (V2)`] A2-36 - Severity: Nit
*   **Affected Scope:** API_CONTRACTS 753 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Open issue 4 cites a 'task' absent from the baseline.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. Editing API_CONTRACTS changes the OpenAPI source digest and needs regeneration, so batched with the API contract owner's change.
*   ***Proposed Edit:***
    *   Location: API_CONTRACTS 753
    *   Change: Reword open issue 4 to cite API-G-03.
*   **Status:** NOT APPLIED, queued

### [Issue 33] [`design_critic (V2)`] V2-N03 - Severity: Nit
*   **Affected Scope:** DATA_MODEL 978, 436-437, 453 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** `cancel_requested_at` and `pause_requested` can be cleared.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. Needs a migration trigger (code). Not covered by 0004 as far as this task checked.
*   ***Proposed Edit:***
    *   Location: DATA_MODEL 978, 436-437, 453
    *   Change: Trigger rejecting non-null to null of `cancel_requested_at`.
*   **Status:** NOT APPLIED, code follow-up

### [Issue 34] [`design_critic (V2)`] V2-N04 - Severity: Nit
*   **Affected Scope:** DATA_MODEL 950; SECURITY SEC-95 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Cross-tenant read count wording and SEC-95 inconsistent with grants.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: DATA_MODEL 950; SECURITY SEC-95
    *   Change: DATA-RLS-04 names the view as a third path. SEC-95 rewritten to match the grant matrix.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 35] [`design_critic (V2)`] V2-N05 - Severity: Nit
*   **Affected Scope:** SECURITY TB2 (88) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** RLS limit against code inside a service role not stated.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: SECURITY TB2 (88)
    *   Change: Limit added to the TB2 row.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 36] [`design_critic (V2)`] V2-N06 - Severity: Nit
*   **Affected Scope:** SECURITY SEC-91 (326) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Gateway token has no algorithm pin, no `jti` rule, no envelope binding.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. Code already keeps a per-process replay cache and fixed HS256 (docs/reviews/STATUS.md), so the text now matches the intent.
*   ***Proposed Edit:***
    *   Location: SECURITY SEC-91 (326)
    *   Change: SEC-91: alg pinned, `jti` refused within 60 s, envelope hash and tenant claims as SHOULD.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 37] [`design_critic (V2)`] V2-N07 - Severity: Nit
*   **Affected Scope:** LLD STM-A-14, DSP-F09; DATA_MODEL 703-714 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** No release basis after a definitive failure.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** ESCALATE
*   ***Justification:*** Adds a new release basis value to a schema CHECK and changes when reservations free. Behavior change.
*   ***Proposed Edit:***
    *   Location: LLD STM-A-14, DSP-F09; DATA_MODEL 703-714
    *   Change: None.
*   **Status:** OPEN, escalated. Question: Q-V2-N07

### [Issue 38] [`design_critic (V2)`] V2-N08 - Severity: Nit
*   **Affected Scope:** LLD STM-R-21 (122) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** COMPLETED transition has no `cancel_requested_at IS NULL` guard, so the CHECK fails with an activity error.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: LLD STM-R-21 (122)
    *   Change: Guard added, an accepted cancel goes through STM-R-29.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 39] [`design_critic (V2)`] V2-N09 - Severity: Nit
*   **Affected Scope:** DATA_MODEL 588-608, 232-246 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** `outbox.payload` and `response_body` have no key allowlist.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. 0004 adds `outbox_payload_shape`, which covers the outbox part. `response_body` is not checked.
*   ***Proposed Edit:***
    *   Location: DATA_MODEL 588-608, 232-246
    *   Change: DATA_MODEL: record the `outbox_payload_shape` allowlist and add a size and 'IDs only' rule for `response_body`.
*   **Status:** NOT APPLIED. Outbox part in code on PR #35, pending re-verification

### [Issue 40] [`design_critic (V2)`] V2-N10 - Severity: Nit
*   **Affected Scope:** API_CONTRACTS 171-183, 275 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** API `Run` schema lacks `control_revision`, `cancel_requested_at`.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. API_CONTRACTS edits regenerate OpenAPI and frontend types.
*   ***Proposed Edit:***
    *   Location: API_CONTRACTS 171-183, 275
    *   Change: Rename `revision` to `control_revision`, add the two fields.
*   **Status:** NOT APPLIED, queued with the API contract owner

### [Issue 41] [`design_critic (V2)`] V2-N11 - Severity: Nit
*   **Affected Scope:** LLD STM-D-03 (358) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Phantom `pending_command_count` decrement.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: LLD STM-D-03 (358)
    *   Change: Decrement removed. The `pause_requested` apply wording (STM-R-25, -27) is not changed in this pass.
*   **Status:** PARTIAL. Doc fixed for the counter. Fix commit: 8ff33ec

### [Issue 42] [`design_critic (V2)`] V2-N12 - Severity: Nit
*   **Affected Scope:** LLD DSP-02b (446) ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Check-to-send window unstated.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: LLD DSP-02b (446)
    *   Change: Window stated, `expected_resource_revision` required when `external_fencing = NONE`.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 43] [`design_critic (V2)`] V2-N13 - Severity: Nit
*   **Affected Scope:** API_CONTRACTS 645, 679, 693-695 ([source report](V2-design-critic-security-contracts.md))
*   **Discrepancy Description:** Port-level nits.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. API_CONTRACTS regeneration needed.
*   ***Proposed Edit:***
    *   Location: API_CONTRACTS 645, 679, 693-695
    *   Change: State the relay exception and align `verification_capability_id`.
*   **Status:** NOT APPLIED, queued with the API contract owner

### [Issue 44] [`zoom_out (V3)`] V3-N05 - Severity: Nit
*   **Affected Scope:** SRD 24, 249; TEST_STRATEGY 547 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Planning-host description frames feasibility around a 7.9 GB Windows host.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid.
*   ***Proposed Edit:***
    *   Location: SRD 24, 249; TEST_STRATEGY 547
    *   Change: SRD hardware note and TEST_STRATEGY OI-10 say the figures are historical, containers run on hosted runners, SPK-08 records its own host.
*   **Status:** DOC_FIXED. Pending independent re-verification. Fix commit: 8ff33ec

### [Issue 45] [`zoom_out (V3)`] V3-N06 - Severity: Nit
*   **Affected Scope:** TASKS 5, 50, 51, 54, 62, 64-66, 69, 70, 77 ([source report](V3-zoom-out-feasibility.md))
*   **Discrepancy Description:** Qualified 'VERIFIED for ...' statuses contradict the status definition.
*   **Rationale:** see the cited section of the source report, which gives the counterexample and acceptance test.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Valid. TASKS.md is outside Elephant edits in this task.
*   ***Proposed Edit:***
    *   Location: TASKS 5, 50, 51, 54, 62, 64-66, 69, 70, 77
    *   Change: Use IN_PROGRESS plus evidence for partial results, or add `VERIFIED_SCOPED`. Add a check_docs rule.
*   **Status:** NOT APPLIED, TASKS owner

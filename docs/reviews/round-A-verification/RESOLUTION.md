# Round A verification resolution (Elephant)

Skill: upstream EGM `egm-resolve` (`tools/egm-up/skills/egm-resolve/SKILL.md`, revision a05c9c7c53e92188ba2c10f8f63a59eab19a2572). Artifact: [goldfish_review_report.md](goldfish_review_report.md).

## Record

| Field | Value |
|---|---|
| Reviewed commit SHA | `d5e55d56f1ef9c8c295530b373ab052f5860cf9b` |
| Reviewer identity | Three Kiro `subagent_semantic_reviewer` invocations: V1 Design Critic (architecture), V2 Design Critic (security and contracts), V3 Zoom Out (feasibility). One invocation each |
| Session identifiers | None exposed by the tool. Not recorded |
| Independence mechanism | Fresh context per reviewer, no author conversation. Inputs: persona file from the pinned upstream EGM clone, the standard, target documents, the prior Round A report |
| Scoped input files | Listed in the header table of each report: [V1](V1-design-critic-architecture.md), [V2](V2-design-critic-security-contracts.md), [V3](V3-zoom-out-feasibility.md) |
| Reviewer verdicts | V1 FAIL, V2 FAIL, V3 FAIL |
| Resolver | The Elephant (author context). Not an official review. Author-side review is not claimed as EGM review |
| Doc fix commits | `8ff33ec97e6deea3d813f272678b28bdf03171ad`, `e8509beccf486d4eee86015758fa9bc1ffc8adc7` |
| Code fix commits (not on this branch) | PR #35, branch `feat/db-rfb-hardening`: `b282f6a` (0004 hardening triggers), `de837bb`, `e55ca44` |
| Independent re-verification | NOT DONE. No finding is VERIFIED |

## Classification summary

45 rows (V1-04 split into V1-04 and V1-04a, A2-08 into parts a and b, V2-R08 folded into A2-08 part b).

| Class | Count | Of which |
|---|---|---|
| PROPOSE FIX | 29 | 20 applied (doc, two of them also fixed in code on PR #35), 9 queued and not applied (need code, API_CONTRACTS regeneration, or TASKS.md) |
| ESCALATE | 15 | Each has a question below |
| CONTEST | 0 | No checkable evidence against any finding |
| DECLINE | 1 | A2-20 |

By severity: Blocker 2 (both ESCALATE), Major 17 (PROPOSE FIX 8, ESCALATE 9), Nit 26 (PROPOSE FIX 21, ESCALATE 4, DECLINE 1). Majors in PROPOSE FIX: V1-02, V1-04a, A2-08a, A2-12, V2-N01, V2-N02, A3-07, V3-N04.

## Status of the A2 Blocker and of TASK-04

* **TASK-04 is not complete.** Verification failed (three FAIL verdicts) and the corrections await independent re-verification.
* **A2 stays OPEN.** Closure needs production-equivalent T06 (TASK-56) and an independent review that passes. Neither exists.
* Nothing in this record is marked VERIFIED.

## Fixes made in code (pending re-verification)

| Finding | Mechanism on PR #35 | Tests (not re-run on this branch, PR #35 is not merged here) | Status |
|---|---|---|---|
| V2-N01 | `approvals_restrict`, `approvals_transition_guard`, deferred `approvals_decision_guard` in `backend/migrations/sql/0004_hardening.sql`. Worker grant narrowed in `tests/security/expectations.py` | `tests/security/test_hardening_0004.py`: `test_each_legal_approval_move_succeeds_as_the_named_role_with_its_decision_row`, `test_the_worker_cannot_decide_an_approval_even_with_a_decision_row`, `test_the_api_cannot_consume_an_approval`, `test_the_api_cannot_approve_without_a_decision_row`, `test_what_an_approval_is_bound_to_never_changes_after_insert`, `test_the_approval_catalog_has_the_transition_and_decision_guards` | FIX_IN_CODE_PENDING_REVERIFICATION |
| V2-N02 | `action_proposals_freeze` in 0004. Dispatch-time recompute is documented in LLD DSP-03 and DSP-06 only. Code for it is not checked here | `test_an_action_proposal_cannot_be_rewritten_after_insert`, `test_an_action_proposal_still_moves_through_its_lifecycle` | FIX_IN_CODE_PENDING_REVERIFICATION for the freeze. The recompute is unverified |

The authors of those fixes cannot approve them. A fresh reviewer must re-check them (see the "Round A verification re-review" row in [REVIEWS.md](../REVIEWS.md)).

## Documentation fixes applied

Commit `8ff33ec` unless noted. Each edit cites the finding ID in its text or in the commit.

| Finding | File and change |
|---|---|
| V1-02 | HLD contract table: `api-and-worker-use-ports`. The import-linter config in `backend/pyproject.toml` still lacks it (code follow-up) |
| V1-04a | ADR index row for ADR-23, heading separator, `ADR-01..ADR-23` in HLD and TRD, TRD says new ADRs start at ADR-24 |
| V1-05 | DEPLOYMENT: image targets `backend-api`, `backend-relay`, `backend-worker`, `backend-migrate` |
| V1-06 | HLD section 9: Temporal outage signal is outbox lag |
| V1-07 | DEPLOYMENT: public issuer string versus internal JWKS location |
| V1-10 | LLD OBX-I-08, OBX-11 wording |
| A2-08 part a | LLD `TEV(...)` shorthand, STM-H-01, STM-V-01 |
| A2-12 | DATA_MODEL grant matrix for `approvals`, DATA-IMM-01 |
| V2-N01, V2-N02 | DATA_MODEL DATA-IMM-01 (trigger description), LLD DSP-03, DSP-06 |
| V2-N04 | DATA_MODEL DATA-RLS-04, SECURITY SEC-95 |
| V2-N05 | SECURITY TB2 row (RLS limit) |
| V2-N06 | SECURITY SEC-91 |
| V2-N08 | LLD STM-R-21 |
| V2-N11 | LLD STM-D-03 (counter only) |
| V2-N12 | LLD DSP-02b |
| A3-07, V3-N04 | TEST_STRATEGY T01 oracle (5), T03 oracle (6), T22 oracle (8). The tests are not implemented |
| V3-N05 | SRD hardware note, TEST_STRATEGY OI-10 |
| A2-18 (`e8509be`) | DATA_MODEL DATA-T32 lifecycle text |

`docs/REQUIREMENTS_TRACEABILITY.md` was regenerated by `gen_traceability.py`. API_CONTRACTS.md was not edited, so contracts and the frontend schema did not change.

## Queued PROPOSE FIX (not applied)

V1-09, A2-17, A2-28, A2-36, V2-N03, V2-N09 (response_body part), V2-N10, V2-N13 and V3-N06. Reasons: they need a migration (V2-N03, V2-N09), regeneration of the OpenAPI contract and frontend types (A2-36, V2-N10, V2-N13), a TASKS.md edit outside this task (V3-N06), or a wording pass queued for the next doc batch (V1-09, A2-17, A2-28).

## ESCALATE: questions for the owner

Each question needs a decision. The Elephant did not decide any of them.

* **Q-V1-01 (V1-01).** For the `production` profile, how does `worker` reach customer connector hosts and `api` reach the IdP JWKS host without joining a non-internal network? Option (a): add allowlisting proxies (`connector-proxy`, `idp-proxy` or one shared proxy), each the only member of its own non-internal network, record it as a new ADR (ADR-24), and reword DEP-06 to "no component except an allowlisting proxy". Option (b): declare the production profile reference-only, make no connector or IdP connectivity claim, and remove the `WK --> ES` and `API -.-> IDP` edges from DEPLOYMENT 8.4. Which one?
* **Q-V1-03 (V1-03).** An activity runs on exactly one task queue, so Presidio inside `plan_next_step` (on `rf-model`) leaves `rf-privacy` unused. Option (a): split `plan_next_step` into `build_context` on `rf-privacy` and `call_model` on `rf-model`, sequenced by the workflow, with COMP-08 still owning plan revisions. Option (b): remove `rf-privacy` and bound Presidio with an in-process semaphore inside the `rf-model` activity. Which one?
* **Q-V1-04 (V1-04, A3-05).** Which environment runs each SPK-08 measurement: the hosted runner for stack footprint and the owner's host for hosting option A? Is option A not selectable without its own host measurement? Does ADR-23 supersede D-A07's phase-0 order, or does TASK-13 (SPK-08) move ahead of TASK-16 as NFR-46 requires?
* **Q-V1-08 (V1-08).** What is the name of the worker setting that lists enabled task queues, which activities run on `rf-workflow`, and may restored run workflows apply commands in reconcile-only mode (DEP-RB-03)?
* **Q-V1-11 (V1-11).** What are the latest finish times in IST for each spike, the provider-key decision date, and the scope or time box for the SPK-08 partial run (nine-service skeleton in 45 minutes, or only `postgres`, `temporal`, `worker`, `gateway`)?
* **Q-A3-02 (A3-02).** Provide for TASKS.md: milestone dates in IST ending no later than 4 Dec 22:00 IST, an owner for every task, and the decision register (approver and deadline for each open decision). Who writes it?
* **Q-A3-04 (A3-04).** By what date must the provider key decision be made, and do you accept "no T04, no release" with the L1-only fallback written into PRD section 10?
* **Q-V3-N01 (A3-01, V3-N01).** D-A15's gate lists omit tests that REL-P0 rows require (T05, T10, T20, T23, T26, T27 for L1, T05, T10, T15 for the write rule). Do you replace the hand-written lists in PRD 9.0, TASKS and the write rule with a list derived from REL-P0 rows (Class SAFETY-GATE, Tier), so the write rule equals the full L2 gate?
* **Q-V3-N02 (A3-01, V3-N02).** Do you approve a test-status record under `docs/evidence/` (T01..T28, status, run link, commit SHA), the definition "a T-id is VERIFIED when every job mapped to it in TEST_STRATEGY section 10 is green on the same commit", and extra dependencies or a record-based check for TASK-41?
* **Q-V3-N03 (V3-N03).** Do you approve a gate G3-L1 with its own prerequisite tasks and an L1 mode of `ci-release` in which L2 and L3 stages are recorded DEFERRED with disclosure, mapped to declared levels in PRD 9.0?
* **Q-A2-08b (A2-08 part b, V2-R08).** Do you approve adding `GET /v1/events` (API-094), a tenant-scoped SSE stream with its own permission, SEC-16 membership rechecks and T06 and T20 negative tests? This changes the provisional frozen contract, the generated OpenAPI and the frontend schema. Which permission name?
* **Q-V2-N07 (V2-N07).** After a definitive failure with no effect, should STM-A-14 release the reservation with a new basis `DEFINITIVE_FAILURE_NO_EFFECT` (CHECK change in DATA_MODEL and a migration), or should release stay on the lease sweep?
* **Q-A2-30 (A2-30).** Should the REC-06 sweep also expire activations and connector ACTIVE state (STM-C-08, STM-V-04), or is displayed state computed at read time?

A1-14 and A1-15 (CONTESTED_BY_DECISION in V1) and the 20 RESOLVED prior findings per reviewer need no action.

## Checks run

`check_docs.py` 0 findings. `gen_traceability.py --check` up to date after regeneration. `check_traceability.py` ok. `sync_kiro_specs.py --check` 57 tasks in sync. `gen_openapi.py --check` contracts match. See the final commit for `tests/ci` and gitleaks results.

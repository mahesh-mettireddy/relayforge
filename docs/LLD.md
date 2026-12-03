# RelayForge Low-Level Design: state machines, dispatch, outbox and recovery

Status: design baseline for review. Nothing in this document has been built or tested.
Source of truth: [handoff/RelayForge_Kiro_Handoff.md](handoff/RelayForge_Kiro_Handoff.md) (cited as H§n).
Map and shared invariants: [README.md](README.md) (INV-01..INV-20).
Owned ID prefixes: `STM` (state machines), `DSP` (dispatch), `OBX` (outbox, command inbox), `REC` (reconciliation, restart recovery, Temporal workflow rules).
Persistence names (tables, columns) are defined in [DATA_MODEL.md](DATA_MODEL.md). The Executed by column of each transition table names the database role that performs the transition, and DATA_MODEL section 7 derives its grant matrix from it (A2-12). Event type names and error codes are defined in [API_CONTRACTS.md](API_CONTRACTS.md).

Conventions used here:

- Keywords MUST, SHOULD and LATER follow H§0.
- "Tx" means one PostgreSQL transaction. "CAS" means a conditional update on the row `revision` column (INV-08).
- Side-effect shorthand: `EV(x)` inserts a `run_events` row of type `x`. `TEV(x)` inserts a `tenant_events` row of type `x` for events that belong to a tenant and not to a run (DATA-T58, A2-08). `AUD(x)` inserts an `audit_events` row of type `x`. `OBX(k)` inserts an `outbox` row of kind `k`. `INVAL(x)` bumps a dependency revision or epoch and makes dependents stale by the synchronous version check (H§6, H§7).
- Every transition in this document runs inside one Tx together with its `EV`, `AUD` and `OBX` side effects. A transition that fails its guard changes nothing and returns a typed error.
- Test IDs (T01..T28) are defined by H§14 and implemented in TEST_STRATEGY.md. This document only cites them.
- No holding of DB locks during model calls, network I/O or human waits (H§7 concurrency).

## 1. Scope and design decisions

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| STM-G-01 | Every status change goes through one table-driven transition function that takes (aggregate, expected from-status, event, guard inputs) and applies the matching row of the tables in this document. Statuses are never assigned by direct `UPDATE` outside that function. A database check constraint restricts each status column to its enum. | H§7 (explicit transition guards) | T05, T09, T12, T14 (property tests over generated transition sequences) | Backend |
| STM-G-02 | Each transition runs in one Tx with CAS on the aggregate revision. For `runs` the CAS counter is `control_revision` (D-A20), which changes only on status, goal revision, plan revision, budget limit, capability set or an applied command. It does not change on events. Every event advances `runs.last_event_sequence` under the run row lock without a CAS. A CAS loss returns a conflict and retries only if the caller is an idempotent activity. | H§7, INV-08 | T10, T11 | Backend |
| STM-G-03 | The same event applied twice (duplicate delivery, activity retry, worker replay) produces the same final state and no second side effect. Re-application is detected by from-status mismatch plus a recorded transition key (`aggregate_id`, `event_key`). | H§7 recovery, INV-13 | T05, T15 | Backend |
| STM-G-04 | A run reaches a terminal status only when no consequential external intent is unresolved. Unresolved means an action in INTENT_RECORDED with a claim, DISPATCHING or OUTCOME_UNKNOWN, or a resource reservation in QUARANTINED state owned by the run. | H§7 (terminal definition) | T12, T14 | Backend |
| STM-G-05 | Approval state is computed as a function of stored status, `expires_at` and the current dependency versions at the time of use. A stale projection never makes an invalid approval dispatchable. | H§7 | T09, T10 | Backend |
| STM-G-06 | Mode `shadow` and `dry_run` runs cannot reach action status INTENT_RECORDED for a write capability. The guard is evaluated in the transition function and again at credential resolution: these runs resolve only the connector `read_secret_ref` (D-A11), a physically read-only credential, so a write attempt with it is rejected by the target (A2-16). | H§8 shadow, INV-14 | T16 | Backend |
| STM-G-07 | The model never triggers a transition directly. A proposal is data. Transitions are caused by server-side events (admission, validation outcome, approval decision, adapter result, command application, timers). | H§5, INV-01 | T04, T07 | Backend |

### 1.1 Decisions made where the handoff is silent

These are design choices recorded for review. Each is repeated in "Open issues for review" with the H§ reference.

1. CREATED and QUEUED are written in the same admission Tx. CREATED is therefore visible only in the event log, not at rest (H§7 table row "CREATED | admission commit | QUEUED").
2. A `finish` proposal moves the run PLANNING to VERIFYING, because H§5 requires verifier checks for `finish` and H§7 only allows COMPLETED from VERIFYING (STM-R-04).
3. A `clarify` proposal moves the run PLANNING to PAUSING, then PAUSED with `pause_reason = CLARIFICATION_REQUESTED`. The H§7 run statuses have no "awaiting input" status (STM-R-05).
4. A pause command on a run in NEEDS_RECONCILIATION sets the flag `pause_requested` and leaves the status unchanged, so the unresolved effect is never hidden behind PAUSED (STM-R-27).
5. Approval invalidation caused by a dependency change is stored as status REVOKED with `reason_code = DEPENDENCY_CHANGED` and `actor = system`, because H§7 lists no INVALIDATED status (STM-P-07).
6. The action status list has no "dispatched, awaiting verification" status. DISPATCHING covers the claim through adapter response and verification. The receipt row carries `verification_state` to keep approved, dispatched and verified distinguishable (STM-A-11, STM-A-12).
7. Run wall-clock deadline expiry maps to EXPIRED. Exhaustion of any other budget maps to FAILED with `reason_code = BUDGET_EXHAUSTED`. H§5 says "stop explicitly" without naming the status (STM-R-09, STM-R-34).

## 2. Run state machine

Statuses (17, H§7): CREATED, QUEUED, PLANNING, VALIDATING, AWAITING_APPROVAL, EXECUTING, VERIFYING, RETRY_WAIT, PAUSING, PAUSED, CANCEL_REQUESTED, NEEDS_RECONCILIATION, COMPLETED, FAILED, DENIED, CANCELLED, EXPIRED.
Terminal: COMPLETED, FAILED, DENIED, CANCELLED, EXPIRED (subject to STM-G-04). NEEDS_RECONCILIATION is nonterminal.

```mermaid
stateDiagram-v2
  [*] --> CREATED
  CREATED --> QUEUED : admission commit
  QUEUED --> PLANNING : worker claims workflow
  PLANNING --> VALIDATING : valid proposal
  PLANNING --> PLANNING : replan response
  PLANNING --> VERIFYING : finish proposal
  PLANNING --> PAUSING : clarify response
  VALIDATING --> PLANNING : bounded repair
  VALIDATING --> DENIED : hard deny
  VALIDATING --> FAILED : repair or budget exhausted
  VALIDATING --> AWAITING_APPROVAL : approval required
  VALIDATING --> EXECUTING : policy allows and final guard
  AWAITING_APPROVAL --> EXECUTING : exact valid decision
  AWAITING_APPROVAL --> DENIED : rejected or revoked
  AWAITING_APPROVAL --> EXPIRED : approval timeout
  AWAITING_APPROVAL --> PLANNING : reject or stale and contract allows replan
  EXECUTING --> VERIFYING : adapter result available
  EXECUTING --> RETRY_WAIT : transient and safe
  EXECUTING --> NEEDS_RECONCILIATION : uncertain effect
  RETRY_WAIT --> VALIDATING : timer and fresh checks
  VERIFYING --> PLANNING : verified step and more work
  VERIFYING --> COMPLETED : all outcomes verified
  VERIFYING --> NEEDS_RECONCILIATION : discrepancy or unknown
  NEEDS_RECONCILIATION --> VERIFYING : outcome verified
  NEEDS_RECONCILIATION --> PLANNING : verified no effect
  NEEDS_RECONCILIATION --> FAILED : authorized resolution
  NEEDS_RECONCILIATION --> CANCELLED : cancel and resolved
  PLANNING --> PAUSING : pause command
  EXECUTING --> PAUSING : pause command
  PAUSING --> PAUSED : safe boundary
  PAUSING --> NEEDS_RECONCILIATION : unknown effect found
  PAUSED --> PLANNING : resume
  PAUSED --> VALIDATING : resume
  PLANNING --> CANCEL_REQUESTED : cancel command
  EXECUTING --> CANCEL_REQUESTED : cancel command
  CANCEL_REQUESTED --> CANCELLED : no pending effects
  CANCEL_REQUESTED --> NEEDS_RECONCILIATION : unresolved effect
  PLANNING --> FAILED : unrecoverable no effect
  COMPLETED --> [*]
  FAILED --> [*]
  DENIED --> [*]
  CANCELLED --> [*]
  EXPIRED --> [*]
```

The diagram draws pause, cancel and failure from a few representative states. Rows STM-R-25, STM-R-29 and STM-R-32 apply to every nonterminal status listed in their guard column.

### 2.1 Run transition table

| ID | From | Event | Guard | To | Side effects | Executed by | Tests |
|---|---|---|---|---|---|---|---|
| STM-R-01 | CREATED | `admission_committed` | Tenant, permission, quotas, mode and activation, input schema, submission key all passed in the same Tx (RF-05). | QUEUED | EV(run.created), EV(run.status_changed), AUD(run.admitted), OBX(START_RUN) with deterministic workflow ID. The run row is inserted directly as QUEUED and EV(run.created) is written before EV(run.status_changed), so CREATED exists only in the event log (A2-12, decision 1). | rf_api | T05, T11, T15 |
| STM-R-02 | QUEUED | `workflow_started` | The first activity `begin_run` runs for this run ID. Duplicate begin is a no-op (STM-G-03). | PLANNING | EV(run.status_changed). | rf_worker | T05, T15 |
| STM-R-03 | PLANNING | `proposal_valid` (kind `propose_action`) | Strict schema valid, `run_id` and `plan_revision` match, `step_id` is eligible, proposal fingerprint not a repeat over the no-progress limit, no stale dependency vector (H§6). | VALIDATING | EV(proposal.received), action row created as PROPOSED (STM-A-01), budget model-call usage settled. | rf_worker | T04, T07, T18 |
| STM-R-04 | PLANNING | `proposal_finish` | Kind `finish` valid. Verifier checks are scheduled, not assumed (H§5). | VERIFYING | EV(proposal.received), EV(run.status_changed). | rf_worker | T03, T07 |
| STM-R-05 | PLANNING | `proposal_clarify` | Kind `clarify` valid, clarification record persisted. | PAUSING | EV(proposal.received), EV(clarification.requested). Continues as STM-R-26 with `pause_reason = CLARIFICATION_REQUESTED`. | rf_worker | T14 |
| STM-R-06 | PLANNING | `proposal_replan` | Kind `replan` valid, replan count within contract limit. | PLANNING | New `plan_revisions` row, INVAL(plan) for approvals bound to the old plan revision, EV(plan.revised). | rf_worker | T10, T14 |
| STM-R-07 | VALIDATING | `proposal_repair` | Malformed or out-of-contract proposal and bounded repair attempts remain (H§5). | PLANNING | Repair attempt counted against retry and model-call budgets, EV(proposal.rejected). | rf_worker | T04, T19 |
| STM-R-08 | VALIDATING | `hard_deny` | Policy hard deny, privacy block, capability not allowed, or mode forbids write. Deny wins over allow and approval (INV-04). | DENIED | Action to DENIED (STM-A-03 or STM-A-04), AUD(action.denied) with rule IDs, EV(run.status_changed). | rf_worker | T07, T09, T16 |
| STM-R-09 | VALIDATING | `repair_exhausted` or `budget_exhausted` | Repair limit reached, or a budget kind cannot be reserved. No outstanding effect. | FAILED | EV(run.status_changed) with `reason_code` (`REPAIR_EXHAUSTED` or `BUDGET_EXHAUSTED`), AUD(run.failed). | rf_worker | T04, T19 |
| STM-R-10 | VALIDATING | `approval_required` | Action is in VALIDATED (STM-R-10b covers other action statuses). Policy outcome is approval, maker is not a candidate reviewer, material fields are reviewable (H§9). | AWAITING_APPROVAL | Action to AWAITING_APPROVAL (STM-A-05), approval row PENDING (STM-P-01), EV(approval.requested). The workflow stops holding a worker (H§7). | rf_worker | T09, T14 |
| STM-R-11 | VALIDATING | `policy_allows` | Action is in VALIDATED (STM-R-11b covers an action that is already past VALIDATED). Policy allow, no approval needed, activation effective when the contract requires it, final guard passes (INV-04). | EXECUTING | Action to AUTHORIZED (STM-A-06), EV(run.status_changed). Dispatch follows DSP-01. | rf_worker | T03, T09, T17 |
| STM-R-10b | VALIDATING | `revalidated_awaiting_approval` | Re-entry after RETRY_WAIT or resume. The action is in AWAITING_APPROVAL with an approval still PENDING or APPROVED and current (A2-09). | AWAITING_APPROVAL | No action status change and no new approval row. | rf_worker | T09, T14 |
| STM-R-11b | VALIDATING | `revalidated_existing_action` | Re-entry after RETRY_WAIT or resume. The action is in INTENT_RECORDED or AUTHORIZED and the final guard passes (A2-09). | EXECUTING | No action status change. DSP-03 follows. | rf_worker | T12, T14 |
| STM-R-12 | AWAITING_APPROVAL | `approval_decided_approve` | Approval effective status is APPROVED: hash, tenant, resource versions, dependency vector and expiry all current (STM-G-05), reviewer is not maker. | EXECUTING | Action to AUTHORIZED (STM-A-07), EV(approval.decided), EV(run.status_changed). | rf_worker | T09, T14 |
| STM-R-13 | AWAITING_APPROVAL | `approval_decided_reject` or `approval_revoked` | Decision recorded and contract disallows replan. | DENIED | Action to DENIED (STM-A-08), AUD(approval.rejected or approval.revoked), EV(run.status_changed). | rf_worker | T09 |
| STM-R-14 | AWAITING_APPROVAL | `approval_expired` | `now >= expires_at` and no decision committed. | EXPIRED | Approval to EXPIRED (STM-P-04), action to DENIED with `reason_code = APPROVAL_EXPIRED`, AUD(approval.expired). | rf_worker | T09, T14 |
| STM-R-15 | AWAITING_APPROVAL | `approval_unusable_replan` | Rejected, expired, revoked or stale approval and the contract allows replanning. | PLANNING | Action to DENIED (STM-A-08). The old proposal never dispatches. EV(plan.revised) when the next proposal arrives. | rf_worker | T09, T10 |
| STM-R-16 | EXECUTING | `adapter_result` | A receipt is recorded for the attempt (DSP-08). | VERIFYING | Receipt persisted, AUD(action.result) (INV-19), EV(attempt.finished). | rf_worker | T03, T12 |
| STM-R-17 | EXECUTING | `transient_failure` | Retryable by capability contract and no uncertain unsafe effect (known not sent, or idempotent and verifiable). Retry budget remains. | RETRY_WAIT | Action to INTENT_RECORDED (STM-A-14), attempt closed, timer with jitter, EV(attempt.finished). | rf_worker | T19 |
| STM-R-18 | EXECUTING | `uncertain_effect` | Timeout, lost response, or worker loss after claim (DSP failure windows). | NEEDS_RECONCILIATION | Action to OUTCOME_UNKNOWN (STM-A-12), reservation held and not released (DSP-12), AUD(action.unknown), EV(reconciliation.required). | rf_worker | T12, T13 |
| STM-R-19 | RETRY_WAIT | `retry_timer_fired` | Timer elapsed and fresh checks pass at the next DSP-03 step. | VALIDATING | EV(run.status_changed). | rf_worker | T19 |
| STM-R-20 | VERIFYING | `step_verified_more_work` | Independent verification confirms the step outcome and the contract has more steps. | PLANNING | Action to VERIFIED_SUCCESS or VERIFIED_NO_EFFECT, context rebuild scheduled. | rf_worker | T03, T18 |
| STM-R-21 | VERIFYING | `all_outcomes_verified` | Every required business outcome verified by the independent verifier; no unresolved effect (STM-G-04). Every required outcome has `resolution_basis = VERIFIED`. An outcome resolved by MANUAL_ATTESTATION never qualifies (D-A23). `cancel_requested_at IS NULL`: an accepted cancel sends the run through STM-R-29 instead, so the `runs` CHECK on COMPLETED never fails at commit (V2-N08). | COMPLETED | AUD(run.completed), EV(run.status_changed), terminal_at set, OBX(NOTIFY_RUN_TERMINAL) when webhooks exist (P1). | rf_worker | T03, T07 |
| STM-R-22 | VERIFYING | `verification_discrepancy` | Verifier result differs from the expected state, or verification could not be performed. | NEEDS_RECONCILIATION | Receipt `verification_state = DISCREPANCY` or `UNKNOWN`, action to OUTCOME_UNKNOWN, EV(reconciliation.required). | rf_worker | T12 |
| STM-R-23 | NEEDS_RECONCILIATION | `reconciled_verified` | Reconciliation found the effect by idempotent lookup and verification confirms it (REC-02), or an authorized attestation is recorded with `resolution_basis = MANUAL_ATTESTATION` (REC-03). | VERIFYING | Action to VERIFIED_SUCCESS or VERIFIED_NO_EFFECT, reservation released by REC-04, AUD(reconciliation.resolved). | rf_worker | T12 |
| STM-R-24 | NEEDS_RECONCILIATION | `reconciled_resolution` | If `cancel_requested_at` is set, the only targets are CANCELLED and FAILED. A MANUAL_ATTESTATION resolution never leads to COMPLETED (D-A23, A2-18). Authorized resolution: verified no effect and retry or replan allowed (to PLANNING), or definitive failure (to FAILED), or cancel pending and effects resolved (to CANCELLED). | PLANNING, FAILED or CANCELLED | Matching action status, AUD(reconciliation.resolved), EV(run.status_changed). | rf_worker | T12, T14 |
| STM-R-25 | any nonterminal except CANCEL_REQUESTED, PAUSING, PAUSED, NEEDS_RECONCILIATION | `command_pause_applied` | Command applied at a safe boundary (OBX-I-06). | PAUSING | EV(command.applied), `pause_requested = true`. No new action may enter DISPATCHING after this point (STM-X-03). | rf_worker | T14 |
| STM-R-26 | PAUSING | `safe_boundary_reached` | No action of this run in INTENT_RECORDED with claim, DISPATCHING or OUTCOME_UNKNOWN, no read in flight that must be discarded. | PAUSED | EV(run.status_changed). The workflow stops scheduling activities and waits. | rf_worker | T14 |
| STM-R-27 | NEEDS_RECONCILIATION | `command_pause_applied` | Pause command applied. | NEEDS_RECONCILIATION | `pause_requested = true`, EV(command.applied). The unresolved action stays visible. Resume clears the flag. Dispatch is already blocked (STM-X-03). | rf_worker | T14 |
| STM-R-28 | PAUSING | `unknown_effect_found` | An in-flight action ended with an uncertain effect. | NEEDS_RECONCILIATION | As STM-R-18. `pause_requested` stays true. | rf_worker | T12, T14 |
| STM-R-29 | any nonterminal | `command_cancel_applied` | Command applied. Cancel dominates pause. | CANCEL_REQUESTED | EV(command.applied). Pre-claim actions go to CANCELLED (STM-A-17). In-flight actions are left to finish or reconcile. | rf_worker | T14 |
| STM-R-30 | CANCEL_REQUESTED | `pending_effects_resolved` | No action in INTENT_RECORDED with claim, DISPATCHING or OUTCOME_UNKNOWN, and no QUARANTINED reservation owned by the run. | CANCELLED | AUD(run.cancelled), EV(run.status_changed). No rollback is implied or claimed (H§4 RF-06). | rf_worker | T14 |
| STM-R-31 | CANCEL_REQUESTED | `effect_unresolved` | An in-flight action ended with an uncertain effect, or verification is outstanding. | NEEDS_RECONCILIATION | As STM-R-18. The cancel intent is kept, so STM-R-24 can finish in CANCELLED. | rf_worker | T14 |
| STM-R-32 | any nonterminal | `unrecoverable_error` | No outstanding effect (STM-G-04). | FAILED | AUD(run.failed), EV(run.status_changed). If an effect is outstanding, STM-R-18 applies instead. | rf_worker | T19 |
| STM-R-33 | PAUSED | `resume_applied` | Authorized resume command applied and current state rechecked (membership, policy, activation, contract revision). | PLANNING or VALIDATING | PLANNING when no proposal is pending, VALIDATING when a validated proposal exists. `pause_requested = false`, EV(command.applied). | rf_worker | T14 |
| STM-R-34 | any nonterminal except CREATED | `run_deadline_elapsed` | Wall-clock budget exhausted and no outstanding effect. | EXPIRED | AUD(run.expired), EV(run.status_changed). With an outstanding effect, STM-R-18 or STM-R-31 applies and EXPIRED follows after reconciliation. | rf_worker | T19 |

### 2.2 Run projection fields

The run row carries `status`, `status_reason`, `pause_requested`, `pause_reason`, `active_step_id`, `pending_command_count`, `unresolved_effect_count`, `applied_command_seq`, `last_event_sequence` and `revision`. Parallel read steps are shown through `steps` and `action_proposals`, not through a single run phase (H§7).

## 3. Action state machine

Statuses (12, H§7): PROPOSED, VALIDATED, DENIED, AWAITING_APPROVAL, AUTHORIZED, INTENT_RECORDED, DISPATCHING, OUTCOME_UNKNOWN, VERIFIED_SUCCESS, VERIFIED_NO_EFFECT, FAILED, CANCELLED.
Terminal: DENIED, VERIFIED_SUCCESS, VERIFIED_NO_EFFECT, FAILED, CANCELLED. OUTCOME_UNKNOWN is nonterminal.
Approved, dispatched and verified are distinct: AUTHORIZED means permitted, DISPATCHING means a claim exists, receipt `verification_state` plus the VERIFIED_* statuses mean verified.

```mermaid
stateDiagram-v2
  [*] --> PROPOSED
  PROPOSED --> VALIDATED : checks pass
  PROPOSED --> DENIED : schema or hard deny
  VALIDATED --> DENIED : policy deny
  VALIDATED --> AWAITING_APPROVAL : approval required
  VALIDATED --> AUTHORIZED : policy allow
  AWAITING_APPROVAL --> AUTHORIZED : approval valid
  AWAITING_APPROVAL --> DENIED : rejected expired revoked stale
  AUTHORIZED --> INTENT_RECORDED : DSP step 1
  AUTHORIZED --> DENIED : revoked before intent
  INTENT_RECORDED --> DISPATCHING : DSP step 2 claim
  INTENT_RECORDED --> DENIED : reauthorization failed
  DISPATCHING --> INTENT_RECORDED : known not sent and retry safe
  DISPATCHING --> VERIFIED_SUCCESS : verified
  DISPATCHING --> VERIFIED_NO_EFFECT : verified no effect
  DISPATCHING --> FAILED : definitive failure
  DISPATCHING --> OUTCOME_UNKNOWN : timeout or crash window
  OUTCOME_UNKNOWN --> VERIFIED_SUCCESS : evidence found
  OUTCOME_UNKNOWN --> VERIFIED_NO_EFFECT : evidence of no effect
  OUTCOME_UNKNOWN --> FAILED : authorized resolution
  PROPOSED --> CANCELLED : cancel before claim
  VALIDATED --> CANCELLED : cancel before claim
  AWAITING_APPROVAL --> CANCELLED : cancel before claim
  AUTHORIZED --> CANCELLED : cancel before claim
  INTENT_RECORDED --> CANCELLED : cancel before claim
  DENIED --> [*]
  VERIFIED_SUCCESS --> [*]
  VERIFIED_NO_EFFECT --> [*]
  FAILED --> [*]
  CANCELLED --> [*]
```

### 3.1 Action transition table

| ID | From | Event | Guard | To | Side effects | Executed by | Tests |
|---|---|---|---|---|---|---|---|
| STM-A-01 | (none) | `proposal_persisted` | Strict schema valid. Server assigns the logical action ID, computes the canonical action hash (DATA-HSH-01) and stores `idempotency_key`. Unique logical action ID. | PROPOSED | `action_proposals` row, EV(proposal.received). | rf_worker | T04, T11 |
| STM-A-02 | PROPOSED | `validated` | Contract, capability version, argument schema, resource resolver, privacy filter, budgets reservable in principle. | VALIDATED | EV(action.status_changed). | rf_worker | T04, T08 |
| STM-A-03 | PROPOSED | `rejected_at_validation` | Schema failure, unknown capability, model-supplied server field, privacy block. | DENIED | AUD(action.denied), reason code. | rf_worker | T04, T07, T08 |
| STM-A-04 | VALIDATED | `policy_deny` | Deterministic policy evaluation returns deny (hard deny wins). | DENIED | AUD(action.denied) with rule IDs. | rf_worker | T07, T09 |
| STM-A-05 | VALIDATED | `approval_required` | Policy returns approval. | AWAITING_APPROVAL | Approval row PENDING bound to the hash and resource versions (STM-P-01). | rf_worker | T09 |
| STM-A-06 | VALIDATED | `policy_allow` | Policy allow without approval. | AUTHORIZED | EV(action.status_changed). | rf_worker | T03, T17 |
| STM-A-07 | AWAITING_APPROVAL | `approval_approved` | Approval effective status APPROVED (STM-G-05). | AUTHORIZED | EV(approval.decided). | rf_worker | T09 |
| STM-A-08 | AWAITING_APPROVAL | `approval_unusable` | Rejected, revoked, expired or stale (dependency vector or resource revision changed). | DENIED | AUD(action.denied) with `reason_code` (`APPROVAL_REJECTED`, `APPROVAL_REVOKED`, `APPROVAL_EXPIRED`, `APPROVAL_STALE`). | rf_worker | T09, T10 |
| STM-A-09 | AUTHORIZED | `intent_persist` | DSP-02. Run status is EXECUTING and `pause_requested` is false. | INTENT_RECORDED | `action_intents` row, AUD(action.intent) persisted before any claim (INV-19). | rf_worker | T12, T15 |
| STM-A-10 | AUTHORIZED | `authorization_lost` | Membership, policy, activation, approval or resource revision no longer valid before intent. | DENIED | AUD(action.denied). | rf_worker | T09, T17 |
| STM-A-11 | INTENT_RECORDED | `dispatch_claimed` | DSP-03 Tx guards all pass: dependencies reloaded, reservation acquired with generation, budget reserved, approval consumed or reused, audit persisted. | DISPATCHING | `action_attempts` row (state CLAIMED), claim fields on the intent, approval to CONSUMED (STM-P-06), EV(attempt.started). | rf_worker | T09, T12, T13 |
| STM-A-12 | DISPATCHING | `outcome_unknown` | Timeout, lost response, process loss after claim, verification discrepancy, or recovery found a claim with no receipt (DSP-F table). | OUTCOME_UNKNOWN | Attempt state UNKNOWN, reservation kept HELD, run to NEEDS_RECONCILIATION (STM-R-18), AUD(action.unknown). | rf_worker | T12, T13 |
| STM-A-13 | DISPATCHING | `verified` | Independent verifier confirms success (success) or confirms no effect. | VERIFIED_SUCCESS or VERIFIED_NO_EFFECT | Receipt `verification_state` set once, reservation released, AUD(action.result). | rf_worker | T03, T12 |
| STM-A-14 | DISPATCHING | `definitive_failure` | Adapter reports a definitive failure with a known effect status of none, or the pre-send recheck aborted before the request (DSP-05). Retry decision follows capability contract. | INTENT_RECORDED (retry) or FAILED (no retry) | Attempt state ABORTED_PRE_SEND or FAILED_DEFINITIVE. INTENT_RECORDED reuses the same logical action ID and idempotency key (INV-13). The next claim creates attempt n+1. | rf_worker | T12, T19 |
| STM-A-15 | INTENT_RECORDED | `authorization_lost_pre_claim` | DSP-03 guard fails (revocation before the authorized claim blocks, H§7). | DENIED | AUD(action.denied), no reservation or budget held. | rf_worker | T09, T17 |
| STM-A-16 | OUTCOME_UNKNOWN | `reconciled` | REC-02 found evidence (success or no effect), or REC-03 authorized resolution to FAILED. Manual attestation sets `resolution_basis = MANUAL_ATTESTATION` and is never recorded as a verified receipt. | VERIFIED_SUCCESS, VERIFIED_NO_EFFECT or FAILED | Receipt verification fields, reservation released or quarantine kept (REC-04), AUD(reconciliation.resolved). | rf_worker | T12 |
| STM-A-17 | PROPOSED, VALIDATED, AWAITING_APPROVAL, AUTHORIZED, INTENT_RECORDED | `cancel_before_claim` | Run cancel applied and no dispatch claim exists. | CANCELLED | Pending approval to REVOKED (STM-P-05), EV(action.status_changed). | rf_worker | T14 |

### 3.2 Retry reuse of an approval

A retry of the same logical action after STM-A-14 reuses the consumed approval only when the exact action hash, resource versions and dependency vector still match and the approval has not expired or been revoked (H§7). Otherwise the retry path ends with STM-A-15 (DENIED) and the run plans again, which creates a new action and a new approval request.

## 4. Approval state machine

Statuses (6, H§7): PENDING, APPROVED, REJECTED, REVOKED, EXPIRED, CONSUMED.
CONSUMED binds to one logical action, not to one transport retry.

```mermaid
stateDiagram-v2
  [*] --> PENDING
  PENDING --> APPROVED : approve decision
  PENDING --> REJECTED : reject decision
  PENDING --> EXPIRED : expiry
  PENDING --> REVOKED : revoke or dependency change
  APPROVED --> CONSUMED : DSP step 2
  APPROVED --> REVOKED : revoke or dependency change
  APPROVED --> EXPIRED : expiry
  CONSUMED --> REVOKED : revoke blocks further retry
  REJECTED --> [*]
  EXPIRED --> [*]
  REVOKED --> [*]
```

### 4.1 Approval transition table

| ID | From | Event | Guard | To | Side effects | Executed by | Tests |
|---|---|---|---|---|---|---|---|
| STM-P-01 | (none) | `approval_requested` | Action in VALIDATED, policy returned approval, reviewable fields complete. Binds `action_hash`, tenant, `bound_resources`, dependency vector hash and `expires_at`. | PENDING | `approvals` row, EV(approval.requested), AUD(approval.requested). | rf_worker | T09 |
| STM-P-02 | PENDING | `decision_approve` | Authenticated reviewer holds the approve permission for the capability and resource. Reviewer is not the maker (no self approval). `expected_revision` matches the approval `revision` (CAS). The hash in the request equals the stored hash. `now < expires_at`. Bound resource revisions and dependency vector are current. | APPROVED | `approval_decisions` row, AUD(approval.approved), EV(approval.decided), OBX(SIGNAL_APPROVAL_DECISION). Concurrent decisions yield exactly one valid transition. | rf_api | T09, T20 |
| STM-P-03 | PENDING | `decision_reject` | Same reviewer and CAS guards as STM-P-02. Reason is required. | REJECTED | `approval_decisions` row, AUD(approval.rejected), OBX(SIGNAL_APPROVAL_DECISION). | rf_api | T09 |
| STM-P-04 | PENDING, APPROVED | `expired` | `now >= expires_at`. Applied by a timer, by the reconciler, or lazily at read or decision time. | EXPIRED | AUD(approval.expired), action to DENIED when no claim exists. | rf_worker | T09, T14 |
| STM-P-05 | PENDING, APPROVED | `revoked` | Authorized revoke with reason, or action cancelled before claim. | REVOKED | `approval_decisions` row, AUD(approval.revoked), OBX(SIGNAL_APPROVAL_DECISION). | rf_api | T09 |
| STM-P-06 | APPROVED | `consumed` | DSP-03 Tx: status APPROVED, hash equals the intent hash, `consumed_logical_action_id` is null, `now < expires_at`, dependency vector current, CAS on approval `revision`. | CONSUMED | `consumed_logical_action_id`, `consumed_at`, AUD(approval.consumed). | rf_worker | T09, T12 |
| STM-P-07 | PENDING, APPROVED | `dependency_invalidated` | A bound field, resource version or dependency changed (INV-10). Applied by the synchronous version check at read, decision or dispatch time, and by the invalidation sweep (OBX-I-09). | REVOKED | `reason_code = DEPENDENCY_CHANGED`, `actor = system`, AUD(approval.invalidated), EV(approval.invalidated). | rf_worker | T09, T10, T17 |
| STM-P-08 | CONSUMED | `revoked_after_consume` | Authorized revoke, or dependency invalidation observed on a retry. | REVOKED | Blocks further retry of the same logical action. Does not stop an in-flight dispatch (H§7 dispatch boundary). AUD(approval.revoked_after_consume). | rf_worker | T09, T17 |
| STM-P-09 | CONSUMED | `reuse_for_retry` | Same logical action ID, same hash, status CONSUMED, not revoked, not expired, dependency vector current. | CONSUMED | Records the reuse in the new attempt (`approval_id`). No state change. | rf_worker | T12 |
| STM-P-10 | CONSUMED | `expired_after_consume` | `now >= expires_at` observed on a retry of the same logical action (A2-35). | EXPIRED | Blocks further retry of the same logical action. Does not stop an in-flight dispatch. AUD(approval.expired). | rf_worker | T09 |

## 5. Connector lifecycle and health

Lifecycle states (H§8): DISCONNECTED, REGISTERED, VALIDATING, VALIDATED, FAILED, SHADOW_READY, ACTIVE, REVOKED, STALE.
The lifecycle applies to a `connector_revisions` row. Reconfiguration creates a new revision that starts at REGISTERED. An active descriptor is never mutated (H§8).
Health is a separate dimension on the revision: `healthy`, `degraded`, `unavailable`, `unknown`. Health is not proof of semantic readiness and does not change the lifecycle state by itself.

```mermaid
stateDiagram-v2
  [*] --> DISCONNECTED
  DISCONNECTED --> REGISTERED : register revision
  REGISTERED --> VALIDATING : validate
  VALIDATING --> VALIDATED : all required checks pass
  VALIDATING --> FAILED : a required check fails
  FAILED --> VALIDATING : revalidate
  VALIDATED --> SHADOW_READY : read-only credentials verified
  SHADOW_READY --> ACTIVE : a current activation references it
  ACTIVE --> STALE : drift or superseded
  STALE --> VALIDATING : revalidate
  VALIDATED --> REVOKED : revoke
  SHADOW_READY --> REVOKED : revoke
  ACTIVE --> REVOKED : revoke
  STALE --> REVOKED : revoke
  ACTIVE --> SHADOW_READY : last activation revoked or expired
  REVOKED --> [*]
```

```mermaid
stateDiagram-v2
  [*] --> unknown
  unknown --> healthy : probe ok
  unknown --> unavailable : probe failed
  healthy --> degraded : probe slow or partial
  healthy --> unavailable : probe failed past threshold
  degraded --> healthy : probe ok past threshold
  degraded --> unavailable : probe failed past threshold
  unavailable --> degraded : probe partial
  unavailable --> healthy : probe ok past threshold
  healthy --> unknown : probe stale
  degraded --> unknown : probe stale
  unavailable --> unknown : probe stale
```

### 5.1 Connector lifecycle transition table

| ID | From | Event | Guard | To | Side effects | Executed by | Tests |
|---|---|---|---|---|---|---|---|
| STM-C-01 | DISCONNECTED | `revision_registered` | Descriptor schema valid, signature or configured trust verified, secret reference only (no secret value), network scope allowed. Metadata grants no permission (H§8). | REGISTERED | `connector_revisions` row, capability descriptors stored immutable, AUD(connector.revision_registered). | rf_api | T01, T21 |
| STM-C-02 | REGISTERED, FAILED, STALE | `validate_requested` | Caller holds the validate permission. Per-tenant validation admission limit not exceeded (H§9). | VALIDATING | Async validation job (API 202), AUD(connector.validation_started). | rf_api | T21 |
| STM-C-03 | VALIDATING | `validation_passed` | Report covers connectivity, authentication, schema, least privilege, timeout, invalid input, privacy filtering, side effects, receipt verification, documented limits. Report lists what was not tested. | VALIDATED | `validation_reports` row, `config_fingerprint` stored, AUD(connector.validated). | rf_worker | T03, T21 |
| STM-C-04 | VALIDATING | `validation_failed` | A required check failed or timed out. | FAILED | Report stored, AUD(connector.validation_failed). | rf_worker | T21 |
| STM-C-05 | VALIDATED | `shadow_ready` | This is the final step of the validation job (STM-C-03), not a separate request (A2-19). Read capabilities pass using `read_secret_ref` only (D-A11). A write probe with that credential is rejected by the target. No write capability is reachable from it (INV-14). | SHADOW_READY | AUD(connector.shadow_ready). | rf_worker | T16 |
| STM-C-06 | SHADOW_READY | `activation_published` | At least one `activations` row for this revision is ACTIVE and effective (STM-V-01). Activation does not replace action approval (RF-04). | ACTIVE | AUD(connector.active). The state is derived from activations and is rewritten by STM-V transitions. | rf_worker | T17 |
| STM-C-07 | ACTIVE | `drift_detected` | Config fingerprint, descriptor, deployed adapter fingerprint, or required validation evidence changed, or a newer revision superseded this one. | STALE | INVAL(connector), activations that reference this revision go STALE (STM-V-02), approvals bound to its capabilities are invalidated (STM-P-07), AUD(connector.stale). | rf_worker | T17, T21 |
| STM-C-08 | ACTIVE | `last_activation_ended` | No remaining effective activation references the revision. | SHADOW_READY | AUD(connector.deactivated). | rf_worker | T17 |
| STM-C-09 | VALIDATED, SHADOW_READY, ACTIVE, STALE | `revoked` | Authorized security administrator, reason required. | REVOKED | INVAL(connector), activations revoked (STM-V-03), AUD(connector.revoked). REVOKED is terminal for the revision. | rf_api | T17 |

### 5.2 Health transition table

| ID | From | Event | Guard | To | Side effects | Executed by | Tests |
|---|---|---|---|---|---|---|---|
| STM-H-01 | unknown | `probe_ok` | Probe succeeded within its timeout. | healthy | `connector_health` row update, TEV(connector.health_changed) for subscribed views. | rf_worker | T19 |
| STM-H-02 | unknown, healthy, degraded | `probe_failed` | Consecutive failures reach the configured threshold. | unavailable | As above, circuit breaker opens (DSP-09). A failed required health check blocks affected dispatch through the DSP-03 guard (RF-04). | rf_worker | T19 |
| STM-H-03 | healthy | `probe_partial` | Probe slow, or a non-required capability failed. | degraded | As above. | rf_worker | T19 |
| STM-H-04 | degraded, unavailable | `probe_ok` | Consecutive successes reach the configured threshold. | healthy | As above, circuit breaker half-opens then closes. | rf_worker | T19 |
| STM-H-05 | unavailable | `probe_partial` | Some probes recover. | degraded | As above. | rf_worker | T19 |
| STM-H-06 | healthy, degraded, unavailable | `probe_stale` | No probe result inside the freshness window. Unknown is not zero and not healthy. | unknown | As above. Dispatch treats `unknown` as not satisfying a required-health guard. | rf_worker | T19, T27 |

Thresholds and freshness windows are configuration values, set in DEPLOYMENT.md and SRD. This document defines no numeric defaults for them.

## 6. Activation state machine

States (README and H§12): ACTIVE, STALE, REVOKED, EXPIRED. An activation is an immutable manifest plus a lifecycle row. Activation never replaces approval and never grants unrestricted tool use (H§9, RF-04).
Effective status is computed on every read and every dispatch: stored status, `expires_at`, and the comparison of the stored manifest hash with the current dependency versions. A stale or expired activation blocks dispatch even if the stored status has not yet been updated (INV-15).

```mermaid
stateDiagram-v2
  [*] --> ACTIVE : publish with complete current evidence
  ACTIVE --> STALE : manifest dependency changed
  ACTIVE --> REVOKED : explicit revoke or policy revocation
  ACTIVE --> EXPIRED : expires_at passed
  STALE --> REVOKED : explicit revoke
  STALE --> EXPIRED : expires_at passed
  REVOKED --> [*]
  EXPIRED --> [*]
```

| ID | From | Event | Guard | To | Side effects | Executed by | Tests |
|---|---|---|---|---|---|---|---|
| STM-V-01 | (none) | `activation_published` | Authorized activator (distinct from the evaluation author). Evidence is complete and current. No critical failed or unknown checks. Required thresholds were declared before evaluation. Scope names an approved capability set only. Manifest hash computed per DATA-HSH-03. | ACTIVE | `activations` row, `dependency_versions` snapshot, AUD(activation.published), TEV(activation.changed). | rf_api | T09, T17, T23 |
| STM-V-02 | ACTIVE | `dependency_changed` | A manifest field changed: connector config fingerprint, capability version, model or prompt version or parameters, privacy or policy version, dataset, grader or report version, business invariant, runtime version, thresholds, or revocation epoch. Detected by the synchronous version check at admission and before each write, and by the invalidation sweep. | STALE | AUD(activation.stale) with the stale reason shown in the UI. Runs in flight: no new write may claim (DSP-03 guard). | rf_worker | T17 |
| STM-V-03 | ACTIVE, STALE | `revoked` | Authorized revoke with reason, or policy revocation. Bumps the revocation epoch. | REVOKED | INVAL(activation), AUD(activation.revoked). In-flight external operations may finish, no additional action dispatches, unresolved effects go to reconciliation (H§7, H§12). | rf_api | T17 |
| STM-V-04 | ACTIVE, STALE | `expired` | `now >= expires_at`. | EXPIRED | AUD(activation.expired). | rf_worker | T17 |

## 7. Command delivery state machine

A steering command is one row in `commands` plus one `outbox` row written in the same Tx as the API acknowledgement (H§5, INV-16).
States: PERSISTED (committed, acknowledged to the client), DELIVERED (the workflow service accepted the signal; this is the outbox delivery acknowledgement), APPLIED (the business transition committed and the per-run applied sequence advanced), REJECTED (resolved without effect, with a reason code).
Delivery acknowledgement is not application acknowledgement. The API and UI expose both (H§7, OBX-I-08).

```mermaid
stateDiagram-v2
  [*] --> PERSISTED : API commit
  PERSISTED --> DELIVERED : relay ack
  PERSISTED --> APPLIED : applied before late relay ack
  PERSISTED --> REJECTED : guard failed or run terminal
  DELIVERED --> APPLIED : applied at safe boundary
  DELIVERED --> REJECTED : guard failed or run terminal
  APPLIED --> [*]
  REJECTED --> [*]
```

| ID | From | Event | Guard | To | Side effects | Executed by | Tests |
|---|---|---|---|---|---|---|---|
| STM-D-01 | (none) | `command_accepted` | Authenticated actor holds the permission for the command type. `expected_control_revision` matches `runs.control_revision` (CAS, 409 or 412). The field is optional for PAUSE, CANCEL and REVOKE_CAPABILITY, which are dominating and idempotent, and is recorded when present (A2-05). The run is nonterminal. `UNIQUE (tenant_id, run_id, command_id)` holds. Per-run `command_seq` allocated under the run row lock. | PERSISTED | `commands` row, OBX(SIGNAL_COMMAND) with `{watermark: command_seq}`, EV(command.accepted), AUD(command.accepted), and for PAUSE or CANCEL the stored intent (`pause_requested`, `cancel_requested_at`) set in the same Tx. The API returns 202. | rf_api | T11, T14, T15 |
| STM-D-02 | PERSISTED | `relay_acknowledged` | The workflow service accepted the signal. A trigger allows `rf_relay` to move a command only from PERSISTED to DELIVERED (STM-X-13). | DELIVERED | `outbox.state = DELIVERED` and `commands.state = DELIVERED`, `delivered_at`. No run event, because the relay has no `run_events` grant. The UI reads the command state. | rf_relay | T06, T15 |
| STM-D-03 | PERSISTED, DELIVERED | `applied` | `apply_pending_commands` apply Tx (OBX-I-05): command not yet resolved, `command_seq = applied_command_seq + 1`, command-specific preconditions hold, transition valid for the run status. A late relay ack after this point is recorded as `delivered_at` only. | APPLIED | Run transition per section 2, `applied_command_seq = command_seq`, EV(command.applied), AUD(command.applied). The pending count is computed, not stored (DATA-GEN-15, V2-N11). | rf_worker | T14, T15 |
| STM-D-04 | PERSISTED, DELIVERED | `rejected` | Run terminal (STM-X-01), command-specific precondition failed (for example a `revise_goal` for a superseded goal revision, a `clarify` for a closed clarification, an `adjust_budget` above the authorized ceiling), or the transition is forbidden for the current status. Reason code stored. | REJECTED | `applied_command_seq = command_seq` (the sequence is resolved, not stalled), EV(command.rejected), AUD(command.rejected). No run state changes. | rf_worker | T14, T15 |

## 8. Forbidden transitions

Each row is enforced by the transition function (STM-G-01), by a database constraint or constraint trigger where stated in DATA_MODEL.md, and by at least one property or negative test.

| ID | Forbidden transition | Enforcement | Tests |
|---|---|---|---|
| STM-X-01 | Terminal run resurrection: any transition out of COMPLETED, FAILED, DENIED, CANCELLED or EXPIRED, including a late `resume`, `replan`, `revise_goal`, approval decision or recovered workflow. A late command is REJECTED with `reason_code = RUN_TERMINAL` (STM-D-04). | Transition table has no outgoing rows. Row-level trigger rejects `UPDATE` of `status` when the old status is terminal. | T05, T14, T15 |
| STM-X-02 | Dispatch from a rejected, expired or revoked approval, or from an approval bound to a different action hash. INTENT_RECORDED to DISPATCHING requires an approval row in APPROVED (first claim) or CONSUMED by this logical action (retry) when approval is required. | DSP-03 guard, `UPDATE ... WHERE status = 'APPROVED' AND action_hash = $h`. Foreign key from the intent to the approval is composite and tenant scoped. | T09 |
| STM-X-03 | PAUSED, PAUSING, CANCEL_REQUESTED or NEEDS_RECONCILIATION run dispatching a new action. A new claim requires run status EXECUTING and `pause_requested = false`. In-flight attempts may complete and be verified. | DSP-03 guard rereads the run row under lock. | T14 |
| STM-X-04 | CANCELLED run with an unresolved effect (action in INTENT_RECORDED with claim, DISPATCHING or OUTCOME_UNKNOWN, or a QUARANTINED reservation). The run goes to NEEDS_RECONCILIATION instead. | STM-G-04 check in the transition function plus a deferred constraint trigger on terminal statuses. | T12, T14 |
| STM-X-05 | PAUSED while an unresolved uncertain write would be hidden. Use STM-R-27 (flag) and STM-R-28. | STM-R-26 guard. | T14 |
| STM-X-06 | Any transition out of a terminal action status. In particular VERIFIED_SUCCESS to DISPATCHING (re-dispatch of a verified action) and FAILED to AUTHORIZED. | Transition table, trigger on `action_proposals.status`. | T12 |
| STM-X-07 | OUTCOME_UNKNOWN to INTENT_RECORDED or DISPATCHING by automatic retry. A non-idempotent write with unknown outcome never retries without manual reconciliation (INV-13). An idempotent capability may retry only through REC-02 after verified no effect. | REC-02 and REC-03 rules, capability `idempotency_support` field. | T12 |
| STM-X-08 | Approval transitions out of REJECTED, EXPIRED or REVOKED. APPROVED to PENDING. CONSUMED for a different logical action ID or hash. | Transition table, unique partial index on `consumed_logical_action_id`. | T09 |
| STM-X-09 | STALE, REVOKED or EXPIRED activation returning to ACTIVE. A new activation row with fresh evidence is the only path. | Transition table. No automatic promotion (H§12). | T17 |
| STM-X-10 | Run to COMPLETED without independent verification: PLANNING, EXECUTING or any status other than VERIFYING to COMPLETED. | Transition table. | T03, T07 |
| STM-X-11 | Connector revision to ACTIVE without passing VALIDATED and SHADOW_READY. Mutation of an ACTIVE descriptor in place. REVOKED to any state. | Transition table, immutable descriptor columns (DATA-IMM-01). | T17, T21 |
| STM-X-12 | A shadow or dry-run run claiming a write capability. | STM-G-06. | T16 |
| STM-X-13 | Command APPLIED or REJECTED returning to PERSISTED or DELIVERED. Applied sequence moving backwards. | Transition table, `CHECK` and trigger on `commands`. | T15 |
| STM-X-14 | Approval decision on a run that is terminal, or by the maker of the action. | STM-P-02 guard. | T09 |

## 9. Command handling and deduplication

Command type, state and reason values are uppercase on the wire and in storage (A2-22): PAUSE, RESUME, CANCEL, CLARIFY, REVISE_GOAL, REPLAN, REVOKE_CAPABILITY, ADJUST_BUDGET. Reason codes come from the catalogue in API_CONTRACTS section 2.3.

Applies to the eight steering commands: `pause`, `resume`, `cancel`, `clarify`, `revise_goal`, `replan`, `revoke_capability`, `adjust_budget` (H§5). The persisted business command is authoritative. The Temporal signal carries only a command ID and a bounded reference, never an untrusted payload (H§7 consistency).

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| OBX-I-01 | API acceptance. Authenticate, resolve the tenant from identity, authorize the command type and run, validate the typed body, check the `Idempotency-Key` record (same key and same request hash returns the stored response, different hash returns 409), check `expected_control_revision` (If-Match or body field, 412 or 409; optional for PAUSE, CANCEL and REVOKE_CAPABILITY). Then in one Tx: allocate `command_seq`, insert the `commands` row (PERSISTED), insert the `outbox` row, insert EV and AUD, commit. Only after commit return 202 with `command_id`, `command_seq` and state PERSISTED. | H§5 steering, H§10, INV-16 | T11, T14, T15 | Backend |
| OBX-I-02 | Durable inbox. `commands` has `UNIQUE (tenant_id, run_id, command_id)`. The server generates `command_id` on first acceptance and binds it to the idempotency record, so a client retry returns the same `command_id`. No dedupe state lives only in process memory. | H§7 consistency | T11, T15 | Data, Backend |
| OBX-I-03 | Sequence allocation. `command_seq` is a per-run monotonic integer taken from `runs.command_seq_next` under a short row lock in the acceptance Tx. The run row also holds `applied_command_seq`, the highest sequence resolved (applied or rejected). | H§7 consistency | T15 | Data, Backend |
| OBX-I-04 | Signal content and handler. The relay signals the workflow with a wake-up that carries `{tenant_id, run_id, watermark}` only (D-A19, A2-03). The signal handler sets a deterministic flag and nothing else. It starts no activity and reads no database or clock. The commands themselves stay in `commands`. | H§5, H§7 | T05, T15 | Backend |
| OBX-I-05 | Apply Tx (`apply_pending_commands(run_id)` activity). At each safe boundary (OBX-I-06) the workflow loop calls this one activity. It locks the run row (short, `FOR UPDATE`) and loads unresolved commands from `commands` in `command_seq` order, so the workflow holds no queue and Continue-As-New carries nothing. For each command: (a) APPLIED or REJECTED: skip (duplicate delivery). (b) Evaluate command-specific preconditions and the run transition (section 2). PAUSE, REPLAN and REVISE_GOAL return DEFER while any action of the run is INTENT_RECORDED with a claim or DISPATCHING, and are retried after the DSP-08 result is recorded. CANCEL sets `cancel_requested_at` at acceptance and transitions after the result (STM-R-29, STM-R-30). (c) On success perform the run transition, set the command APPLIED, set `applied_command_seq = command_seq`, apply goal-revision invalidations (OBX-I-09), write EV and AUD. (d) On guard failure set REJECTED with a reason code and still advance `applied_command_seq`. A command whose `command_seq <= applied_command_seq` and is unresolved is REJECTED with `SEQUENCE_REGRESSION` and raises an alert. | H§5, H§7, INV-16 | T14, T15 | Backend |
| OBX-I-06 | Safe boundaries. A command applies only at one of: before selecting the next step, while waiting for approval, while in RETRY_WAIT, while PAUSED, after an attempt result is recorded. A command never applies between the DSP-03 commit and the DSP-08 result record. An in-flight action may complete and is verified. After a pause, cancel or capability revoke is applied, no new write claims (STM-X-03). A status change to PAUSING or CANCEL_REQUESTED waits at the boundary until the DSP-08 result of an in-flight action is recorded (A2-03). | H§5, H§7 | T14 | Backend |
| OBX-I-07 | Late command on a terminal run. If the run is terminal when the command is applied, or when the reconciler finds it unresolved, the command is REJECTED with `reason_code = RUN_TERMINAL`. No state changes and nothing is resurrected (STM-X-01). If the workflow is already closed and cannot receive the signal, the relay treats the signal failure for a closed workflow as delivered and moot, and the reconciler resolves the command by the same rejection path without a workflow. | H§7 | T14, T15 | Backend |
| OBX-I-08 | Two acknowledgements. `commands.state` and `outbox.state` are both exposed. The UI shows PERSISTED and DELIVERED as pending and APPLIED as applied. The periodic sweep workflow lists commands that are DELIVERED for longer than a configured age without application and re-signals them (REC-06 d). | H§7 | T15, T20 | Backend |
| OBX-I-09 | Goal and plan invalidation on apply. `revise_goal` increments `runs.goal_revision` and marks plans, summaries and approvals that depend on the old goal stale through the dependency version check. `replan` creates a new `plan_revisions` row. `revoke_capability` sets the capability to revoked for this run and bumps the dependency revision so pending approvals for it are invalidated. `adjust_budget` changes limits only within the authorized ceiling and never lowers a limit below what is already reserved or consumed. The model cannot issue any of these commands. | H§5, H§7, INV-10, INV-17 | T10, T14, T17 | Backend |

Command-specific preconditions (OBX-I-05 step d):

| Command | Valid from run status | Precondition |
|---|---|---|
| pause | any nonterminal except CANCEL_REQUESTED, PAUSING, PAUSED | Idempotent no-op when already PAUSING or PAUSED (APPLIED with `no_change`). Dominated by cancel when CANCEL_REQUESTED (REJECTED `CANCEL_IN_PROGRESS`). |
| resume | PAUSED, or NEEDS_RECONCILIATION with `pause_requested` | Current membership, policy, activation and contract revision recheck passes. |
| cancel | any nonterminal | Idempotent when already CANCEL_REQUESTED. |
| clarify | PAUSED with `pause_reason = CLARIFICATION_REQUESTED`, or any nonterminal when the operator volunteers information | Bound to an open clarification ID. The answer is stored as an artifact reference and sanitized by the privacy filter before it reaches context. |
| revise_goal | any nonterminal | `expected_goal_revision` equals the current goal revision. |
| replan | PLANNING, VALIDATING, AWAITING_APPROVAL, PAUSED, RETRY_WAIT | Replan count within the contract limit. |
| revoke_capability | any nonterminal | Capability is in the run's allowed set. |
| adjust_budget | any nonterminal | New limit within the authorized ceiling and not below reserved plus consumed. |

## 10. Outbox relay (OBX)

The outbox is the only path from a database commit to Temporal. There is no transaction spanning PostgreSQL and Temporal (H§7). Delivery is at least once. Duplicates are safe because workflow start is idempotent by workflow ID and signals are deduplicated by the command inbox. This document makes no exactly-once claim.

Row kinds: `START_RUN`, `SIGNAL_COMMAND`, `SIGNAL_APPROVAL_DECISION`, `SIGNAL_INVALIDATION` (a dependency change that affects a run in flight), `SIGNAL_RECONCILIATION` (an authorized reconciliation request for an action, DATA_MODEL.md `reconciliations`).
Row states: PENDING, CLAIMED (lease held), DELIVERED. Columns are in DATA_MODEL.md (`outbox`).

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| OBX-01 | Atomic write. Every outbox row is inserted in the same Tx as the business change that needs it (run admission, command acceptance, approval decision, invalidation). A business change that needs delivery and has no outbox row is a defect. | H§7 consistency | T15 | Backend |
| OBX-02 | Claim in a short Tx. The relay selects rows with `state = PENDING`, or `state = CLAIMED` with `lease_expires_at < now()`, and `next_attempt_at <= now()`, ordered by `(next_attempt_at, ordinal)`, limited to a configured batch size, using `FOR UPDATE SKIP LOCKED`. Rows are independent: there is no head-of-line rule, so a failing row never blocks a later row of the same run, in particular a later cancel (D-A19, A2-04). It sets `state = CLAIMED`, `lease_owner` and `lease_expires_at`, increments `claim_generation` and `attempt`, then commits. No network I/O happens inside this Tx. | H§7 consistency | T15 | Backend |
| OBX-03 | Deterministic workflow ID. `workflow_id = "rf-run-" + tenant_id + "-" + run_id` with canonical lowercase hyphenated UUIDs. The value is stored in `runs.workflow_id` with `UNIQUE (tenant_id, workflow_id)`. It is derived from tenant and run only, never from request data. | H§7 | T05, T15 | Backend |
| OBX-04 | Start semantics (D-A18). The relay requests a workflow start with the stored `workflow_id`, the task queue and a bounded input of IDs. The workflow ID reuse policy is REJECT_DUPLICATE and the conflict policy is USE_EXISTING. A start that finds a running execution returns it. A start rejected because a closed execution has this ID is treated as delivered, and the relay never restarts a closed run workflow under the same ID. The relay confirms by the ID equation that the execution belongs to the same `(tenant_id, run_id)`. Post-close recovery uses a distinct workflow ID `recon:<tenant>:<id>:<n>` (REC-06 b). Exact SDK option names are fixed by SPK-02. | H§7 consistency | T05, T15 | Backend |
| OBX-05 | Signal semantics. For a signal the relay sends the command reference (OBX-I-04). If the workflow service reports that the target workflow does not exist or is closed, the relay marks the row DELIVERED with `delivery_note = WORKFLOW_ABSENT` and leaves resolution to REC-06 (orphan recovery) or OBX-I-07. | H§7 | T15 | Backend |
| OBX-06 | Delivery acknowledgement. After the workflow service accepts the request, the relay runs a short Tx: `UPDATE outbox SET state = DELIVERED, delivered_at = now() WHERE id = $id AND claim_generation = $g AND state = CLAIMED`, and moves a PERSISTED command to DELIVERED (STM-D-02). A stale relay whose `claim_generation` no longer matches changes nothing. Delivery acknowledgement does not mean the command was applied (OBX-I-08). | H§7 | T15 | Backend |
| OBX-07 | Crash windows. (a) Crash before send: the lease expires and another relay claims the row. (b) Crash after send and before ack: the row is sent again after lease expiry. The duplicate start returns the existing execution (OBX-04). The duplicate signal is absorbed by the inbox (OBX-I-05 a). Both are safe because the command ID is the dedupe key. (c) Crash after ack: nothing to do. | H§7, T15 | T15 | Backend |
| OBX-08 | Retry policy. Failed sends set `next_attempt_at = now() + backoff(attempt) + jitter`, with a configured cap. Rows are never silently dropped. A row whose `attempt` exceeds a configured alert threshold raises an operational alert and stays PENDING for operator action. An alerting row never blocks any other row. | H§7 (backoff), H§15 | T15, T19 | Backend |
| OBX-09 | Ordering. No per-run delivery ordering is promised. Correctness does not depend on it, because the applier enforces `command_seq` order (OBX-I-05) and a signal is only a wake-up. | H§7 | T15 | Backend |
| OBX-10 | Lease length. `lease_expires_at` is longer than the configured relay request timeout plus a safety margin, so a live relay does not lose its lease during a normal send. The value is deployment configuration. A relay that cannot complete a send inside its lease abandons the row. | H§7 | T15 | Backend |
| OBX-11 | Orphan recovery and unapplied commands. The periodic sweep workflow (REC-06) handles runs without a delivered start, closed workflows for nonterminal runs, expired leases and unapplied commands. | H§7 | T05, T15 | Backend |
| OBX-12 | No telemetry queue. OpenTelemetry is never used as a delivery or recovery channel. | H§7 | T22 | Backend |
| OBX-13 | Cross-tenant relay access (A2-01, D-A17). `rf_relay` reads across tenants only the `outbox` table, through the single `USING (true)` policy of DATA-RLS-04 and its column grants, and the security-barrier view `relay_command_status` (IDs and state). It has no SELECT on `runs`, `approvals`, `action_proposals`, `action_intents`, `resource_reservations`, `activations` or any other business table. `outbox.workflow_id` and `outbox.payload` are copied at insert, so the relay never reads `runs`. After claiming a row it sets the transaction-local `app.tenant_id` to the row tenant before writing the acknowledgement to `commands` or `reconciliations`, and the column grants and the STM-X-13 trigger limit that write to the PERSISTED to DELIVERED move. The reconciler is not a relay function. It runs as `rf_worker` inside Temporal activities and discovers work through `reconcile_queue` (IDs and due times only), one tenant Tx per item. Executable evidence is T06 against a real PostgreSQL (SPK-03). | H§7 persistence, H§9 | T06, T15 | Data |

## 11. Dispatch protocol (DSP)

Scope: one logical action with side effects. Reads follow the same steps with reduced guards (no approval, no write reservation), because a read can also have an unverified result. Writes in a run execute serially (H§5).

### 11.1 Rules

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| DSP-01 | Principles. No database lock is held during network I/O. Every step is repeatable after a crash because each step is keyed by the logical action ID. The claim, approval consumption, budget reservation and reservation generation commit together or not at all. A crash after the claim and before the request is indistinguishable from a sent request without independent evidence, and is treated as unknown. | H§7 dispatch | T12 | Backend |
| DSP-02 | Step 1, persist intent. Activity `record_intent(tenant_id, logical_action_id)` inserts `action_intents` with `INSERT ... ON CONFLICT (tenant_id, logical_action_id) DO NOTHING`, storing the canonical hash, payload reference, expected resource state and idempotency key. It moves the action AUTHORIZED to INTENT_RECORDED (STM-A-09) and writes AUD(action.intent). Audit persistence failure aborts the Tx and blocks the write (INV-19). The activity returns the existing row when it is already recorded. | H§7 external effects, INV-19 | T12, T22 | Backend |
| DSP-02b | Bound resource refresh (D-A22, A2-17). Before DSP-03, outside any Tx, the worker re-reads every bound resource whose descriptor declares `freshness: source_check` through its approved read capability and applies DATA-CAS-02 when the value or version changed. A changed value bumps the entity revision, which invalidates the approval (INV-10). DSP-03 then compares against the refreshed revision. The refresh and the later call are not atomic. For a target without conditional update (`external_fencing = NONE`) the source can change inside that window, so such a capability requires `expected_resource_revision` as a target precondition or the write is denied (V2-N12). A capability that supplies no version or stable value hash declares `freshness: NONE`, and policy then requires an external precondition or denies the write. | H§6, H§7 | T09, T10, T14 | Backend |
| DSP-03 | Step 2, authorization and claim Tx. One short Tx, with locks taken in the order of DSP-04. (1) Reload authorization dependencies: membership and grants, policy and privacy versions, tenant revocation epoch, activation effective status and manifest hash, contract revision, connector revision, capability descriptor, adapter fingerprint, connector health when required, current resource revision (must equal the expected revision in the action), run status EXECUTING with `pause_requested = false` and `cancel_requested_at IS NULL`, no `run_capability_revocations` row for the capability, and mode. Recompute the canonical hash from the stored `arguments`, `capability_id`, destination, `resource_key` and the refreshed bound resource revisions using `hash_version`, and require it to equal the hash on the proposal, the intent and the approval (SEC-30, V2-N02). (2) Acquire the resource reservation for `resource_key` from RELEASED only, or confirm that this action already holds it, and take its new `generation` as the fencing token (DSP-10). Lease expiry never makes a reservation acquirable (A2-10). (3) Reserve execution budget (DSP-13). (4) Consume the approval, or confirm reuse for a retry (DSP-11). (5) Insert `action_attempts` (state CLAIMED, `attempt_no` = previous + 1) and set the claim on the intent (`claim_generation`, `claim_epoch`, `claim_deadline_at`, `claimed_by`). (6) Write AUD(action.claimed). (7) Move the action to DISPATCHING. Any guard failure rolls back everything and returns a typed result. Authorization failures follow STM-A-15. Retryable conflicts (lock timeout, serialization failure, reservation held by another action) return `RETRY_LATER` and consume nothing. | H§7 dispatch, final authorization | T09, T12, T13, T17 | Backend |
| DSP-04 | Lock order. This is a global rule for every Tx that touches a run's rows, including the API decision, command acceptance and DATA-CAS-02 (A2-25). Rows are locked in this fixed order: run, action_proposals, action_intents, approvals, resource_reservations, run_budgets. The tenant epoch is read without a lock. Deadlocks are retried a bounded number of times with jitter. | H§7 concurrency | T13 | Backend |
| DSP-05 | Step 3a, pre-send recheck outside any Tx. The executor re-reads the claim and checks that the claim row still belongs to this worker and `claim_generation` matches, that the reservation generation is not superseded, that the tenant revocation epoch equals `claim_epoch` (if it changed, the full dependency vector is re-evaluated, not just compared), that the run is not cancel-requested or revoked for this capability, and that `now < claim_deadline_at`. If a check fails, the executor records the attempt as ABORTED_PRE_SEND in a short Tx (known not sent, because the decision to abort was made before the call) and the action follows STM-A-14. If the worker dies between the decision and the record, the window is DSP-F06. | H§7 dispatch | T09, T12, T17 | Backend |
| DSP-06 | Step 3b, adapter call. The executor calls the write adapter with the same logical action ID, the stored idempotency key, the expected resource revision, the fencing token when the target supports conditional update, the deadline, and credentials resolved just in time from the secret reference (INV-11). Egress is limited to the capability destination. The call is bounded by the adapter timeout. The request is built only from the payload hashed in DSP-03 step (1), with no second serialization (V2-N02). No credential is resolved before DSP-03 passes. | H§7, H§8, INV-11 | T12, T21 | Backend |
| DSP-07 | Result classification. The adapter call returns one of: `SUCCESS_REPORTED` (response says done, not yet verified), `DEFINITIVE_FAILURE` (target rejected the request and the effect is known to be none), `NOT_SENT` (failure before any byte left the process, for example circuit open), `UNKNOWN` (timeout, connection reset after send, ambiguous response). The adapter contract for the capability makes the classification and the platform records it verbatim. Anything not classifiable is UNKNOWN. | H§7 external effects | T12, T19 | Backend |
| DSP-08 | Record and verify. In one short Tx: set the attempt state, insert the `receipts` row (external reference, response digest, optional artifact), write AUD(action.result) (INV-19). Then run the independent verifier with a separately approved read capability against the expected business invariant (H§12). The verification result sets the receipt `verification_state` once and drives STM-A-13 or STM-A-12. A verifier error is UNKNOWN, never success. | H§7, H§12, INV-12, INV-19 | T03, T12 | Backend |
| DSP-09 | Resilience controls per adapter. Timeout, retry policy, circuit breaker and rate limit are applied per adapter and tenant. Model, read and write activities use separate bounded worker pools and task queues, with fair tenant quotas, admission limits, backpressure (HTTP 429 or 503 with retry advice), jitter and deadlines. The retry count is a run budget counted across attempts. | H§7 | T19, T24 | Backend |
| DSP-10 | Fencing. `resource_reservations.generation` is a bigint that increases on every acquisition. The claim stores the generation. A worker that holds a superseded claim fails DSP-05 and must not reacquire it. A HELD reservation becomes acquirable only after an explicit release by the holder or the reconciler (KNOWN_NOT_SENT, VERIFIED_SUCCESS, VERIFIED_NO_EFFECT or AUTHORIZED_RESOLUTION). Lease expiry only queues the reservation for reconciliation (REC-01). When the target supports a conditional update or version precondition, the generation and expected revision are sent as preconditions. When it does not, the capability descriptor declares `external_fencing = NONE`, the residual race with a stale worker and with outside writers is documented in the capability limits, and the operation is serialized per resource or disallowed by policy. The platform never promises prevention of outside writers. | H§7 concurrency | T13 | Backend |
| DSP-11 | Approval reuse. The first claim consumes the approval (STM-P-06). A retry of the same logical action reuses it only under STM-P-09. A different logical action never consumes it. | H§7 | T09, T12 | Backend |
| DSP-12 | Reservation hold and release. A reservation lease has an expiry, but expiry alone never releases a reservation that has an unknown effect. The reconciler releases it only after verified success or verified no effect. If no trustworthy verification exists, the reservation moves to QUARANTINED and stays there until authorized resolution (REC-04). A competing write on a QUARANTINED resource returns `RESOURCE_CONFLICT`. | H§7 | T12, T13 | Backend |
| DSP-13 | Budget reservation. Per budget kind (tokens, cost, wall time, steps, model calls, tool calls, retries, output bytes), DSP-03 and the `reserve_budget` activity run `UPDATE run_budgets SET reserved = reserved + $n WHERE reserved + consumed + $n <= limit_value`, and zero rows means the reservation is refused. There is no table CHECK on the sum (DATA-T27), so settlement can record actual usage above the limit in `overrun`. Settlement replaces reserved with actual usage. Unknown usage settles at the reserved amount with `usage_state = UNKNOWN`, never at zero. When `consumed >= limit_value` after settlement the run goes to FAILED with `BUDGET_EXHAUSTED` at the next safe boundary (STM-R-09). | H§5, H§6, INV-17 | T19 | Backend |
| DSP-14 | Revocation boundary. A revocation committed before the DSP-03 commit blocks the claim. After the commit, an in-flight call may complete and no further action starts. Unresolved effects go to reconciliation. The platform does not claim an atomic revoke across the network (H§7). | H§7 final authorization | T14, T17 | Backend |
| DSP-15 | Audit ordering. AUD(action.intent) and AUD(action.claimed) commit before any adapter call. AUD(action.result) commits after the result and before the run moves on to another write. If the post-result audit cannot be persisted, the run does not start another write and the failure is raised for recovery. | H§13, INV-19 | T22 | Backend |

### 11.2 Failure windows

Window IDs are DSP-F. "Evidence" is the persisted state a recovery activity sees. Every recovery activity starts by re-reading the action, intent, attempt and receipt rows (REC-07).

| ID | Crash or failure point | Persisted evidence at recovery | Recovery outcome | Tests |
|---|---|---|---|---|
| DSP-F01 | Before DSP-02 (action AUTHORIZED, no intent) | Action AUTHORIZED, no intent row | Activity retried. `record_intent` is idempotent. No external effect is possible. | T05, T12 |
| DSP-F02 | After DSP-02 commit, before DSP-03 | INTENT_RECORDED, no claim | Activity retried and runs DSP-03 with fresh guards. No external effect is possible. | T05, T12 |
| DSP-F03 | During DSP-03 (deadlock, serialization failure, connection loss, audit insert failure) | Nothing committed (single Tx) | Retry with jitter within the retry budget. An audit failure blocks the write (INV-19). | T12, T22 |
| DSP-F04 | After DSP-03 commit, before the worker learns of it | DISPATCHING, attempt CLAIMED, approval CONSUMED, reservation HELD | Cannot prove the request was not sent. Recovery checks for an externally idempotent lookup (REC-02). Without independent evidence the action goes to OUTCOME_UNKNOWN (STM-A-12). | T12 |
| DSP-F05 | DSP-05 recheck fails and the abort is recorded | Attempt ABORTED_PRE_SEND, no receipt | Known not sent. The action follows STM-A-14: retry with the same logical ID if still authorized, or DENIED (STM-A-15) if authorization was lost. The reservation is released only on this known-not-sent path. | T09, T17 |
| DSP-F06 | After DSP-05 passes and before the request leaves the process, or the worker dies while deciding to abort | DISPATCHING, attempt CLAIMED, no result | Indistinguishable from F04. OUTCOME_UNKNOWN unless REC-02 finds evidence. | T12 |
| DSP-F07 | During the adapter request (process killed, network cut) | Same as F06 | Same as F06. | T12, T19 |
| DSP-F08 | Adapter timeout or lost response in a live worker | The worker holds an `UNKNOWN` classification | Record attempt UNKNOWN, action OUTCOME_UNKNOWN, run NEEDS_RECONCILIATION, reservation kept HELD. | T12, T19 |
| DSP-F09 | Adapter returns a definitive failure | Attempt FAILED_DEFINITIVE | STM-A-14. Retry only if the capability contract allows it and budget remains. | T19 |
| DSP-F10 | Adapter reports success and the process dies before the receipt Tx | DISPATCHING, attempt CLAIMED, no receipt | Same as F06. The target may hold the effect. REC-02 lookup by idempotency key finds it and verification confirms it, or the action stays UNKNOWN. | T12 |
| DSP-F11 | Receipt committed, process dies before verification | Receipt with `verification_state = PENDING` | Recovery runs verification only. It never calls the write adapter again (REC-07). | T12 |
| DSP-F12 | Verification committed, process dies before the run transition or the progress signal | Action VERIFIED_*, run still EXECUTING or VERIFYING | Recovery re-reads the action and applies the run transition idempotently (STM-G-03). The verified action is never dispatched again. | T05, T12 |
| DSP-F13 | Database outage after the adapter call | Receipt not persisted | The activity keeps the result in memory only for its own retry window and retries the Tx. If the worker is lost first, the case becomes F10. The run cannot continue without a persisted receipt, so no result is lost silently. | T12, T19 |
| DSP-F14 | Stale worker attempts DSP-03 or DSP-05 after its claim was superseded | Reservation `generation` higher than the worker's | DSP-05 fails and the worker sends nothing. Where the target supports conditional update, the stale fencing token is also rejected there. | T13 |
| DSP-F15 | Reservation lease expires while the effect is unknown | Reservation HELD past `lease_expires_at`, action OUTCOME_UNKNOWN | No automatic release. The reconciler verifies, or quarantines (DSP-12, REC-04). | T12, T13 |
| DSP-F16 | Post-result audit insert fails | Receipt committed or not, audit missing | The run does not start another write. The activity retries the audit Tx and the failure is raised as an operational alert (DSP-15). Telemetry failure does not alter the outcome. | T22 |
| DSP-F17 | Temporal worker killed during any activity | Activity retried or rescheduled by Temporal on another worker | The activity is idempotent by logical action ID. The row state decides which step runs next (REC-07). | T05 |
| DSP-F18 | Adapter circuit breaker open | Attempt NOT_SENT | Known not sent. The run goes to RETRY_WAIT when retries remain (STM-R-17), otherwise FAILED. No fake success. | T19 |
| DSP-F19 | Revocation or policy change commits during the adapter call | Claim valid at DSP-03 | The in-flight call may complete (DSP-14). The result is recorded and verified. No further action starts. | T14, T17 |

## 12. Reconciliation (REC)

Reconciliation resolves unknown or discrepant effects with evidence. It never asserts success without evidence, and manual attestation is stored separately from a verified receipt (H§9 policy).

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| REC-01 | Triggers. An action in OUTCOME_UNKNOWN. A receipt with `verification_state` DISCREPANCY or UNKNOWN. A claim with no receipt after worker loss (DSP-F04, F06, F07, F10). A reservation held past its lease with an outstanding intent. A run in NEEDS_RECONCILIATION. | H§7 | T12 | Backend |
| REC-02 | Idempotent service lookup. If the capability descriptor declares `reconcile_support` of `LOOKUP_BY_IDEMPOTENCY_KEY` or `LOOKUP_BY_MARKER`, the Reconcile port looks up the effect by the intent's idempotency key or deterministic marker, reading through a separately approved read capability. Results: FOUND (then independent verification, then VERIFIED_SUCCESS); ABSENT with `absence_is_authoritative = true` declared by the capability (then VERIFIED_NO_EFFECT, after which a retry with the same logical ID and key is allowed only if the capability is retry-safe); INCONCLUSIVE (the action stays OUTCOME_UNKNOWN, is retried later with backoff, then goes to manual resolution). | H§7 external effects | T12 | Backend |
| REC-03 | Non-idempotent or no lookup. An unknown outcome on a capability that is not idempotent, or has no trustworthy lookup, is never retried automatically (INV-13). The run stays in NEEDS_RECONCILIATION. An authorized user submits `POST /v1/actions/{id}/reconcile` with the resolution (`CONFIRM_SUCCESS`, `CONFIRM_NO_EFFECT`, `MARK_FAILED`), a reason and evidence references. The command is audited. A resolution of success or no effect by attestation is stored with `resolution_basis = MANUAL_ATTESTATION` and is never shown as a verified receipt. The endpoint cannot force success without evidence input. | H§7, H§9, RF-06 | T12 | Backend |
| REC-04 | Quarantine. When no trustworthy verification exists, the reservation for the `resource_key` moves to QUARANTINED. New writes on that key return `RESOURCE_CONFLICT` and do not claim. Release requires the reconciler's verified result or an authorized resolution recorded with audit. Quarantine blocks terminal run status (STM-G-04). | H§7 | T12, T13 | Backend |
| REC-05 | Compensation. A compensating action is a new proposal with its own approval. Reconciliation never creates an implicit rollback. | H§7 | T12 | Backend |
| REC-06 | Periodic reconciliation. A Temporal Schedule starts a `ReconciliationWorkflow` that runs as `rf_worker` in bounded batches. It discovers work through `reconcile_queue` (cross-tenant IDs and due times, DATA-RLS-04) and processes each item in its own Tx after setting `app.tenant_id` from the queue row (A2-01). Jobs: (a) runs in QUEUED with no DELIVERED START_RUN row past the configured age: ensure an outbox row exists; (b) nonterminal runs whose workflow is absent or closed: start the recovery workflow `recon:<tenant>:<run_id>:<n>`, which drives the run to FAILED when no effect is unresolved or to NEEDS_RECONCILIATION otherwise, and never restarts the closed run workflow (D-A18); (c) outbox rows with expired leases; (d) commands DELIVERED but unapplied past the configured age: re-signal; (e) commands unresolved on terminal runs: reject (OBX-I-07); (f) approvals past `expires_at`: apply STM-P-04; (g) projection lag: compare `runs.last_event_sequence` to the latest `run_events.sequence` and report lag; (h) actions in OUTCOME_UNKNOWN, or claims with no receipt past the configured age: run REC-02; (i) reservations past their lease: queue for REC-02 and never release by expiry. Each job is idempotent and writes to `audit_events` only when it changes state. | H§7 | T05, T12, T15 | Backend |
| REC-07 | Restart recovery between receipt and progress signal. Every dispatch-related activity begins by loading `(action, intent, latest attempt, receipt)` by logical action ID and branches on persisted state. VERIFIED_* returns the stored result and does nothing else. A receipt with verification PENDING runs verification only. An attempt CLAIMED without a receipt runs REC-02 or marks OUTCOME_UNKNOWN. An intent without a claim runs DSP-03. The write adapter is called only from a fresh DSP-03 commit and never from a recovery path. The run transition is applied through the idempotent transition function (STM-G-03). | H§7 | T05, T12 | Backend |
| REC-08 | Invalidation propagation. A material change (entity revision, policy, privacy, connector, model, prompt, contract, membership, activation) increments the dependency revision in the same Tx. Dependents are stale by the synchronous version check at their next use. An `invalidation_log` row and OBX(SIGNAL_INVALIDATION) tell affected in-flight runs to rebuild context or revalidate (H§6). In-flight inference whose dependency vector changed is discarded on return and context is rebuilt. | H§6, H§7, INV-06, INV-10, INV-15 | T10, T17, T18 | Backend |
| REC-09 | Reconciliation visibility. The run projection exposes `unresolved_effect_count`, the list of unresolved actions with their reconciliation status, and `pause_requested`. The UI offers reconciliation actions only to authorized users and never simulates resolution. | H§4 RF-06, H§11 | T12, T27 | Backend |

## 13. Temporal workflow rules (REC-W)

Temporal is the only durable scheduler and control-flow authority (INV-02). PostgreSQL owns business state (INV-03). The workflow is a deterministic coordinator. All business logic with I/O runs in activities that call application services.

| ID | Requirement | Source | Verification | Owner role |
|---|---|---|---|---|
| REC-W-01 | Determinism. Workflow code contains no database access, no model call, no policy evaluation with I/O, no random numbers, no wall-clock reads and no connector interaction. It uses the SDK facilities for time, timers and unique IDs. Everything else is an activity. | H§7 | T05 | Backend |
| REC-W-02 | Payloads. Workflow input, signals, activity inputs and results carry opaque IDs, hashes, status codes and bounded sanitized results. They never carry raw prompts, PII, files, credentials or full results. A payload size limit is enforced and tested. Canaries are searched in captured history (T08). | H§7, INV-11 | T05, T08 | Backend |
| REC-W-03 | Loop shape. The workflow loop loads run state by activity, selects the next step, runs the planner activity, runs the validation activity, waits for the approval signal or timer when required (holding no worker), runs the DSP activities, verifies, and repeats. Each loop decision is a function of activity results. State needed after restart is read from PostgreSQL, so a replacement workflow execution (REC-06 b) can continue. | H§5, H§7 | T05 | Backend |
| REC-W-04 | Approval wait. The workflow waits on the approval decision signal and an expiry timer. The signal carries only the approval ID and revision. On wake the workflow re-reads the effective approval status from the database. A missed signal is recovered by the timer wake-up and the reconciler. | H§7 | T05, T09, T14 | Backend |
| REC-W-05 | History and Continue-As-New. History length and size limits are configured. The workflow continues as new only at a safe checkpoint: no activity in flight, no unresolved signal handler, and no command between DELIVERED and APPLIED that is not carried over. The new execution keeps the same workflow ID lineage and the same application run ID, plus references to pending command IDs and dedupe references (not payloads). Continue-As-New never changes `tenant_id` or `run_id`. | H§7 | T05 | Backend |
| REC-W-06 | Versioning. Every change that alters the sequence of workflow commands uses the workflow versioning facility chosen in SPK-02, or a new workflow type with worker drain. Incompatible definitions roll out by versioned task queues and by draining old workers. Worker builds are labeled. A deploy does not remove old code while executions that need it are open. | H§7, H§15 | T05, T25 | Backend, DevOps |
| REC-W-07 | Replay tests. CI replays captured histories from fault-injection runs against the current workflow code. A replay failure blocks merge. Histories are captured after each phase and stored under `tests/fixtures` as sanitized files. Replay against the previous release and N-1 schema support start with the first upgrade after v1.0 (A2-20). | H§7, H§14 | T05 | Backend |
| REC-W-08 | Activity cancellation. Cancelling an activity does not prove that the external request was cancelled. After a cancel the result path still records the attempt as UNKNOWN unless the adapter reports NOT_SENT (DSP-07). | H§7 | T12, T14 | Backend |
| REC-W-09 | Namespace and tenancy. A Temporal namespace is not a tenant boundary. Tenant isolation is enforced in the database and in every activity (INV-18). The activity takes `tenant_id` from the workflow input written by the relay from the `runs` row, and the database RLS context verifies it. | H§9 | T06 | Backend, Security |
| REC-W-10 | Signals as wake-ups. The signal handler sets a flag and starts no activity. The main loop calls `apply_pending_commands` at safe boundaries, and the persisted command is authoritative (OBX-I-04, OBX-I-05). | H§7 | T05, T15 | Backend |
| REC-W-11 | Bounded concurrency in the workflow. P0 runs write steps serially. Parallel read steps start only when the contract and adapters allow it and dependency checks pass. The workflow bounds the number of concurrent activities per run. | H§5 | T19 | Backend |

## 14. Sequence diagrams

### 14.1 Admission

```mermaid
sequenceDiagram
  participant B as Browser or client
  participant A as API
  participant D as PostgreSQL
  participant R as Relay
  participant T as Temporal
  participant W as Worker
  B->>A: POST /v1/runs with Idempotency-Key
  A->>A: authenticate, resolve tenant from identity, authorize
  A->>D: Tx begin, set tenant context
  A->>D: check idempotency key and request hash
  A->>D: check quota, mode, activation, schema
  A->>D: insert run CREATED then QUEUED, run_events, audit, outbox START_RUN
  D-->>A: commit
  A-->>B: 202 run_id and status link
  R->>D: claim outbox row, short Tx with lease
  R->>T: start workflow with ID from tenant and run
  T-->>R: accepted or already exists
  R->>D: mark DELIVERED, claim_generation checked
  T->>W: workflow task
  W->>D: begin_run activity, QUEUED to PLANNING
```

### 14.2 Approval pause and resume with worker restart

```mermaid
sequenceDiagram
  participant W1 as Worker 1
  participant T as Temporal
  participant D as PostgreSQL
  participant Rv as Reviewer via API
  participant W2 as Worker 2
  W1->>D: validate action, approval required
  D-->>W1: run AWAITING_APPROVAL, approval PENDING
  W1->>T: wait for decision signal or expiry timer
  Note over W1: Worker 1 killed, no worker is held during the wait
  Rv->>D: POST decision, CAS on approval revision, hash and versions checked
  D-->>Rv: 200 with approval APPROVED and outbox row
  Note over T: signal delivered by relay, history survives restart
  T->>W2: workflow task replayed on Worker 2
  W2->>D: reload effective approval status
  D-->>W2: APPROVED and dependencies current
  W2->>D: STM-R-12, action AUTHORIZED, then DSP-02 and DSP-03
```

### 14.3 Dispatch and verify

```mermaid
sequenceDiagram
  participant W as Worker
  participant D as PostgreSQL
  participant X as Write adapter
  participant S as Target system
  participant V as Verifier read adapter
  W->>D: step 1, insert intent and audit, status INTENT_RECORDED
  W->>D: step 2 Tx, reload dependencies, reservation generation, budget, consume approval, attempt CLAIMED, audit
  D-->>W: commit, status DISPATCHING
  W->>D: step 3a, recheck claim, epoch, deadline
  W->>X: dispatch with logical action ID and idempotency key
  X->>S: request with fencing or precondition when supported
  S-->>X: response
  X-->>W: SUCCESS_REPORTED
  W->>D: record attempt, receipt, audit result
  W->>V: independent read of actual state
  V-->>W: observed state
  W->>D: receipt VERIFIED_SUCCESS, action VERIFIED_SUCCESS, reservation released
```

### 14.4 Crash after dispatch

```mermaid
sequenceDiagram
  participant W1 as Worker 1
  participant D as PostgreSQL
  participant S as Target system
  participant T as Temporal
  participant W2 as Worker 2
  participant X as Reconcile port
  W1->>D: DSP-03 commit, DISPATCHING
  W1->>S: request sent
  Note over W1: Worker 1 killed before receipt
  Note over S: effect applied
  Note over T: dispatch_action heartbeat timeout, no automatic activity retry (HAR retry policy)
  T->>W2: workflow schedules recover_action (REC-07)
  W2->>D: load action, intent, attempt, receipt
  D-->>W2: DISPATCHING, attempt CLAIMED, no receipt
  W2->>D: action OUTCOME_UNKNOWN, run NEEDS_RECONCILIATION, reservation kept
  W2->>X: lookup by idempotency key through approved read capability
  X-->>W2: FOUND or INCONCLUSIVE
  alt found and verified
    W2->>D: VERIFIED_SUCCESS, release reservation
  else inconclusive and non-idempotent
    W2->>D: keep NEEDS_RECONCILIATION, quarantine, wait for manual resolution
  end
```

### 14.5 Stale approval after entity revision change

```mermaid
sequenceDiagram
  participant Rv as Reviewer
  participant A as API
  participant D as PostgreSQL
  participant W as Worker
  Note over D: entity E at revision 7, approval bound to revision 7 and amount 50000
  A->>D: verified update of E, expected revision 7 to revision 8, amount 75000
  D-->>A: committed, dependency revision advanced, invalidation_log row
  Rv->>A: POST approval decision with expected approval revision
  A->>D: check bound resources against current revisions
  D-->>A: revision 7 is not current
  A-->>Rv: 409 APPROVAL_STALE, approval REVOKED reason DEPENDENCY_CHANGED
  W->>D: later DSP-03 for the old action
  D-->>W: guard fails, action DENIED APPROVAL_STALE
  W->>D: replan with revision 8, new proposal, new approval request
```

### 14.6 Pause during in-flight action

```mermaid
sequenceDiagram
  participant U as Operator
  participant A as API
  participant D as PostgreSQL
  participant W as Worker
  participant S as Target system
  W->>S: dispatch in flight, action DISPATCHING
  U->>A: POST command pause
  A->>D: command PERSISTED with outbox row
  A-->>U: 202 pending
  Note over W: command not applied between claim and result
  S-->>W: response
  W->>D: record receipt and verify, action VERIFIED_SUCCESS
  W->>D: apply pause, run PAUSING then PAUSED
  D-->>U: command APPLIED
  Note over W: no new claim while PAUSING or PAUSED
```

### 14.7 Outbox crash and duplicate delivery

```mermaid
sequenceDiagram
  participant R1 as Relay 1
  participant D as PostgreSQL
  participant T as Temporal
  participant R2 as Relay 2
  participant W as Worker
  R1->>D: claim row, generation 1, lease
  R1->>T: signal with command ID and sequence
  T-->>R1: accepted
  Note over R1: crash before DELIVERED ack
  R2->>D: lease expired, claim row, generation 2
  R2->>T: signal again
  T->>W: two signals queued
  W->>D: apply_command, first signal applies, sequence advances
  W->>D: apply_command, second signal finds command APPLIED, returns stored outcome
  R2->>D: ack with generation 2, command stays APPLIED
```

### 14.8 Activation invalidation during a run

```mermaid
sequenceDiagram
  participant Ad as Administrator
  participant A as API
  participant D as PostgreSQL
  participant R as Relay
  participant W as Worker
  Ad->>A: change connector configuration
  A->>D: new revision REGISTERED, old revision STALE, activation STALE, epoch bumped, approvals invalidated, outbox SIGNAL_INVALIDATION
  Note over W: run is mid-step
  W->>D: DSP-03 reloads activation effective status
  D-->>W: stale, guard fails
  W->>D: action DENIED ACTIVATION_STALE, no claim, no write
  R->>W: SIGNAL_INVALIDATION via Temporal
  W->>D: revalidate run, replan or stop, event activation.invalidated
  Note over W: an attempt already in flight at invalidation time may finish and is verified
```

## 15. Test coverage map

| Area | Tests |
|---|---|
| Transition tables, forbidden transitions, property tests over sequences | T05, T09, T12, T14, T15, T17 |
| Command inbox, outbox, duplicate and late delivery | T11, T14, T15 |
| Dispatch failure windows, reconciliation, quarantine | T12, T13, T19, T22 |
| Workflow determinism, replay, worker restart | T05, T25 |
| Invalidation (entity, approval, activation) | T09, T10, T17, T18 |
| Shadow and dry-run write count | T16 |
| Tenant isolation of relay and reconciler | T06, T15 |

## Open issues for review

| # | Issue | H§ reference |
|---|---|---|
| 1 | H§7 gives no run status for a clarification wait. The design uses PAUSING and PAUSED with `pause_reason = CLARIFICATION_REQUESTED` (STM-R-05). The owner may prefer a dedicated status, which needs an ADR. | H§5 (`clarify`), H§7 statuses |
| 2 | The H§7 table lacks transitions for `finish` (STM-R-04), `replan` (STM-R-06), bounded repair (STM-R-07) and run deadline (STM-R-34). They are added here. | H§5, H§7 table |
| 3 | H§7 says CREATED is "durable" and QUEUED is "admitted". The run is inserted directly as QUEUED and both events are written in the admission Tx, so CREATED exists only in the event log (A2-12). Confirm this is acceptable. | H§7 |
| 4 | Pause on NEEDS_RECONCILIATION: H§7 says do not transition to PAUSED while an uncertain write would be hidden, and also says pause is accepted from any nonterminal state. Resolved with the `pause_requested` flag (STM-R-27). | H§7 |
| 5 | The approval status list has no INVALIDATED. Dependency invalidation is stored as REVOKED with a `reason_code` (STM-P-07). | H§7 approval statuses, INV-10 |
| 6 | The action status list has no status between "request sent" and "verified". DISPATCHING spans it and `receipts.verification_state` records the rest. | H§7 ("distinguish approved, dispatched and verified") |
| 7 | Manual attestation. H§9 says attestation is separate from a verified receipt, but H§7 has no action status for it. The design stores VERIFIED_* with `resolution_basis = MANUAL_ATTESTATION`, and a run is COMPLETED only when every required outcome has `resolution_basis = VERIFIED` (STM-R-21, D-A23). An attested outcome ends the run in FAILED or CANCELLED, or planning continues. | H§9 policy, H§7 |
| 8 | H§7 step (3) treats a crash after the claim and before the request as unknown. A `SEND_STARTED` marker written before the call would let recovery prove "not sent" when the marker is absent. Not adopted because it departs from H§7. Candidate ADR. | H§7 dispatch |
| 9 | Run deadline mapping (EXPIRED) versus other budget exhaustion (FAILED) is a design choice. H§5 only says "stop explicitly". | H§5, H§7 |
| 10 | Connector lifecycle ACTIVE overlaps activation, which H§12 scopes to a workflow and capability set, not to a connector. This document derives connector ACTIVE from activations (STM-C-06, STM-C-08). Confirm. | H§8 lifecycle, H§12 |
| 11 | Closed. D-A18 fixes the start policy: REJECT_DUPLICATE reuse with USE_EXISTING conflict, a closed run workflow is never restarted, and recovery uses a distinct `recon:` workflow ID (OBX-04, REC-06 b). SPK-02 confirms the exact SDK option names. | H§7 consistency, SPK-02 |
| 12 | Command precondition timing. H§5 says "check expected run revision". The design checks `expected_control_revision` at acceptance (optional for PAUSE, CANCEL and REVOKE_CAPABILITY, D-A20) and checks command-specific preconditions at apply, because events no longer advance the control revision. | H§5, H§7 |
| 13 | H§7 asks for a unique command ID and a "per-run applied command sequence". The design advances the sequence for REJECTED commands too, so one rejected command does not block later ones. | H§7 consistency |
| 14 | Numeric thresholds (probe failure counts, lease lengths, batch sizes, repair limits, alert thresholds, reconciler intervals) are not given in H. They are configuration values for DEPLOYMENT.md and SRD after measurement. | H§7, H§15 |
| 15 | H§7 lists tables without a resource reservation table, a budget table, an invalidation log or an idempotency key table, yet the protocol needs them. DATA_MODEL.md adds `resource_reservations`, `run_budgets`, `invalidation_log`, `idempotency_keys` and `reconciliations`. | H§7 persistence |
| 16 | Handoff contradictions found: none that block this document. Gaps are listed in rows 1, 2, 5 to 8 and 15. | n/a |

## Alternatives considered

LLD makes no choice that H or ADR.md did not already weigh, except the following, which are recorded with their trade-offs (A2-21). Decisions D-A02, D-A03, D-A18 to D-A20 are in RESOLUTION.md.

| Choice | Alternatives | Trade-off |
|---|---|---|
| Signals as wake-ups, commands read from `commands` by `apply_pending_commands` (OBX-I-04, D-A19) | Signals that carry commands, with an in-workflow queue | The queue needs Continue-As-New carry-over and a second copy of pending state. Reading from the database costs one activity per safe boundary and keeps one source of truth |
| One control revision and a separate event sequence (D-A20) | One revision counter that every event increments | A single counter makes `expected_control_revision` fail on any active run. Two counters cost one more column |
| Independent outbox rows with `command_seq` applied by the workflow (OBX-02) | Strict per-run delivery order | Head-of-line ordering lets one failing row block a later cancel. Independent rows rely on the applier for order |
| Outbox relay (D-A02) | Signal-With-Start from the API, or start after commit with a reconciler | The API would hold a Temporal client (SEC-96), or start would be lost on a crash. The relay adds one process |
| Closed workflows are not restarted, a `recon:` workflow recovers them (OBX-04) | ALLOW_DUPLICATE reuse of the run workflow ID | Restarting the run workflow risks two executions of one run history. The recon workflow is a second workflow type |
| Reservation freed only by explicit release (DSP-10) | Acquisition on lease expiry | Expiry could free a resource while a write is in flight. Explicit release can leave a resource quarantined until reconciled |

## Cross-references

- [README.md](README.md): ID ownership, INV-01..INV-20, spikes SPK-02 and SPK-03.
- [DATA_MODEL.md](DATA_MODEL.md): tables `runs`, `commands`, `outbox`, `action_proposals`, `action_intents`, `action_attempts`, `receipts`, `approvals`, `resource_reservations`, `run_budgets`, `activations`, `dependency_versions`, `run_events`, `audit_events`; DATA-RLS rules; DATA-HSH canonical hash.
- [API_CONTRACTS.md](API_CONTRACTS.md): command, approval and reconcile endpoints; event type catalogue; ERR codes used in `reason_code` fields; PORT-06, PORT-08, PORT-11 and the Reconcile port.
- AGENT_HARNESS.md (`HAR`): proposal contract, budgets, repair and no-progress limits.
- CONTEXT_ENGINE.md (`CTX`): dependency version vector, in-flight inference invalidation.
- SECURITY.md (`SEC`): policy evaluation, maker and checker, final authorization.
- EVALUATION_SPEC.md (`EVAL`): activation manifest, independent verifier.
- TEST_STRATEGY.md: tests T01..T28 cited above.
- ADR.md: ADR-02 to ADR-05 (Python modular monolith, Temporal, Run Store); candidate ADRs from open issues 1, 7 and 8.

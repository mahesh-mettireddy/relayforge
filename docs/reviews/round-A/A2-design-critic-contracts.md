# Round A, reviewer A2: Design Critic review of LLD, DATA_MODEL and API_CONTRACTS

Persona: Design Critic Goldfish (`.kiro/egm/upstream/agents/design_critic.md`), Mode: REVIEW.
Target standard: `.kiro/egm/upstream/resources/document_standards/feature-spec-standard.md`.
Baseline: `docs/handoff/RelayForge_Kiro_Handoff.md` (cited as H plus line number) and `docs/README.md`.

## Scope

I read `docs/LLD.md` (740 lines), `docs/DATA_MODEL.md` (856 lines) and `docs/API_CONTRACTS.md` (717 lines) in full, plus the baseline handoff and the README ID map. I opened `docs/AGENT_HARNESS.md` (activity table, lines 160-200 and 295-315) and `docs/ADR.md` (ADR-05, lines 125-141) only to check cross-references. The review covers state ownership between Temporal and PostgreSQL, port design, consistency of states, fields, enums, error codes and endpoints across the three documents, Temporal feasibility (start semantics, signals, Continue-As-New, versioning), PostgreSQL feasibility (RLS under pooling, composite keys, grants, constraints), and scope against the delivery deadline in H§16 and H§18. Line numbers refer to the files as they exist at review time. Nothing has been implemented, so every failure scenario describes what happens if the text is implemented as written. External sources are Temporal and PostgreSQL documentation fetched during the review and cited by URL. I did not review the other documents in `docs/` beyond the cross-reference checks named above.

## Severity counts

| Severity | Count | IDs |
|---|---|---|
| Blocker | 1 | A2-01 |
| Major | 20 | A2-02 to A2-21 |
| Nit | 16 | A2-22 to A2-37 |
| Total | 37 | |

## Blocker

### A2-01 Relay role gets cross-tenant read on eight confidential tables, which removes the RLS barrier for that role

- **Severity:** Blocker
- **Location:** DATA_MODEL.md, section 6 "Row level security", DATA-RLS-04, line 747; section 7 grant matrix, lines 773, 777, 778, 781; LLD.md section 10, OBX-13, line 429.
- **Failure scenario:** (1) The relay and the reconciler run as `rf_relay`. (2) DATA-RLS-04 grants `FOR SELECT TO rf_relay USING (true)` on `outbox`, `runs`, `commands`, `approvals`, `action_proposals`, `action_intents`, `resource_reservations` and `activations`. Permissive policies are combined with OR, so these rows are visible for every tenant whatever `app.tenant_id` holds. (3) The grant matrix gives `rf_relay` SELECT on all columns of these tables, including `runs.goal` (up to 4000 characters, CONFIDENTIAL), `action_proposals.arguments` (material arguments, up to 64 KiB, classification up to RESTRICTED) and `approvals.scope`. (4) A defect in the relay or reconciler, for example a reconciler batch query that forgets its tenant predicate, or a compromised relay process, reads or acts on every tenant's approvals and action arguments. T06 ("tenant A cannot read tenant B") cannot pass for this role, because RLS no longer filters its reads. The relay only needs `(tenant_id, run_id, id, kind, state, lease fields)` from `outbox` to find work.
- **Evidence:** DATA_MODEL line 747: "`FOR SELECT TO rf_relay USING (true)` on `outbox`, `runs`, `commands`, `approvals`, `action_proposals`, `action_intents`, `resource_reservations`, `activations`". Grant matrix line 777: actions group `rf_relay` = `S`. H line 207: "RLS for protected tables, app role not owner/bypassrls". README INV-18: "Tenant isolation holds for database rows (RLS)". A `USING (true)` SELECT policy behaves like BYPASSRLS for reads on those tables. PostgreSQL row security documentation (https://www.postgresql.org/docs/current/ddl-rowsecurity.html) states that permissive policies are combined with OR.
- **Proposed correction:** Replace DATA-RLS-04 with a single cross-tenant policy on `outbox` only: `FOR SELECT TO rf_relay USING (true)` plus column-level `GRANT SELECT (tenant_id, id, run_id, ordinal, kind, command_id, ref_id, state, attempt, next_attempt_at, lease_owner, lease_expires_at, claim_generation)`. Reconciler work discovery uses a narrow cross-tenant index table (for example `reconcile_queue (tenant_id, subject_type, subject_id, due_at)`) holding IDs only. Each processed row is then handled in its own transaction after `set_config('app.tenant_id', row.tenant_id, true)` under the standard tenant policy. Remove the `USING (true)` SELECT policies from `runs`, `commands`, `approvals`, `action_proposals`, `action_intents`, `resource_reservations` and `activations`. Update OBX-13 and REC-06 to match.
- **Acceptance test:** Executable: connected as `rf_relay` with `app.tenant_id` unset, `SELECT count(*) FROM runs`, `approvals`, `action_proposals` and `activations` each return 0, and `SELECT goal FROM runs` raises a permission error. With `app.tenant_id = A`, no row of tenant B is visible in any table except the ID-only columns of `outbox` and the queue table. Document check: DATA-RLS-04 lists exactly one table with a `USING (true)` policy.

## Major

### A2-02 Workflow start semantics in OBX-04 cannot be configured in Temporal and conflict with REC-06(b)

- **Severity:** Major
- **Location:** LLD.md section 10, OBX-04, line 420; section 12, REC-06(b), line 492; Open issues row 11, line 723.
- **Failure scenario:** (1) Relay 1 starts the workflow for run R, Temporal accepts, and relay 1 crashes before the DELIVERED acknowledgement. (2) The workflow runs to completion, so run R is COMPLETED in PostgreSQL and the workflow execution is closed. (3) After the lease expires, relay 2 sends START_RUN again. Under the default reuse policy (Allow Duplicate), Temporal starts a second execution for the completed run. `begin_run` finds a terminal run, the STM-R-02 guard fails, and the design does not say what that workflow does next. (4) If the team instead picks Reject Duplicate to get "never creates a second one", REC-06(b) ("enqueue a new start with the same workflow ID") can never restart a nonterminal run whose workflow closed. That START_RUN row then fails forever, stays PENDING under OBX-08, and blocks every later outbox row for the run (see A2-04). In both cases the duplicate check only covers closed executions inside the namespace retention period.
- **Evidence:** LLD line 420: "a second start for an ID that is running or already completed returns the existing execution and never creates a second one". LLD line 492 REC-06(b): "enqueue a new start with the same workflow ID so the workflow reloads state". Temporal documentation (https://docs.temporal.io/workflow-execution/workflowid-runid): the conflict policy "Use Existing" applies only to an open execution. For closed executions the reuse policy offers Allow Duplicate (the default, starts a new execution), Allow Duplicate Failed Only, or Reject Duplicate (prevents spawning), and these are "checked against the Closed Workflow Executions" only within the retention period. No option returns a closed execution as "existing". LLD open issue 11 records the conflict but leaves the normative OBX-04 text unchanged.
- **Proposed correction:** Rewrite OBX-04: conflict policy USE_EXISTING for open executions, reuse policy ALLOW_DUPLICATE for closed ones. Add REC-W-12: the first activity `begin_run` returns `RUN_TERMINAL` or `RUN_ACTIVE_ELSEWHERE`, and the workflow then completes immediately without writing business state, emitting only an `AUD(workflow.duplicate_start_ignored)`. Delete "or already completed returns the existing execution". State that REC-06(b) relies on ALLOW_DUPLICATE. Leave the exact SDK enum names to SPK-02, but fix the policy semantics now. Close open issue 11.
- **Acceptance test:** Integration test (T15 extension): complete a run, re-insert its START_RUN outbox row, run the relay, and assert that one extra workflow execution ends within one activity, the run row and `run_events` are unchanged, and the outbox row is DELIVERED. Second test: terminate the workflow of a nonterminal run through the admin API, run REC-06(b), and assert that a new execution resumes from the persisted state.

### A2-03 Commands can apply while a dispatch is in flight, and the pending-command list is held in both the workflow and PostgreSQL

- **Severity:** Major
- **Location:** LLD.md section 9, OBX-I-04 line 388, OBX-I-05 line 389, OBX-I-06 line 390; section 2.1, STM-R-16 line 115, STM-R-25 line 124; STM-G-03 line 24; section 13, REC-W-05 line 507.
- **Failure scenario:** (1) Run R is EXECUTING and action X is DISPATCHING inside `dispatch_action`. (2) The operator pauses. The relay signals, and the signal handler "appends the reference ... and schedules the `apply_command` activity", which then runs concurrently with `dispatch_action`. (3) The OBX-I-05 apply transaction locks the run. The STM-R-25 guard text "Command applied at a safe boundary" has no predicate that can be checked in the database, so the transaction moves R from EXECUTING to PAUSING. (4) The adapter returns and DSP-08 records the receipt. STM-R-16 (`adapter_result`) exists only from EXECUTING, and no row handles `adapter_result` from PAUSING or CANCEL_REQUESTED. Under STM-G-03 a from-status mismatch is treated as a duplicate, so the step-result transition is dropped without an error and the run never visits VERIFYING for that step. (5) Separately, the workflow keeps its own queue of command references and must carry it across Continue-As-New, while the authoritative `commands` table holds the same list. Two copies of pending-command state violate "no dual master" (H line 35).
- **Evidence:** LLD line 388: "The signal handler appends the reference to a deterministic in-workflow queue and schedules the `apply_command` activity." LLD line 390: "A command never applies between the DSP-03 commit and the DSP-08 result record." LLD line 124: STM-R-25 applies from "any nonterminal except CANCEL_REQUESTED, PAUSING, PAUSED, NEEDS_RECONCILIATION", which includes EXECUTING. LLD line 507: "references to pending command IDs and dedupe references (not payloads)" are carried across Continue-As-New. H line 226: "Temporal signal handlers accept references and schedule activities; persisted business command is authoritative."
- **Proposed correction:** (a) Signals become wake-ups only. The handler sets a deterministic flag and starts no activity. (b) At each safe boundary listed in OBX-I-06, the main loop calls one activity, `apply_pending_commands(run_id)`, which loads unresolved commands from `commands` in `command_seq` order. This removes the in-workflow queue, its Continue-As-New carry-over and the DEFER case of OBX-I-05(b). (c) Add a database guard to OBX-I-05(d): PAUSE, REPLAN and REVISE_GOAL return DEFER while any action of the run is DISPATCHING or INTENT_RECORDED with a claim. CANCEL sets a stored cancel flag immediately (A2-06) and transitions after the result. (d) Add run rows for `adapter_result` and `verification_*` from PAUSING and CANCEL_REQUESTED, or state that the status change waits until DSP-08 completes. Record the handler pattern in REC-W-10.
- **Acceptance test:** A property test (Hypothesis) interleaves PAUSE, CANCEL and REPLAN signals with the DSP-02 to DSP-08 activity sequence and asserts that (i) no command reaches APPLIED while a claim is open, (ii) every adapter result has a legal run transition, and (iii) a Continue-As-New replay history contains no command identifiers in workflow state. A Temporal replay test runs against the captured history.

### A2-04 Strict per-run outbox ordering lets one failing row block a later cancel indefinitely

- **Severity:** Major
- **Location:** LLD.md section 10, OBX-02 line 418, OBX-08 line 424, OBX-09 line 425.
- **Failure scenario:** (1) A SIGNAL_INVALIDATION row for run R fails repeatedly, for example because Temporal rejects the signal once the execution reaches a history or pending-signal limit, because of a relay mapping bug for that row kind, or because of the START_RUN failure in A2-02. (2) Once its attempts pass the alert threshold, the row "stays PENDING for operator action". (3) The operator sends CANCEL. Its SIGNAL_COMMAND row is never claimed, because OBX-02 "skips a row if an earlier undelivered row exists for the same run". (4) The cancel stays PERSISTED while the run keeps dispatching writes. H line 160 requires no new writes after a cancel is applied, and here the cancel is never applied. OBX-09 itself says that correctness does not depend on delivery order, so the ordering rule adds risk without a benefit.
- **Evidence:** LLD line 418: "It skips a row if an earlier undelivered row exists for the same run." Line 424: "stays PENDING for operator action." Line 425: "Correctness does not depend on this, because the applier enforces `command_seq` order (OBX-I-05 b)."
- **Proposed correction:** Remove the head-of-line rule. Rows are claimed independently in `(next_attempt_at, ordinal)` order, and ordering is enforced only by the applier through `command_seq`. If any ordering is kept, make it START_RUN before signals only, and only while START_RUN is not in alert state. Using Signal-With-Start for signal rows removes even that dependency (https://docs.temporal.io/sending-messages, "Signal-With-Start"). Add to OBX-08 that alerting rows never block other rows.
- **Acceptance test:** T15 fault injection: make an earlier outbox row for run R fail permanently, then send CANCEL. Assert that the cancel command reaches APPLIED and the run reaches CANCEL_REQUESTED within one reconciler interval.

### A2-05 Every event increments `runs.revision`, so `expected_run_revision` checks reject steering commands on active runs

- **Severity:** Major
- **Location:** DATA_MODEL.md section 5, DATA-CAS-04 line 737; LLD.md STM-G-02 line 23, STM-D-01 line 353, STM-D-02 line 354, Open issues row 12 line 724; API_CONTRACTS.md API-043 line 262, API-C-09 line 28.
- **Failure scenario:** (1) An active run emits `attempt.started`, `receipt.recorded`, `budget.updated`, `context.built` and `command.delivered` within seconds. Each event, including the relay's delivery event and the API's `command.accepted`, increments `runs.revision`. (2) The operator's console shows revision 41 and the operator presses Pause. The request carries `expected_run_revision = 41`, but the stored value is already 44, so the API returns 409 REVISION_CONFLICT. (3) The UI refetches and retries, and a busy run keeps moving ahead. A runaway run cannot be paused or cancelled reliably. If the UI instead retries automatically with the newest revision, the check no longer protects anything. (4) Worker transitions also fail their CAS whenever the API or relay adds an event between the worker's read and write, which forces activity retries.
- **Evidence:** DATA_MODEL line 737: "Each run transition does `UPDATE runs SET last_event_sequence = last_event_sequence + 1, revision = revision + 1 ... WHERE revision = $expected`". LLD line 353: "`expected_run_revision` matches (CAS, 409 or 412)". LLD line 354: the relay writes `EV(command.delivered)`. LLD line 724 admits that "the run revision advances normally while a command waits" but still checks the value strictly at acceptance. H line 160: steering must "check expected run revision".
- **Proposed correction:** Split the two counters. `runs.revision` becomes a control revision that changes only on status, goal, plan, budget limit or capability set. `last_event_sequence` advances under the run row lock for every event, without a CAS on `revision`. Commands are checked against the control revision. PAUSE, CANCEL and REVOKE_CAPABILITY are dominating and idempotent, so they are accepted without a revision match (field optional, recorded when present). Record this reading of H§5 in an ADR. Update DATA-CAS-04, STM-G-02, STM-D-01 and API-C-09.
- **Acceptance test:** Integration test: a run emits 20 events per second. A PAUSE carrying a revision read 2 seconds earlier returns 202 and reaches APPLIED. A REVISE_GOAL with a stale `expected_goal_revision` returns 409 REVISION_CONFLICT. A worker transition that races an API `command.accepted` event commits without a CAS retry.

### A2-06 Cancel intent and per-run capability revocation have no storage, so a cancelled run can resume writing and one run's revoke disables activations for the whole tenant

- **Severity:** Major
- **Location:** LLD.md STM-R-31 line 130, STM-R-24 line 123, OBX-I-09 line 393, DSP-05 line 443; DATA_MODEL.md DATA-T24 `runs` lines 333-345, DATA-T20 `dependency_versions` lines 281-290; API_CONTRACTS.md `Run` schema lines 159-165.
- **Failure scenario (cancel):** (1) The operator cancels during an in-flight write. The run moves to CANCEL_REQUESTED, the outcome is unknown, and STM-R-31 moves the run to NEEDS_RECONCILIATION. The status column now holds NEEDS_RECONCILIATION, and no column records the cancel. (2) Reconciliation finds verified no effect. STM-R-24 must choose "PLANNING ... or CANCELLED", but nothing persisted tells it that a cancel is pending. It picks PLANNING because "retry or replan allowed". (3) A new write is planned and dispatched after the cancel was acknowledged with 202, which breaks H line 160 ("No new writes after pause/cancel/revoke is applied").
- **Failure scenario (revoke):** (1) The operator revokes capability C for run A. OBX-I-09 "sets the capability to revoked for this run and bumps the dependency revision". (2) No per-run table exists, and `dependency_versions` has the key `(tenant_id, dep_type, dep_id)`, so the only dependency that can be bumped is the tenant-wide CAPABILITY row for C. (3) STM-V-02 then marks every activation that includes C as STALE, which blocks writes in all of the tenant's runs until evidence is regenerated. If the implementer does not bump it, nothing persists the revocation, and the DSP-05 check "revoked for this capability" has nothing to read.
- **Evidence:** LLD line 130: "The cancel intent is kept, so STM-R-24 can finish in CANCELLED". `runs` (DATA_MODEL lines 338-345) has `pause_requested` but no cancel flag. LLD line 393 and DATA_MODEL line 289: `PRIMARY KEY (tenant_id, dep_type, dep_id)`. LLD line 329: STM-V-02 fires on "capability version" changes and "revocation epoch".
- **Proposed correction:** Add `runs.cancel_requested boolean NOT NULL DEFAULT false`, `cancel_requested_at`, `cancel_reason` and `CHECK (NOT cancel_requested OR status NOT IN ('COMPLETED'))`. Add the STM-R-24 guard "if `cancel_requested`, the only targets are CANCELLED or FAILED". Add table `run_capability_revocations (tenant_id, run_id, capability_id, command_id, revoked_at, PRIMARY KEY (tenant_id, run_id, capability_id))` with a composite FK to `runs`. Read it in DSP-03, DSP-05 and when building the context capability set. A per-run revoke invalidates only approvals of that run, through a run-scoped dependency entry in the approval's dependency vector, and never touches `dependency_versions`. Expose `cancel_requested` and `revoked_capability_ids` in the `Run` schema.
- **Acceptance test:** T14 extension: cancel during a write, inject an unknown outcome, reconcile to verified no effect, and assert that the run ends CANCELLED with zero further `action_attempts`. A second test revokes C on run A and asserts that an activation used by run B keeps effective status ACTIVE and that run B can still dispatch C.

### A2-07 Other state used by LLD and API has no column or table in DATA_MODEL

- **Severity:** Major
- **Location:** LLD.md section 2.2 line 137, STM-G-03 line 24, STM-R-03 line 102, STM-R-05 line 104, STM-R-06 line 105, STM-R-07 line 106; API_CONTRACTS.md `Run` schema lines 159-165, `CLARIFY` payload line 175, API-047 line 266, API-S-06 line 332; DATA_MODEL.md `runs` lines 333-345, `run_events` note line 675.
- **Failure scenario:** (1) A worker restart (T05) loses the replan, repair and no-progress counters, because they exist only in process memory and REC-W-03 (LLD line 505) says that state needed after a restart is read from PostgreSQL. The new execution starts again at zero, so a looping model can replan past the "default 3 per run" limit (AGENT_HARNESS line 308) indefinitely. (2) STM-G-03 detects duplicates by "a recorded transition key (`aggregate_id`, `event_key`)" that has no table. A second legitimate `replan` is either rejected as a duplicate or applied twice. (3) API-047 must return composition, token estimates, fact revisions and invalidation notes, but no table holds context envelopes. Only `model_calls.envelope_hash` and an artifact kind exist.
- **Evidence:** Fields referenced but not stored: `pending_command_count` (LLD 137 and 353, API 162; absent from DATA lines 333-345 and from the `rf_api` column grant at line 773); "clarification record persisted" (LLD 104) and `clarification_id` (API 175), with no table; transition key (LLD 24); replan count (LLD 105), repair attempts (LLD 106) and fingerprint repeat counter (LLD 102); "A retention boundary is recorded per run" (DATA 675), with no column; `projected_at` (API 164); context metadata (API 266).
- **Proposed correction:** Add to DATA_MODEL `runs.replan_count`, `runs.repair_count`, `runs.event_retention_floor bigint` and `runs.no_progress jsonb` (last fingerprints and count). Add tables `run_clarifications (tenant_id, id, run_id, question_ref, state OPEN|ANSWERED|CLOSED, answer_artifact_id)`, `transition_keys (tenant_id, aggregate_type, aggregate_id, event_key, PRIMARY KEY (...))` and `context_envelopes (tenant_id, id, run_id, step_id, envelope_hash, dependency_vector jsonb, composition jsonb, token counts with state columns)`. Compute `pending_command_count` with an indexed count instead of keeping a second counter, or add the column and its grant. Define `projected_at` as the snapshot transaction time.
- **Acceptance test:** Document check: a script extracts every backticked field and table name from LLD section 2.2, the LLD transition tables and the API `Run` schema, and asserts that each exists in DATA_MODEL. Executable: kill the worker after two replans and assert that the third replan is counted and the fourth is rejected.

### A2-08 The event catalogue includes connector and activation events that `run_events` cannot store

- **Severity:** Major
- **Location:** LLD.md conventions line 13, STM-H-01 line 300, STM-V-01 line 328, section 14.8 line 693; API_CONTRACTS.md API-S-02 line 328; DATA_MODEL.md DATA-T49 lines 668-673, DATA-CAS-04 line 737.
- **Failure scenario:** (1) A health probe succeeds, and STM-H-01 runs with side effect `EV(connector.health_changed)`. (2) EV means "inserts a `run_events` row", which requires `run_id NOT NULL` and a CAS on `runs`, but a health change belongs to no run. (3) LLD line 14 requires the transition and its EV to commit in one transaction, so the insert fails and the health transition rolls back. (4) The health state stays `unknown`, and STM-H-06 makes `unknown` fail every required-health guard, so every dispatch that needs health is blocked. The alternative, writing one event per running run, multiplies writes and the CAS churn described in A2-05.
- **Evidence:** LLD line 13: "`EV(x)` inserts a `run_events` row". LLD line 300: "EV(connector.health_changed) for subscribed views". LLD line 328: "EV(activation.changed)". DATA_MODEL line 673: `PRIMARY KEY (tenant_id, run_id, sequence) ... FK (tenant_id, run_id) -> runs`. API line 328 lists `connector.health_changed`, `activation.changed` and `activation.invalidated` in the per-run stream catalogue. No SSE endpoint serves tenant-level events.
- **Proposed correction:** Either (a) remove EV from the STM-C, STM-H and STM-V transitions, keep AUD there, and let the UI refetch connectors and activations by polling or TanStack Query invalidation, or (b) add `tenant_events (tenant_id, sequence, ...)` with its own per-tenant sequence and a `GET /v1/events` stream. Split API-S-02 into run events and tenant events. For runs affected by an invalidation, emit `activation.invalidated` as a run event from the worker when it handles SIGNAL_INVALIDATION.
- **Acceptance test:** Document check: every `EV(type)` in LLD is attached to a transition that has a `run_id` in scope, or names `tenant_events`. Integration test: with no runs in the tenant, a probe failure moves health to `unavailable` and the change commits.

### A2-09 Re-entering VALIDATING after a retry or a resume has no matching action transition

- **Severity:** Major
- **Location:** LLD.md STM-R-10 line 109, STM-R-11 line 110, STM-R-17 line 116, STM-R-19 line 118, STM-R-33 line 132; action table STM-A-05 line 187, STM-A-06 line 188, STM-A-14 line 196; section 3.2 line 203.
- **Failure scenario:** (1) A transient failure sends the action back to INTENT_RECORDED (STM-A-14) and the run to RETRY_WAIT (STM-R-17). (2) The timer fires and the run moves to VALIDATING (STM-R-19). (3) The next run rows are STM-R-11, whose side effect is "Action to AUTHORIZED (STM-A-06)", and STM-R-10, which creates a new PENDING approval (STM-P-01, "Action in VALIDATED"). Both assume a VALIDATED action, but the action is INTENT_RECORDED. The table-driven transition function (STM-G-01) rejects the action transition, and the run stays in VALIDATING. If it is forced through STM-R-10, a second approval is created, which contradicts the approval-reuse rule in section 3.2. (4) The resume case has the same gap. A run paused in AWAITING_APPROVAL resumes to VALIDATING "when a validated proposal exists", although the action is AWAITING_APPROVAL or AUTHORIZED, so a new approval request is created or the transition stalls.
- **Evidence:** LLD line 110: "Action to AUTHORIZED (STM-A-06)". LLD line 188: STM-A-06 from VALIDATED. LLD line 116: STM-R-17 "Action to INTENT_RECORDED". LLD line 132: resume targets "PLANNING or VALIDATING". H line 178 table: "RETRY_WAIT | bounded timer + fresh checks | VALIDATING" and "PAUSED | ... | PLANNING/VALIDATING". The baseline allows only these targets, so the fix has to work inside VALIDATING.
- **Proposed correction:** Add rows STM-R-11b ("VALIDATING, `revalidated_existing_action`, action in INTENT_RECORDED or AUTHORIZED, final guard passes → EXECUTING, no action status change, then DSP-03") and STM-R-10b ("VALIDATING, action in AWAITING_APPROVAL with an approval still PENDING or APPROVED → AWAITING_APPROVAL, no new approval row"). State in STM-R-10 and STM-R-11 that they apply only when the action is VALIDATED. Add a property-test oracle: every run row's action side effect is legal for every action status that can coexist with the run's from-status.
- **Acceptance test:** Property test over generated sequences that include RETRY_WAIT and PAUSED re-entry: no run is left in VALIDATING with no applicable row, and each logical action has at most one approval row. T19 retry scenario: the second attempt dispatches with the same `idempotency_key` and the same approval ID.

### A2-10 An expired reservation lease can be taken by another run while the first write is still in flight

- **Severity:** Major
- **Location:** DATA_MODEL.md DATA-T37, line 532; LLD.md DSP-10 line 448, DSP-12 line 450, DSP-F15 line 475, STM-G-04 line 25.
- **Failure scenario:** (1) Run A claims resource key K (HELD, generation 5) and passes DSP-05. Its request to a target with `external_fencing = NONE` is in flight, and the adapter is slow. (2) `lease_expires_at` passes. The action is still DISPATCHING, because no recovery activity has marked it OUTCOME_UNKNOWN yet. (3) Run B runs DSP-03. The acquisition rule allows `state = 'HELD' AND lease_expires_at < now() AND NOT EXISTS (outstanding unknown effect)`. An "unknown effect" read as OUTCOME_UNKNOWN does not match a DISPATCHING action, so B takes generation 6. (4) Both writes reach the target at the same time. DSP-10 promised serialization per resource when the target has no fencing, and T13 fails.
- **Evidence:** DATA_MODEL line 532: "`... OR (state = 'HELD' AND lease_expires_at < now() AND NOT EXISTS (outstanding unknown effect for this key))`". LLD line 25 defines unresolved as "INTENT_RECORDED with a claim, DISPATCHING or OUTCOME_UNKNOWN". LLD line 448: "the operation is serialized per resource". H line 232: "An expired reservation must not automatically release a resource for an unsafe competing write if an outstanding effect is unknown."
- **Proposed correction:** Remove lease-expiry acquisition. A HELD reservation becomes acquirable only through an explicit release (KNOWN_NOT_SENT, VERIFIED_SUCCESS, VERIFIED_NO_EFFECT or AUTHORIZED_RESOLUTION) written by the holder or the reconciler. Lease expiry only queues the reservation for reconciliation (REC-01). If lease acquisition is kept, the NOT EXISTS predicate must name the STM-G-04 set exactly: any action with that `resource_key` in INTENT_RECORDED with a claim, DISPATCHING or OUTCOME_UNKNOWN.
- **Acceptance test:** T13 variant: run A's adapter call is delayed past the lease. Run B's DSP-03 returns RESOURCE_CONFLICT. The target service log shows the requests serialized, and B's attempt is created only after A's verification releases the reservation.

### A2-11 The budget CHECK constraint stops actual usage from being recorded when it exceeds the reservation

- **Severity:** Major
- **Location:** DATA_MODEL.md DATA-T28 `run_budgets`, line 390; LLD.md DSP-13 line 451; AGENT_HARNESS.md `settle_budget`, line 171.
- **Failure scenario:** (1) TOKENS has limit 100,000 and 98,000 consumed. A model call reserves 2,000 (estimated input plus capped output). (2) The provider reports 2,350 actual tokens because the tokenizer estimate was low. (3) Settlement sets `consumed = 100,350`, which violates `CHECK (reserved + consumed <= limit_value)`, so the transaction fails. (4) `settle_budget` retries 5 times and escalates BUDGET_LEDGER_ERROR. The run cannot record usage that really happened. Either the ledger understates spend or the run stalls. H§6 requires reconciling actual usage, and INV-17 requires exhaustion to stop the run explicitly, not to hide an overrun.
- **Evidence:** DATA_MODEL line 390: `CHECK (reserved + consumed <= limit_value)`. LLD line 451: "Settlement replaces reserved with actual usage." H line 168 (§6): "reconcile unknown token usage conservatively".
- **Proposed correction:** Keep the limit check on the reservation path only, as an application guard in DSP-13 and the `reserve_budget` activity: `UPDATE ... SET reserved = reserved + $n WHERE reserved + consumed + $n <= limit_value`. Drop the table CHECK, or replace it with `CHECK (reserved >= 0 AND consumed >= 0)`. Add `overrun numeric GENERATED ALWAYS AS (GREATEST(consumed - limit_value, 0)) STORED`. When settlement shows `consumed >= limit_value`, the run transitions to FAILED with `BUDGET_EXHAUSTED` at the next safe boundary.
- **Acceptance test:** Unit and integration test: settle actual usage above the reservation at the limit. The transaction commits, `overrun > 0`, the next reservation is refused, and the run ends FAILED with `BUDGET_EXHAUSTED`.

### A2-12 The grant matrix contradicts which role performs each transition, and admission fails as written

- **Severity:** Major
- **Location:** LLD.md STM-R-01 line 100, STM-C-07 line 292, REC-06 line 492, STM-P-04 line 233, STM-R-14 line 113; DATA_MODEL.md DATA-CAS-03 line 736, DATA-RLS-04 line 747, grant matrix lines 765-785.
- **Failure scenario:** (1) Admission: STM-R-01 says "The run row is inserted as CREATED and moved to QUEUED in this Tx", and admission runs in the API as `rf_api`. `rf_api` may update only `command_seq_next, last_event_sequence, revision, updated_at` on `runs` (line 773), so the update to `status` fails with a permission error and every `POST /v1/runs` returns 500. (2) Drift: STM-C-07 (validation worker) requires INVAL(connector), and DATA-CAS-03 executes `UPDATE tenants SET revocation_epoch = ...`, but `rf_worker` has only SELECT on `tenants` (line 767). (3) Reconciler: it runs as `rf_relay` (line 747) and REC-06(f) applies STM-P-04, which sets the action to DENIED and, through STM-R-14, the run to EXPIRED. `rf_relay` has only SELECT on actions (line 777) and no `status` column grant on `runs` (line 773), so expired approvals never resolve. (4) `pending_command_count` has neither a column nor a grant (A2-07).
- **Evidence:** The quotes above, with line numbers. No LLD transition table records which service or database role executes the transition, so the grant matrix cannot be derived from it or checked against it.
- **Proposed correction:** Add an "Executed by (service / DB role)" column to every LLD transition table (run, action, approval, connector, health, activation, command, reconciliation), and generate the DATA_MODEL grant matrix from that column. Insert runs directly as QUEUED and emit `run.created` plus `run.status_changed` (LLD decision 1 already treats CREATED as visible only in the event log). Run the reconciler as `rf_worker` inside Temporal activities, one tenant transaction per item, and keep `rf_relay` limited to outbox delivery. Give `rf_worker` `UPDATE (revocation_epoch, updated_at)` on `tenants`, or move epoch bumps to the API.
- **Acceptance test:** Extend DATA-ROL-04: for each transition row, an integration test executes the transition as the named role on a real PostgreSQL instance and expects success, and executes it as each other service role and expects a permission error. `POST /v1/runs` returns 202 in the migrated test database.

### A2-13 Holdout isolation depends on a setting that any application role can change, so it does not separate holdout from run context

- **Severity:** Major
- **Location:** DATA_MODEL.md DATA-RLS-07, line 750.
- **Failure scenario:** (1) Context-building activities and the grader both run as `rf_worker`. (2) A defect in a retrieval path, or a shared repository helper reused by the context builder, executes `set_config('app.holdout_access', 'on', true)` or calls the grader's helper. (3) Holdout expected outcomes enter the model context. The evaluation report then passes on leaked answers, and activation is granted on contaminated evidence. Nothing in the database prevents step (2), because any role may set a two-part custom parameter.
- **Evidence:** DATA_MODEL line 750: "`USING (split <> 'HOLDOUT' OR current_setting('app.holdout_access', true) = 'on')`. Only the grader activity and an authorized reviewer endpoint set `app.holdout_access`." H line 360: "Protect grader and holdout access separately from ordinary run context." PostgreSQL documentation (https://www.postgresql.org/docs/current/runtime-config-custom.html): "PostgreSQL will accept a setting for any two-part parameter name."
- **Proposed correction:** Add a role `rf_grader` (LOGIN, NOBYPASSRLS, its own secret reference, used only by a dedicated grader worker process and task queue). Policy: `AS RESTRICTIVE FOR SELECT TO rf_api, rf_worker USING (split <> 'HOLDOUT')`. `rf_grader` gets SELECT through the normal tenant policy. The reviewer endpoint reads holdout data through a grader-side activity, not through `rf_api`.
- **Acceptance test:** As `rf_worker`, run `SELECT set_config('app.holdout_access','on',true)` and then `SELECT count(*) FROM eval_cases WHERE split='HOLDOUT'`, which returns 0. As `rf_grader` the same query returns the seeded count. The DATA-ROL-04 manifest includes `rf_grader`.

### A2-14 The port set cannot express the atomic DSP-03 claim transaction, and several required ports are missing

- **Severity:** Major
- **Location:** API_CONTRACTS.md section 9.2, lines 531-604 (RunStore 532-540, ApprovalStore 562-568, AuditSink 598); LLD.md DSP-01 line 439, DSP-03 line 441.
- **Failure scenario:** (1) DSP-03 must, in one transaction, reload dependencies, take the reservation generation, reserve the budget, consume the approval, insert the attempt, write the audit row and change the action status. (2) The ports offer `ApprovalStore.consume(...)` as a standalone async call, `RunStore.apply_transition(...)` as another, and no port at all for reservations, budgets, the outbox relay, idempotency records or versioned entities. Only `AuditSink.record` accepts a `tx` handle. (3) An implementer who follows the ports calls `consume` (commit), then the reservation code (no port, so ad hoc SQL), then `apply_transition` (commit). A crash between these calls leaves the approval CONSUMED with no attempt and no reservation, which DSP-01 forbids ("commit together or not at all"). Alternatively, each adapter grows hidden transaction coupling.
- **Evidence:** LLD line 439: "The claim, approval consumption, budget reservation and reservation generation commit together or not at all." API line 567: `async def consume(self, ctx, approval_id, logical_action_id, action_hash) -> ApprovalRecord`. API line 598: `tx: TransactionHandle | None = None` appears only on AuditSink. H line 78: "Use dependency inversion and interface segregation".
- **Proposed correction:** Add PORT-26 `UnitOfWork` (an async context manager that yields typed repositories bound to one transaction and one TenantContext), or PORT-26 `DispatchClaimStore.claim(ctx, logical_action_id, expected: ClaimExpectations) -> ClaimResult` that performs the whole of DSP-03. Add narrow ports for `ResourceReservationStore`, `BudgetLedger`, `OutboxRelayStore`, `IdempotencyStore`, `EntityStore` (DATA-CAS-02) and `CommandInbox`. Document that `ApprovalStore.consume` can be called only inside a UnitOfWork, and remove the `tx` parameter from AuditSink in favor of the UnitOfWork.
- **Acceptance test:** Contract test: inject a failure after approval consumption and before the attempt insert, then assert that the approval is still APPROVED and no reservation generation changed. Import-linter rule: no SQLAlchemy type appears in `application/ports`.

### A2-15 Verification sits on the write connector's own ReconcilePort, so the verifier is not independent

- **Severity:** Major
- **Location:** API_CONTRACTS.md PORT-20 lines 652-655, note line 657, line 640; LLD.md DSP-08 line 446, REC-02 line 488.
- **Failure scenario:** (1) The ticket REST adapter implements WriteAdapter and ReconcilePort, including `verify`, with the same code, host and token. (2) A defect or a compromised connector reports success for `dispatch` and also returns "observed" for `verify`. (3) The receipt becomes VERIFIED_SUCCESS without any independent evidence, and the run can reach COMPLETED. H§12 forbids exactly this: verification resting on the same untrusted connector response.
- **Evidence:** API line 654: `async def verify(self, ctx, request: VerifyRequest) -> VerificationResult: ... # independent read of actual state`. API line 640: "An adapter implements only the ports it supports." H line 360: "The independent verifier uses a separately approved read capability and expected business invariant, not the same untrusted connector response alone." LLD line 446 agrees with H, but the port does not enforce it.
- **Proposed correction:** Remove `verify` from ReconcilePort. Define verification as a domain service, `Verifier`, which calls `ReadAdapter.read` on the capability named in `AdapterDescriptor.verification_strategy`. That capability must have its own capability ID and registration, and its own credential where the target supports one. The service compares the result to the expected invariant deterministically. Registration rejects a `verification_strategy` that names the write capability itself. If the same credential must be used, the descriptor declares a weaker verification guarantee, and the UI and evaluation report show it.
- **Acceptance test:** Contract test: registering a write capability whose verification capability ID equals its own is rejected. T12: `receipts.verification_capability_id` is never equal to `action_proposals.capability_id`, and the verifier call appears as a separate read attempt.

### A2-16 One secret reference per connector revision means shadow runs are not physically read-only

- **Severity:** Major
- **Location:** DATA_MODEL.md DATA-T09 `connector_revisions` line 190, DATA-T11 `capabilities` lines 209-222; LLD.md STM-C-05 line 290, STM-G-06 line 27.
- **Failure scenario:** (1) The isolated ticket service connector is registered with one token that has read and write scope, because the connector exposes a write capability (create ticket) and a read capability (lookup and verify). (2) A shadow run's reads resolve the same `secret_ref`. (3) STM-C-05 says "No write capability is reachable from the credential", but that cannot be true with one credential. In practice the check degrades to "the write capability is disabled in the registry", which is the UI-switch protection that RF-03 rejects. (4) An adapter defect (redirect following, a mis-templated path) can then perform a write during shadow with a valid token, so INV-14 holds only by convention.
- **Evidence:** DATA_MODEL line 190: `secret_ref jsonb NOT NULL` (one per revision). H line 131 (RF-03): "Use physically read-only credentials and no write capability, not just a UI switch." LLD line 27 says the guard is enforced "by the database role of the executing worker (read-only credential)". The database role `rf_worker` is not the connector credential, and `rf_worker` holds INSERT and UPDATE on the action tables.
- **Proposed correction:** Replace `secret_ref` with `read_secret_ref jsonb NOT NULL` and `write_secret_ref jsonb NULL` on `connector_revisions`. Add `capabilities.credential_class IN ('READ','WRITE')` with `CHECK (effect_class = 'WRITE' OR credential_class = 'READ')`. Shadow and dry-run runs resolve only read references, enforced in the secret resolver. STM-C-05 runs a write probe with the read credential and requires the target to reject it. Reword STM-G-06 to name the connector credential, not the database role.
- **Acceptance test:** T16: a shadow run on a connector with a write reference configured shows in the secret-resolver audit that only `read_secret_ref` was resolved. The STM-C-05 validation report contains a write probe rejected by the target (for example 403).

### A2-17 Approvals bound to externally sourced values are checked only against the Run Store copy, so a changed source value can still be dispatched

- **Severity:** Major
- **Location:** LLD.md DSP-03 line 441, section 14.5 lines 617-633 (line 624); DATA_MODEL.md DATA-CAS-02 line 735, grant matrix line 772; API_CONTRACTS.md section 5 (no entity endpoint).
- **Failure scenario:** (1) A run reads settlement record S from the example SQL database at amount 50,000. The worker stores entity E at revision 7, and an approval is bound to revision 7. (2) The source row changes to 75,000 in the example database. No run reads it again, so `entities.current_revision_no` stays 7. (3) The reviewer approves. DSP-03 compares "current resource revision (must equal the expected revision in the action)", which is the Run Store value 7, so the check passes. (4) The ticket is created with the stale 50,000. The H§1 demonstration "updated value invalidating approval" fails, and INV-10 is not met for external sources. Section 14.5 shows the API writing the entity update ("A->>D: verified update of E"), but no API endpoint writes entities and `rf_api` has only SELECT on `entities`, so the path drawn in 14.5 does not exist.
- **Evidence:** LLD line 441: "current resource revision (must equal the expected revision in the action)", with no source stated. LLD line 624: "A->>D: verified update of E". DATA_MODEL line 772: `entities, entity_revisions` `rf_api` = `S`. H line 23 (demo includes "updated value invalidating approval"). H line 234: "re-evaluate ... current resource revision".
- **Proposed correction:** Add DSP-02b, `refresh_bound_resources`. Before DSP-03 and outside any transaction, the worker re-reads each bound resource through the approved read capability and applies DATA-CAS-02 when the value or version changed. DSP-03 then compares against the refreshed revision. A capability that cannot supply a version or a stable value hash declares `freshness = NONE`, and policy then requires an external precondition or denies the write. Redraw section 14.5 with the worker refresh as the trigger. If operator corrections are wanted, add an explicit authorized endpoint with its own grant.
- **Acceptance test:** T10 variant: change the source row between the approval decision and dispatch. Dispatch ends DENIED with `APPROVAL_STALE`, the ticket service receives zero create calls, and a new approval is requested for revision 8.

### A2-18 A manual attestation can lead to COMPLETED, and the reconciliation request lifecycle is undefined

- **Severity:** Major
- **Location:** LLD.md STM-R-21 line 120, STM-R-23 line 122, REC-03 line 489, Open issues row 7 line 719; DATA_MODEL.md DATA-T32 lines 446-454; API_CONTRACTS.md `ReconcileRequest` lines 201-203, API-055 line 278.
- **Failure scenario:** (1) The operator who started the run submits `CONFIRM_SUCCESS` with an evidence artifact. (2) The action becomes VERIFIED_SUCCESS with `resolution_basis = MANUAL_ATTESTATION`, and STM-R-23 moves the run to VERIFYING. (3) The STM-R-21 guard ("verified by the independent verifier") is not tied to `resolution_basis`, so the run reaches COMPLETED and evaluation counts it as task success. RF-07 and H§9 are violated. (4) Separately, `VERIFY_NOW` exists in DATA and API but not in LLD REC-03. `reconciliations` has states PERSISTED, DELIVERED, APPLIED and REJECTED, but LLD defines no transitions for them. `resolution_basis` is NOT NULL at request time, although whether a request ends as VERIFIED or as attestation is known only when it is applied. Nothing stops the run's requester or the action's maker from attesting.
- **Evidence:** LLD line 122: STM-R-23 accepts "an authorized attestation ... (REC-03)" and leads to VERIFYING. H line 139 (RF-07): "Complete only when required business outcomes are verified." H line 272: "manual attestation explicitly separate from verified receipt". DATA_MODEL line 448: `resolution_basis text NOT NULL`. LLD line 489 lists only `CONFIRM_SUCCESS`, `CONFIRM_NO_EFFECT` and `MARK_FAILED`.
- **Proposed correction:** Add to the STM-R-21 guard: every required outcome has `resolution_basis = 'VERIFIED'`. An attested outcome ends the run as FAILED with `reason_code = ATTESTED_UNVERIFIED`, or as COMPLETED with a separate `completion_basis = 'ATTESTED'` that the UI and evaluation never count as verified (an ADR is needed for the second option). Add an LLD section "Reconciliation request state machine" (STM-Q) covering VERIFY_NOW. Make `reconciliations.resolution_basis` nullable until APPLIED. Require that the attester is neither the run requester nor the action maker, and add `ERR` code `SELF_ATTESTATION_FORBIDDEN`.
- **Acceptance test:** Executable: an attested success never yields a run with `status = COMPLETED` and a verified completion basis. A self-attestation returns 403. A schema test checks that resolution values match across LLD, DATA and API.

### A2-19 No endpoint revokes a connector revision, and nothing defines what triggers SHADOW_READY

- **Severity:** Major
- **Location:** LLD.md STM-C-05 line 290, STM-C-09 line 294; API_CONTRACTS.md section 5.2, lines 226-233.
- **Failure scenario:** (1) A connector is compromised, which is a named H§9 threat. (2) The security administrator opens Forge Registry to revoke it, but the API has no revoke route. The only available control is activation revoke (API-072), which blocks writes but leaves shadow reads and validation runs using the connector's credential. (3) The UI must either hide the control that H§11 requires or simulate it, which H§10 forbids. In addition, STM-C-05 (VALIDATED to SHADOW_READY) has no endpoint and no stated automatic trigger, so no connector can ever reach SHADOW_READY or ACTIVE as written.
- **Evidence:** LLD line 294: STM-C-09 `revoked` by "Authorized security administrator". H line 326 (Forge Registry): "validate, view evidence, revoke". API lines 228-233 define list, create, get, revisions, validate and capabilities, with no revoke.
- **Proposed correction:** Add API-016 `POST /v1/connectors/{id}/revisions/{revision_id}/revoke` (permission `connector:revoke`, IK, IM on the revision, body `{reason}`, audit `connector.revoked`, 409 `STATE_CONFLICT` from terminal states). Specify STM-C-05 as the final step of the validation job when read-only credential checks pass, or add API-017 for an explicit shadow-readiness check. Add `connector:revoke` to section 3.
- **Acceptance test:** API test: revoke a revision, then assert that it is REVOKED, that dependent activations are REVOKED, that DSP-03 denies with `CAPABILITY_NOT_ALLOWED`, and that the secret resolver records no further resolution of its references. Document check: every STM-C row names its trigger (endpoint or job).

### A2-20 Nothing in the three documents is tiered, and the volume does not fit the three-day plan

- **Severity:** Major
- **Location:** All three documents. DATA_MODEL.md DATA-MIG-03 line 823; LLD.md REC-W-07 line 509.
- **Failure scenario:** (1) The crew implements in dependency order across 53 tables, 65 endpoints, 104 state-machine rows (34 run rows) and 19 dispatch failure windows. Each document mentions P0 once. (2) No row says which tables, routes or transitions form the minimum slice behind the three demonstrations in H§16 (shadow with no writes, authorized verified action, failure recovery and stale activation). (3) Under the plan in H line 413 (Dec 2 foundations, Dec 3 write path and UI, Dec 4 verification and submission), work spreads across audit exports, feedback review, five evaluation kinds, model fallback, the hash-chain columns, storage-usage counters and N-1 schema compatibility. By Dec 4 the dispatch and approval safety slice is incomplete. (4) DATA-MIG-03 requires services to "support schema N and N-1 together", and REC-W-07 replays "histories from the previous release". v1.0 has no previous release, so these gates are untestable now but still look mandatory.
- **Evidence:** H line 413: "If resources or deadline force trade-offs, preserve the full architecture and menu information design but defer non-safety-critical breadth transparently". H line 451: deadline 4 Dec 2026 2 PM PT, internal target 4 Dec 10 PM IST. Counts measured from the documents: 53 `DATA-T` tables, 65 `API-nnn` routes, 104 `STM-` rows.
- **Proposed correction:** Add a `Tier` column (`P0-slice`, `P0-breadth`, `P1`) to every DATA-T table, API route and STM row. Mark safety-critical rows as P0-slice and never defer them. Candidates for P0-breadth or P1 include `audit_exports` and API-091/092, feedback review (API-082), evaluation kinds REGRESSION, ADVERSARIAL and REPLAY, `model_profiles.fallback_profile_id`, the audit hash-chain columns, `tenant_storage_usage` (it can be computed), and API-025 (diff). Mark DATA-MIG-03 N-1 support and REC-W-07 previous-release replay as starting with the first upgrade after v1.0, and replace them now with in-release replay of fault-injection histories.
- **Acceptance test:** Document check: every DATA-T, API-nnn and STM row has a Tier. The P0-slice set traces to H§16's three demonstrations in REQUIREMENTS_TRACEABILITY.md. No INV-01 to INV-20 path is tagged below P0-slice.

### A2-21 The documents make design choices without an "Alternatives considered" section

- **Severity:** Major
- **Location:** LLD.md section 1.1 lines 30-40 and Open issues lines 709-728; DATA_MODEL.md Open issues lines 829-844; API_CONTRACTS.md Open issues lines 688-704.
- **Failure scenario:** (1) The documents add significant machinery not named in the baseline: a two-acknowledgement command inbox, a periodic multi-job reconciler, a per-event run CAS, SSE by table polling, GUC-based holdout gating, and table-driven status kept in PostgreSQL alongside the workflow loop. (2) Apart from the defensible text-enum choice (DATA-GEN-06) and LLD open issue 8, no rejected alternative is recorded. (3) The owner and later reviewers cannot judge, for example, whether Signal-With-Start plus reading commands from the database (A2-03, A2-04) would remove most of the OBX and REC machinery. Scope cuts under A2-20 then become guesses.
- **Evidence:** Target standard, "The Alternatives Rule": "It fails this standard if it proposes a single path without proving that other viable designs were considered and rejected for specific, documented reasons". ADR.md covers the H§2 technology decisions but not these design-level choices.
- **Proposed correction:** Add an "Alternatives considered" section to each document. Cover at least: outbox relay versus Signal-With-Start versus start-after-commit plus reconciler; signals carrying references versus signals as wake-ups with commands read from the database; one revision counter versus separate control revision and event sequence; SSE polling versus LISTEN/NOTIFY; GUC gating versus separate roles; `bytea` versus large objects; one versus two idempotency stores. Give concrete trade-offs for each.
- **Acceptance test:** Document check against the target standard: each listed decision has at least one rejected alternative with a technical or scope reason and no unsupported attribution.

## Nit

### A2-22 Command type spellings differ between the documents

- **Severity:** Nit
- **Location:** LLD.md section 9 lines 381 and 397-406; DATA_MODEL.md DATA-T30 line 415; API_CONTRACTS.md line 171.
- **Failure scenario:** The transition function is coded from LLD's lowercase names (`pause`), but the CHECK constraint accepts only `'PAUSE'`, so the insert fails.
- **Evidence:** LLD line 399 uses `pause`. DATA line 415 and API line 171 use `'PAUSE'`.
- **Proposed correction:** State in LLD section 9 that wire and storage values are uppercase, and use them in the precondition table.
- **Acceptance test:** A schema test compares the command enum in OpenAPI, the DB CHECK and the LLD table.

### A2-23 The `reason_code` vocabulary is incomplete and has no constraint

- **Severity:** Nit
- **Location:** API_CONTRACTS.md line 125; LLD.md lines 36, 108, 190, 236, 389, 399, 421; DATA_MODEL.md line 728.
- **Failure scenario:** The UI maps reason codes to messages from API section 2. Codes such as `REPAIR_EXHAUSTED`, `APPROVAL_REJECTED`, `DEPENDENCY_CHANGED`, `SEQUENCE_REGRESSION`, `CANCEL_IN_PROGRESS`, `WORKFLOW_ABSENT`, `HASH_VERSION_RETIRED` and `BUDGET_LEDGER_ERROR` (AGENT_HARNESS line 171) show as unknown, and typos are never caught.
- **Evidence:** API line 125 lists 12 codes. LLD uses at least 9 more.
- **Proposed correction:** Add API section 2.3, "Reason code catalogue", owned by API_CONTRACTS, and add a CHECK or a test on every `reason_code` and `status_reason` column.
- **Acceptance test:** A grep-based test fails CI on any reason code used in a document or in code that is missing from the catalogue.

### A2-24 Composite keys scope rows to the tenant but not to the run

- **Severity:** Nit
- **Location:** DATA_MODEL.md `action_proposals` line 477, `approvals` line 548, `receipts` line 515.
- **Failure scenario:** A bug stores an approval with run B's `run_id` for an action of run A. SIGNAL_APPROVAL_DECISION wakes run B, and run A waits until the approval expires.
- **Evidence:** `FK (tenant_id, action_id) -> action_proposals, FK (tenant_id, run_id) -> runs` are independent keys. `receipts` links `action_id` and `attempt_id` independently in the same way.
- **Proposed correction:** Add `UNIQUE (tenant_id, run_id, id)` to `steps` and `action_proposals`, and `UNIQUE (tenant_id, action_id, id)` to `action_attempts`. Use FKs `(tenant_id, run_id, action_id)` and `(tenant_id, action_id, attempt_id)`.
- **Acceptance test:** Inserting mismatched run and action pairs fails with an FK violation.

### A2-25 The lock order in DSP-04 is not required for API transactions that touch the same rows

- **Severity:** Nit
- **Location:** LLD.md DSP-04 line 442, STM-P-02 line 231; DATA_MODEL.md DATA-CAS-04 line 737.
- **Failure scenario:** A reviewer's decision transaction locks the approval (CAS), then updates `runs` for the event sequence. At the same time a worker's DSP-03 retry locks `runs`, then the approval. PostgreSQL detects a deadlock, and the reviewer receives an error.
- **Evidence:** DSP-04 fixes the order run, action_proposals, action_intents, approvals, and so on, but applies it only to DSP-03.
- **Proposed correction:** Make DSP-04 a global rule for every transaction that touches a run's rows, including the API decision, command acceptance and DATA-CAS-02.
- **Acceptance test:** A concurrency stress test of decisions against claims runs for N iterations with `pg_stat_database.deadlocks` unchanged.

### A2-26 Disabling the immutability trigger for purges locks `audit_events` against inserts

- **Severity:** Nit
- **Location:** DATA_MODEL.md DATA-IMM-01, line 794.
- **Failure scenario:** A retention purge runs `ALTER TABLE audit_events DISABLE TRIGGER`. That is DDL and takes a SHARE ROW EXCLUSIVE lock, which conflicts with the ROW EXCLUSIVE lock that inserts need, so audit inserts wait. Because audit failure blocks writes (INV-19), dispatches stall for the length of the purge.
- **Evidence:** Line 794: "`rf_admin` retention jobs disable the delete trigger only inside a named, audited function."
- **Proposed correction:** Allow DELETE inside the trigger function when `current_user = 'rf_admin'` and a transaction-local `app.retention_job_id` is set. No DDL at runtime.
- **Acceptance test:** A purge runs concurrently with audit inserts with no lock waits on `audit_events`.

### A2-27 Run submissions are deduplicated in two stores, and the IN_PROGRESS state is undefined

- **Severity:** Nit
- **Location:** DATA_MODEL.md DATA-T07 lines 154-166, DATA-T24 lines 344-346, Open issues row 3 line 835.
- **Failure scenario:** The idempotency row expires through `expires_at`, but `runs.submission_key` stays unique. A client retry after expiry passes the idempotency check, hits the unique violation on `runs`, and receives 500 instead of the stored response. IN_PROGRESS is visible only if the idempotency row commits before the work does, and the document does not say whether that happens.
- **Evidence:** Lines 159-162 and 344-346.
- **Proposed correction:** Use one mechanism (`idempotency_keys`) and keep `runs.idempotency_key_id` as a reference, or define that `runs.submission_key` is authoritative for admission. State whether IN_PROGRESS is committed in its own transaction.
- **Acceptance test:** T11 replay after idempotency expiry returns a defined 409 or 200, never 500.

### A2-28 Lazy invalidation on reads and on failed decisions is either not persisted or writes during a read

- **Severity:** Nit
- **Location:** LLD.md STM-P-04 line 233, STM-P-07 line 236, section 14.5 line 629; API_CONTRACTS.md API-051 line 275, API-052 line 276.
- **Failure scenario:** A decision request detects staleness, sets REVOKED and returns 409. Error handling rolls the transaction back, so the stored status stays PENDING and the inbox keeps listing the approval. A GET that applies the transition writes inside what DATA-CAS-04 defines as a read-only snapshot.
- **Evidence:** Line 236: "Applied by the synchronous version check at read, decision or dispatch time".
- **Proposed correction:** Reads compute `effective_status` without writing. Persist invalidation in a separate committed transaction before returning 409, or leave it to the sweep.
- **Acceptance test:** A decision on a stale approval returns 409, and a following GET shows stored status REVOKED.

### A2-29 The crash diagram assumes a Temporal activity retry that the harness disables

- **Severity:** Nit
- **Location:** LLD.md section 14.4 line 602; AGENT_HARNESS.md line 181.
- **Failure scenario:** `dispatch_action` has Temporal maximum attempts 1, so after a worker crash nothing "retries the activity". Recovery starts only when the start-to-close or heartbeat timeout fires and the workflow runs a recovery activity, and that timeout is not specified.
- **Evidence:** LLD line 602: "T->>W2: activity retried". AGENT_HARNESS line 181: "Temporal max attempts 1". Temporal relies on the Start-To-Close timeout to detect a crashed worker (https://docs.temporal.io/encyclopedia/detecting-activity-failures).
- **Proposed correction:** Redraw 14.4 so that the activity times out, the workflow schedules `recover_action` (REC-07), and a heartbeat timeout is set on `dispatch_action`.
- **Acceptance test:** T12: kill the worker during dispatch, and recovery starts within the configured heartbeat timeout.

### A2-30 Connector ACTIVE is stored as a copy of activation state

- **Severity:** Nit
- **Location:** LLD.md STM-C-06 line 291, STM-C-08 line 293, line 312, Open issues row 10 line 722.
- **Failure scenario:** An activation expires. Its effective status is computed lazily, and no STM-V-04 write happens, so STM-C-08 never fires and Forge Registry shows the connector as ACTIVE.
- **Evidence:** Line 291: "The state is derived from activations and is rewritten by STM-V transitions."
- **Proposed correction:** Do not store ACTIVE. Compute the displayed connector state from effective activations, keeping ACTIVE as a projection value in the API.
- **Acceptance test:** Expire an activation, and GET on the connector shows it as not active with no sweep run.

### A2-31 Audit rows require a tenant, and intents hold an FK into the audit table

- **Severity:** Nit
- **Location:** DATA_MODEL.md DATA-T50 line 679, DATA-T34 line 493; API_CONTRACTS.md line 319, ERR-013 line 73.
- **Failure scenario:** A denied `WORKSPACE_NOT_PERMITTED` attempt cannot be audited because there is no tenant yet. An audit purge (`ret:audit`) is blocked by the FK from `action_intents` (`ret:business`).
- **Evidence:** `[STD]` makes `tenant_id NOT NULL`. `FK (tenant_id, audit_event_id) -> audit_events`.
- **Proposed correction:** Add a platform-level `security_audit_events` table for events recorded before a tenant is resolved. Store `audit_event_id` on the intent without an FK, and check presence in the transaction.
- **Acceptance test:** A denied workspace switch produces a security audit row. The purge test passes with intents retained.

### A2-32 Indexes and checks referenced in the text are not declared

- **Severity:** Nit
- **Location:** DATA_MODEL.md DATA-CAS-02 line 735, `approvals` line 550, `steps` lines 363-371, `audit_events` line 683.
- **Failure scenario:** The fan-out lookup in DATA-CAS-02 scans `approvals` and `steps` sequentially under load.
- **Evidence:** DATA-CAS-02 relies on "a GIN index on `approvals.bound_resources` and `steps.expected_versions`", and neither table declares it. `run_events.trace_id` has a CHECK and `audit_events.trace_id` does not.
- **Proposed correction:** Declare both GIN indexes and add the same `trace_id` CHECK.
- **Acceptance test:** A catalog test checks that both indexes exist and that the `trace_id` CHECKs match.

### A2-33 Transaction-local tenant context silently stops applying outside an explicit transaction

- **Severity:** Nit
- **Location:** DATA_MODEL.md DATA-RLS-03, line 746.
- **Failure scenario:** A driver path in autocommit mode (for example an SSE poll or a reconciler query) runs `set_config(..., true)` as its own implicit transaction. The next statement sees no tenant and returns zero rows, so the reconciler concludes there is nothing to do and the stream shows no events.
- **Evidence:** `set_config` with `is_local = true` applies "only ... during the current transaction" (https://www.postgresql.org/docs/current/functions-admin.html).
- **Proposed correction:** Repositories refuse to run outside an explicit transaction. For service roles, policies raise an error when the tenant setting is empty, so a missing tenant fails loudly instead of returning zero rows.
- **Acceptance test:** An autocommit query on a tenant table raises an error. A test asserts that no repository method runs in autocommit mode.

### A2-34 `WriteAdapter.guarantees()` duplicates fields of the registered descriptor

- **Severity:** Nit
- **Location:** API_CONTRACTS.md line 580, PORT-16 lines 627-630; DATA_MODEL.md lines 216-219.
- **Failure scenario:** The deployed code's `guarantees()` reports `KEY` idempotency while the registered descriptor says `NONE`, and DSP and REC code read different sources.
- **Evidence:** Three places carry the same fields.
- **Proposed correction:** The registered descriptor is authoritative. Validation and the dispatch fingerprint check assert that `guarantees()` matches it.
- **Acceptance test:** A contract test with mismatched guarantees fails validation.

### A2-35 A consumed approval that expires is recorded as REVOKED

- **Severity:** Nit
- **Location:** LLD.md STM-P-08 line 237, approval diagram lines 210-224.
- **Failure scenario:** The approval inbox and audit show "revoked" for an approval that only expired, which misleads the auditor.
- **Evidence:** Line 237: "or expiry observed on a retry", with target REVOKED.
- **Proposed correction:** Add CONSUMED to EXPIRED. EXPIRED is already a baseline approval status, so no ADR is needed.
- **Acceptance test:** A retry after expiry leaves status EXPIRED and an EXPIRE decision row.

### A2-36 An open issue cites a "task" that is not in the baseline, and the harness describes the gateway input differently

- **Severity:** Nit
- **Location:** API_CONTRACTS.md Open issues row 4, line 695; API-G-03 line 348; AGENT_HARNESS.md line 173.
- **Failure scenario:** A reader treats "sanitized context envelope ref or bounded payload" as a baseline requirement and builds a reference fetch path. The harness says "envelope reference resolved server-side", which is ambiguous next to API-G-03, where the gateway receives the payload only.
- **Evidence:** H line 270 (§9) says the gateway "input accepts only the sanitized context envelope and permitted model profile". It contains no "ref" option.
- **Proposed correction:** Cite H§9 only and drop the reference to the "task". Reword AGENT_HARNESS line 173 to say that the worker resolves the reference and sends the bounded payload.
- **Acceptance test:** Document check: every quoted requirement in an Open issues row exists in the handoff.

### A2-37 RunStore combines admission, inbox, transitions and stream reads

- **Severity:** Nit
- **Location:** API_CONTRACTS.md PORT-01, lines 532-540.
- **Failure scenario:** The SSE module and the admission route depend on a port that also exposes worker-only `apply_transition` and `apply_command`. Every fake has to implement all seven methods, and the API process gains a code path to worker transitions.
- **Evidence:** H line 109 scopes RunStore to load, CAS and committing a transition. H line 78 says "Avoid generic mega-service".
- **Proposed correction:** Split RunStore into `RunAdmission`, `RunTransitions`, `CommandInbox` (see A2-14) and `RunProjectionReader`.
- **Acceptance test:** An import-linter contract: `api/sse` imports only `RunProjectionReader`.

## Sources consulted

- Temporal, Workflow Id and Run Id, reuse and conflict policies: https://docs.temporal.io/workflow-execution/workflowid-runid
- Temporal, Sending messages (Signal-With-Start): https://docs.temporal.io/sending-messages
- Temporal, Detecting Activity failures (Start-To-Close and heartbeat): https://docs.temporal.io/encyclopedia/detecting-activity-failures
- Temporal, Retry policies: https://docs.temporal.io/encyclopedia/retry-policies
- PostgreSQL, Row Security Policies: https://www.postgresql.org/docs/current/ddl-rowsecurity.html
- PostgreSQL, Configuration settings functions (`set_config` with `is_local`): https://www.postgresql.org/docs/current/functions-admin.html
- PostgreSQL, Customized options (any two-part parameter name is accepted): https://www.postgresql.org/docs/current/runtime-config-custom.html

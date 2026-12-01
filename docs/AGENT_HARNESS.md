# RelayForge agent harness

Status: design baseline derived from the handoff (H§5, H§6, H§7, H§9, ADR-03, ADR-04). Nothing here
is implemented or measured. Timeouts, counts and thresholds marked "default" are initial design
values to be confirmed by SPK-01, SPK-02, SPK-07 and T24. They are not benchmarks.

ID prefix owned by this document: `HAR`. Other prefixes (INV, RF, T01..T28, ADR, STM, DSP, DATA,
API, ERR, PORT, EVAL, UI, NFR, SPK) are cited by name and defined elsewhere.

Scope: the single governed loop that turns a run goal into verified, authorized actions. The model
only proposes. Temporal sequences. Python application services decide and act. Context assembly is in
[CONTEXT_ENGINE.md](CONTEXT_ENGINE.md). Threats and privacy controls are in
[SECURITY.md](SECURITY.md). Proposal JSON Schema and error codes are owned by
[API_CONTRACTS.md](API_CONTRACTS.md). This document describes their semantics only.

## 1. Principles

1. One scheduling authority (Temporal, INV-02) and one governed loop. There is no second
   orchestrator, no agent swarm and no delegated controller (H§5).
2. Pi is used through the lower-level model API of `@earendil-works/pi-ai` only. Pi Agent Core and
   its tool loop are not used (ADR-03, INV-01).
3. A model output is a proposal. It becomes an action only after strict validation, deterministic
   policy, privacy, budget, approval where required, and final authorization immediately before
   dispatch (INV-04).
4. The model never supplies identity, tenant, scope, risk, authority, action ID or budgets, and never
   changes policy or its own limits (H§5).
5. A stale inference is never authoritative (H§6). An inference that returns after a dependency
   changed is discarded and context is rebuilt.
6. Failure is explicit. No silent model switch, no loosened parsing, no fake success (H§5, INV-20).

## 2. The governed loop

The loop text in H§5 is reproduced here as a flowchart. Steps marked W run in workflow code
(deterministic). Steps marked A are activities.

```mermaid
flowchart TD
  S0["admit run (API, outside workflow)"] --> S1["W: start durable run via outbox, stable workflow ID"]
  S1 --> S2["A: load current contract, run state, plan revision"]
  S2 --> S3["A: select next eligible step"]
  S3 --> S4["A: reserve model budget"]
  S4 -->|"denied"| FB["W: stop explicitly, BUDGET_EXHAUSTED"]
  S4 --> S5["A: build sanitized context envelope"]
  S5 -->|"CONTEXT_BUDGET_EXCEEDED or privacy fail"| FC["W: decompose step or fail closed"]
  S5 --> S6["A: request proposal from Pi gateway"]
  S6 -->|"typed model failure"| FM["W: classify, bounded retry or fail"]
  S6 --> S7["A: settle model usage, check envelope dependencies still current"]
  S7 -->|"dependency changed: stale"| S2
  S7 --> S8["A: strict validation of proposal"]
  S8 -->|"invalid"| R1["bounded repair"]
  R1 -->|"repair left"| S5
  R1 -->|"exhausted"| FD["W: DENIED or FAILED"]
  S8 -->|"clarify"| K1["W: wait for operator clarify command"]
  S8 -->|"replan"| K2["A: new plan revision, invalidate dependents"]
  S8 -->|"finish"| K3["A: verifier checks required outcomes"]
  K3 -->|"all verified"| DONE["W: COMPLETED"]
  K3 -->|"not verified"| S2
  K1 --> S2
  K2 --> S2
  S8 -->|"propose_action"| S9["A: no-progress fingerprint check"]
  S9 -->|"repeat limit"| K2
  S9 --> S10["A: policy, privacy, activation, budget checks"]
  S10 -->|"hard deny"| FD
  S10 -->|"approval required"| S11["A: create approval bound to action hash"]
  S11 --> S12["W: await approval signal (worker released)"]
  S12 -->|"reject, expire, revoke"| FD
  S12 --> S13
  S10 -->|"allow"| S13["A: final authorization, record intent, claim dispatch, consume approval"]
  S13 -->|"any check fails"| FD
  S13 --> S14["A: dispatch to scoped adapter, same logical action ID"]
  S14 -->|"uncertain outcome"| NR["W: NEEDS_RECONCILIATION"]
  S14 --> S15["A: independent verification"]
  S15 -->|"discrepancy or unknown"| NR
  S15 --> S16["A: persist receipt and safe evidence, settle budget"]
  S16 --> S2
```

Loop exits: verified completion, cancellation, explicit failure, or a bounded limit (H§5). The
state names used by the workflow are in the run and action state machines (STM).

### 2.1 Sequence

```mermaid
sequenceDiagram
  autonumber
  participant Op as Operator (browser/API)
  participant API as FastAPI control plane
  participant DB as Run Store (PostgreSQL)
  participant Rel as Outbox relay
  participant WF as Temporal workflow (deterministic)
  participant Ctx as Context activity
  participant GW as Pi gateway (Node/TS)
  participant Val as Validation + policy activities
  participant Rev as Reviewer
  participant Exe as Executor activities
  participant Ad as Forge adapter
  participant Ver as Independent verifier
  Op->>API: POST /v1/runs (idempotency key)
  API->>DB: run + event + outbox row, one transaction
  API-->>Op: 202 run ID
  Rel->>DB: claim outbox row (short transaction)
  Rel->>WF: start workflow, command ID and reference only
  Rel->>DB: mark delivered
  loop until verified completion, cancel, failure or limit
    WF->>Ctx: build context (run revision, step)
    Ctx->>DB: reserve model budget, load facts by version
    Ctx-->>WF: envelope reference + dependency version vector
    WF->>GW: request proposal (sanitized envelope, model profile)
    GW-->>WF: candidate proposal + usage, or typed failure
    WF->>Val: settle usage, re-check dependencies, validate, policy
    alt approval required
      Val->>DB: approval PENDING bound to action hash
      WF-->>WF: wait for approval signal (reference only)
      Rev->>API: POST /v1/approvals/{id}/decision
      API->>DB: decision + outbox, one transaction
      Rel->>WF: signal with command reference
    end
    WF->>Exe: final authorization, intent, claim, consume approval
    Exe->>DB: short transaction, fencing token, budget reserve
    Exe->>Ad: dispatch with logical action ID and idempotency key
    Ad-->>Exe: result or unknown
    Exe->>Ver: verify against actual state
    Ver->>DB: receipt, evidence, event
  end
```

## 3. Workflow code versus activities

Rule from H§7: all DB, model, policy evaluation with I/O, randomness, external time and connector
interactions are activities. Workflow code is deterministic and uses SDK time, SDK-generated IDs and
workflow versioning.

| Concern | Where | Reason |
|---|---|---|
| Ordering of steps, branching on activity results | Workflow | Deterministic control flow |
| Timers (retry wait, approval expiry, pause timeout) | Workflow (SDK timer) | Durable, replay-safe |
| Waiting for approval, command, clarify | Workflow (signal handler stores a reference) | Releases workers; the persisted command is authoritative (H§7) |
| Continue-As-New at safe checkpoint | Workflow | Carries pending command and dedupe references and the stable application run ID |
| Reading the clock, UUIDs, random jitter | Activity (or SDK-provided deterministic equivalent) | Determinism |
| Any DB read or write | Activity | I/O |
| Context build, privacy filter, retrieval | Activity | I/O, Presidio |
| Model call | Activity on model queue | I/O, long latency |
| Policy evaluation that reads current grants, versions | Activity | I/O |
| Pure policy evaluation over values already in memory | Activity by default | Policy code can change. Keeping it in an activity avoids replay divergence |
| Connector read, write, verify, reconcile | Activity on read or write queue | I/O |
| Budget reserve and settle | Activity | DB I/O |

Workflow history holds opaque IDs and sanitized bounded results only (H§7). Raw prompts, PII, files,
credentials and full results are never passed through activity arguments or results. Activities
return references (artifact ID, envelope ID, receipt ID) and small status values.

Replay tests cover every workflow change. Incompatible definitions use worker versioning and drain
(H§7, T05).

## 4. Activity catalogue

Task queues are separate pools with bounded concurrency (H§7): `control` (short DB-only activities),
`model`, `read`, `write`. Queue names are working names; DEP and TRD fix the final names. Timeouts
and counts are defaults for confirmation by SPK-02, SPK-07 and T24.

Retry policy vocabulary is Temporal's (initial interval, backoff coefficient, maximum attempts,
non-retryable error types). Application-level retry (state `RETRY_WAIT`) is separate and counts
against the run retry budget. The Temporal retry attempts and the application retries share one
counted retry budget (H§7, "Retry budget counted across attempts").

| Activity (working name) | Purpose | Queue | Timeout (default) | Retry policy (default) | Idempotency |
|---|---|---|---|---|---|
| `load_run_state` | Load contract revision, plan revision, run revision, pending commands | control | start-to-close 10 s | 3 attempts, exponential backoff with jitter | Read only |
| `select_next_step` | Pick next eligible step from the plan using deterministic dependency checks | control | 10 s | 3 attempts | Read only |
| `reserve_budget` | Atomically reserve tokens, cost, calls, wall time, steps against run counters | control | 10 s | 3 attempts | Keyed by (run, reservation key). Replay returns the existing reservation |
| `settle_budget` | Replace reservation with actual usage, or with the conservative ceiling when usage is unknown | control | 10 s | 5 attempts, never gives up silently: failure escalates to the run as BUDGET_LEDGER_ERROR | Keyed by reservation ID. Settling twice is a no-op |
| `build_context` | Run the context pipeline (CTX), persist envelope and provenance, return references | read | 60 s | 2 attempts on infrastructure errors; no retry on CONTEXT_BUDGET_EXCEEDED or privacy fail-closed | Envelope ID derived from run, step, run revision, attempt number |
| `request_proposal` | Call the Pi gateway with the envelope reference resolved server-side, return candidate proposal reference and usage | model | start-to-close = model profile timeout + margin (default 60 s); schedule-to-close bounded by remaining wall budget | Transport failure before any response: at most 1 retry, each attempt reserves budget. Provider 4xx and schema errors: no retry | Request ID derived from envelope ID and attempt. Gateway does not deduplicate, so a retry may be billed twice. Both are counted |
| `check_envelope_current` | Compare the envelope's dependency version vector with current versions | control | 10 s | 3 attempts | Read only |
| `validate_proposal` | Strict validation (section 7), fingerprint, no-progress check | control | 10 s | No retry. Deterministic | Pure function of inputs and current state |
| `evaluate_policy` | Deterministic policy, privacy, activation, budget and capability checks | control | 15 s | 3 attempts on infrastructure errors only | Read only. Result records policy version and rule IDs |
| `create_approval` | Create approval bound to canonical action hash, resource versions, expiry | control | 10 s | 3 attempts | Unique on logical action ID. Replay returns the same approval |
| `apply_command` | Apply a persisted steering command at a safe boundary | control | 15 s | 5 attempts | Dedupe on (tenant, run, command ID) |
| `record_intent` | Persist action intent with stable logical ID and payload hash | control | 10 s | 3 attempts | Unique logical action ID |
| `claim_dispatch` | Short transaction: reload authorization dependencies, take resource reservation with fencing token, reserve execution budget, consume approval, record claim (H§7 dispatch transaction) | control | 15 s | No automatic retry after a conflict. Infrastructure error retried at most 2 times and only before the transaction commits | Claim is unique per logical action ID. A repeat returns the existing claim |
| `dispatch_action` | Check claim, authorization epoch and deadline again, call the adapter with the same logical ID | write | Per capability descriptor (adapter declares timeout). Schedule-to-close bounded | Idempotent capability: Temporal max attempts 1, retries are driven by the application via `RETRY_WAIT` so each retry rechecks authorization. Non-idempotent capability: never retried. Unknown outcome becomes OUTCOME_UNKNOWN (INV-12, INV-13) | Idempotency key reused across attempts. Heartbeat while in flight |
| `read_capability` | Execute a read adapter call for a read step | read | Per capability | 3 attempts with backoff for known-safe read errors | Read only. Reads with side effects are denied at registration |
| `verify_outcome` | Independent check of actual external state using a separately approved read capability | read | Per capability | 3 attempts | Read only |
| `reconcile_action` | Look up the external effect by idempotency key, marker or reference and classify: verified success, verified no effect, still unknown | read | Per capability | 3 attempts, then leave in NEEDS_RECONCILIATION | Read only. Never dispatches |
| `persist_receipt` | Write receipt, safe evidence, run event and audit event in one transaction | control | 15 s | 5 attempts | Unique on attempt ID. After a crash, the existing receipt is re-read and the action is never redispatched (H§7) |
| `project_events` | Update run projection and event stream | control | 10 s | 5 attempts | Per-run monotonic sequence. Replays are ignored |
| `release_resource` | Release a resource reservation after verified success or verified no effect | control | 10 s | 5 attempts | Fencing token must match. A stale token is refused |

An audit write failure in `record_intent` or `persist_receipt` blocks the write path (INV-19).

### 4.1 Concurrency pools

- Separate worker pools and bounded queues per `model`, `read`, `write` (H§7). The write pool is
  small so that serial writes per run and per resource hold.
- Per-tenant fair quotas and admission limits apply to live, evaluation and validation runs (H§9).
- Overload returns backpressure to the API (429 or 503 with retry advice). The harness does not
  buffer without bound.
- Cancellation of an activity does not prove cancellation of the external request (H§7).

## 5. Pi gateway design

The gateway is an isolated Node/TypeScript service (`reasoning-worker/`, H§3). Working names "Pi
gateway", "model gateway" and "reasoning worker" refer to the same component (see Open issues).

| Aspect | Design |
|---|---|
| Library surface | `@earendil-works/pi-ai` lower-level model API only. Pi Agent Core is not a dependency. The exact method names are confirmed in SPK-01 against the installed version. This document names none. |
| Inputs | Only the sanitized context envelope and the pinned model profile. The gateway accepts a request body of a fixed schema, enforces a maximum size, and rejects unknown fields and unexpected content types. |
| Output | A candidate proposal (raw structured object) plus provider-reported usage, finish reason, provider request ID, or a typed failure. No free text is forwarded for execution. |
| Validation split | Gateway applies the provider's strict structured output where supported and a structural schema check. The trusted Python side re-validates strictly (section 7). The gateway check is a convenience, not the authority. |
| Egress | Only the configured model endpoint, enforced by network policy and by an allowlist inside the service. No DB, Temporal, connector or arbitrary URL access. No redirects to other hosts. |
| Credentials | The provider key is injected as deployment configuration for this service only. It is not logged, not returned and not in the envelope. Worker and adapter credentials are never present. |
| Service authentication | Callers (Python workers) authenticate with mutual TLS or a scoped, rotatable service credential. Network position alone is not authentication (H§9). The gateway checks the caller identity and the operation (`propose`) on each request. |
| Tools | None. No tool schemas that the model can call are registered. Capability descriptors are text inside the envelope. There is no shell, filesystem or connector access (ADR-03, INV-01). |
| Logging | No prompt or response content. Safe counters only: size, token usage, latency, outcome code. |
| Profile pinning | The request names an immutable model profile ID. The gateway refuses a profile it does not hold or that lacks a required capability flag. It never selects another profile. |
| Failure | Returns typed failures: unsupported (MODEL_UNSUPPORTED), schema invalid, provider unavailable, timeout, rate limited. It does not retry across profiles. |
| Limits | Enforces maximum output tokens and timeout from the profile. |
| Tests | Vitest for request validation and response shaping. T04 and SPK-01 for real provider behaviour. A negative test sends a request with an extra field, an oversize body and an unauthenticated caller. |

## 6. Proposal contract (semantics)

The JSON Schema and the error code list are owned by API_CONTRACTS. The semantic contract is:

### 6.1 Response kinds

The model returns exactly one of four typed kinds. Anything else is invalid.

| Kind | Meaning | Handling |
|---|---|---|
| `propose_action` | Request one capability invocation for the current step | Validate, fingerprint, policy, privacy, budget, approval if required, final authorization, dispatch. Never auto-executed |
| `clarify` | The model needs information from the operator | Run enters a clarification wait. The question text is treated as untrusted display text. The operator answer arrives as a `clarify` steering command and is added to context as untrusted data. No dispatch. The question counts as a step |
| `finish` | The model claims the goal is met | Treated as a claim only. The independent verifier checks every required business outcome. If any check fails or is unknown, the run continues (PLANNING) or goes to NEEDS_RECONCILIATION. `finish` alone never completes a run |
| `replan` | The model asks for a new plan | Creates a new plan revision within the contract bounds. Dependent approvals and summaries for the old revision are invalidated. Counts against the replan limit |

### 6.2 Fields the model supplies

`proposal_id`, `run_id`, `plan_revision`, `step_id`, `capability_id`, `capability_version`, typed
`arguments`, expected resource revision, desired outcome, short user-facing justification, evidence
references (H§5). The justification is a short statement, not hidden reasoning. It is shown to
reviewers labelled as model-provided and is never used as a policy input.

`proposal_id`, `run_id`, `plan_revision` and `step_id` are issued by the server in the envelope. The
model echoes them. A mismatch is invalid (HAR-12). See Open issues for the gap on who issues
`proposal_id`.

### 6.3 Fields the model may never set

Actor, tenant, workspace, scope, risk class, authority, grant, approval status, policy outcome,
action ID, logical action ID, idempotency key, dispatch claim, budgets and ceilings, destination
URL, host, port, SQL text, shell command, filesystem path, credentials and secret references.
Arguments are typed per capability. The resource ID is derived from trusted normalized arguments, not
from model text (H§7). If any of these names appear in a proposal, the proposal is invalid
(extra field), not ignored.

## 7. Strict validation

The Python side validates every candidate proposal in `validate_proposal`. Steps run in this order and
stop at the first failure. Every failure maps to an ERR code in API_CONTRACTS and an event with a safe
reason.

1. Size: reject above the profile output cap or the bytes limit before parsing.
2. Parse: strict JSON, no duplicate keys, no comments.
3. Kind: exactly one allowed response kind.
4. Schema: strict Pydantic model. Extra fields forbidden. No type coercion. Identifier fields
   (UUIDs, capability IDs, resource IDs, currency codes) must arrive in the canonical string form.
   `"123"` is not accepted as an integer and an integer is not accepted as an ID.
5. Bounds: maximum string lengths, array lengths, nesting depth, number ranges. Monetary values use a
   decimal string with currency, never a float.
6. Identity echo: `run_id` matches the run. `proposal_id` matches the issued value.
7. Revision match: `plan_revision` equals the current plan revision. `step_id` is the current eligible
   step. A proposal for an older step or revision is stale, not repairable.
8. Capability: `capability_id` and `capability_version` are in the allowed capability set carried in the
   envelope and still allowed now (not revoked since). The descriptor version matches the pinned one.
9. Typed arguments: validated against the capability's input JSON Schema (H§8). Unknown fields
   rejected.
10. Expected resource revision: present when the capability declares one, and equals or is
    superseded-detectable against the current revision. A mismatch is stale.
11. Evidence references: each reference resolves to an authorized row or artifact version in this
    run's scope (CTX-23). An unresolved reference is invalid.
12. Server-only fields: none present (section 6.3).

A proposal that passes step 12 is a valid proposal. Validity is not authorization.

### 7.1 Bounded repair

- A malformed or out-of-contract proposal is denied or sent to bounded repair. Free-form text is never
  executed (H§5).
- Default: at most 1 repair attempt per step revision. The repair request carries the original
  envelope reference plus a list of error codes and field paths. It does not echo the rejected content
  back to the model in a way that adds untrusted text to the instructions.
- A repair consumes model budget like any call. It does not reset the no-progress counter.
- Not repairable (denied without repair): policy hard deny, unauthorized capability, stale revision,
  injection indicators, server-only fields present. These go to DENIED, or to a rebuild if stale.
- Exhausted repair ends the step as FAILED or DENIED per STM, with a typed reason.

## 8. No-progress detection

Fingerprint = hash of the canonical serialization of: step ID, capability ID and version,
normalized typed arguments, expected resource revision, and the run's current fact-version summary.
Justification text and evidence reference order are excluded.

| Condition | Action (default) |
|---|---|
| Same fingerprint proposed twice in a row, state unchanged | Reject the second as no-progress and force one `replan` |
| Same fingerprint a third time after replan | Run FAILED with typed no-progress reason |
| Step count reaches the step limit | Stop explicitly (budget exhaustion) |
| Replan count reaches limit (default 3 per run) | Stop explicitly |
| Proposal alternates between two fingerprints | Treated as repeat after 2 full cycles |

A state change (new verified fact revision, new receipt) resets the repeat counter. The fingerprint
check never relaxes policy.

## 9. Budgets

Dimensions (H§5, INV-17): model calls, input tokens, output tokens, cost, wall-clock duration,
steps, retries, tool calls, parallelism, output bytes.

### 9.1 Semantics

- Ceilings come from the contract revision and tenant quota. The operator may lower them at any time
  and may request an increase only within an authorized ceiling. The model cannot change any limit.
- Reserve before use. Before a model call, `reserve_budget` atomically reserves: 1 call, estimated
  input tokens plus the profile's maximum output tokens, estimated cost, and wall time to the call
  timeout. If the reservation does not fit, the call is not made and the run stops explicitly.
- Reserve before scheduling concurrent work. A parallel read set reserves its total up front.
- Settle after use. `settle_budget` replaces the reservation with actual usage.
- Unknown usage. If the provider does not report usage, or the call times out with the outcome
  unknown, the reservation is settled at the ceiling of what the call could have used (estimated
  input plus maximum output). Cost is recorded as unknown (never zero), and the budget is charged the
  conservative figure (H§6).
- Reported usage above the reservation is charged in full. The run may go to exhausted. It does not
  silently go negative.
- Retries and repairs are counted across all attempts (H§7).
- Execution budget for writes is reserved inside the dispatch claim transaction (H§7).
- Exhaustion stops the run with an explicit typed failure and an event. Work already dispatched is
  verified or reconciled first. Exhaustion never skips reconciliation.
- Reservations are keyed so that a replayed activity does not double-reserve.

### 9.2 Defaults (to be confirmed by contract)

Defaults live in the contract revision, not in code. The defaults proposed for the reference workflow:
20 model calls, 12 steps, 3 replans, 2 retries per capability call, 1 repair per step, 1 concurrent
write, bounded read parallelism set per capability, wall time 30 minutes of active time (approval
waits excluded and bounded separately by approval expiry). These are proposals for FRD and the
contract schema to confirm.

## 10. Steering commands

Commands: `pause`, `resume`, `cancel`, `clarify`, `revise_goal`, `replan`, `revoke_capability`,
`adjust_budget` (H§5, INV-16). `POST /v1/runs/{id}/cancel` delegates to the same handler (H§10).

### 10.1 Handling path

1. Authenticate the caller and authorize the command type for this run and tenant. The tenant comes
   from identity, not the request body.
2. Check the expected run revision (If-Match or explicit field). A mismatch is 409 or 412.
3. Deduplicate on (tenant, run, command ID) in the durable command table. The same ID with a
   different body is a conflict.
4. In one transaction, persist the command and its outbox row.
5. Acknowledge to the caller only after that commit. The acknowledgement states `pending`.
6. The relay signals Temporal with the command ID and a reference. Never the raw payload.
7. The workflow schedules `apply_command` at the next safe boundary. The business transition and the
   per-run applied-command sequence advance atomically. Status becomes `applied`.
8. A late command never resurrects a terminal run (H§7).

Delivery acknowledgement from the outbox is not application acknowledgement. Both are exposed, and a
reconciler finds accepted-but-unapplied commands (H§7, T15).

### 10.2 Command effects

| Command | Applied when | Effect | Invalidation |
|---|---|---|---|
| `pause` | Next safe boundary: between activities, never inside the claim transaction | PAUSING, then PAUSED. No new dispatch after it is applied. In-flight read finishes. An already dispatched write is verified or reconciled. PAUSED is refused while an unhandled uncertain write would be hidden. Reconciliation obligation is kept | None. Resume rechecks everything |
| `resume` | When the run is PAUSED and the caller is authorized | Recheck current state, policy, activation, budget, then PLANNING or VALIDATING | Any envelope or proposal built before the pause is discarded if its version vector is stale |
| `cancel` | Safe boundary | CANCEL_REQUESTED. CANCELLED only after pending effects are resolved, otherwise NEEDS_RECONCILIATION. No rollback is implied | Pending approvals voided |
| `clarify` | When the run is waiting for clarification, or as unsolicited operator input at a safe boundary | Adds operator text to context as untrusted data. It does not change policy or capability set | Summaries that depended on the question are marked stale |
| `revise_goal` | Safe boundary | New goal revision | Plans, summaries and approvals depending on the old goal are invalidated (H§5) |
| `replan` | Safe boundary | New plan revision | Approvals bound to old plan revision are invalidated. Context rebuilt |
| `revoke_capability` | Safe boundary, but the allowed-set change is committed immediately | Capability removed from the run's allowed set. Revocation epoch incremented. No new dispatch of it after the command is applied. A dispatch already claimed may complete, then reconcile | Approvals and activations covering the capability are invalidated. Proposals in flight are invalid on return |
| `adjust_budget` | Safe boundary | Decreases take effect for all future reservations. Increases require authority up to the ceiling. Existing reservations are not clawed back | None |

Pending versus applied is shown to the operator (UI-M02). Applied means the business transition
committed, not that the signal was sent.

In-flight semantics follow H§7: revocation before an authorized claim blocks dispatch. After the claim,
the external operation may complete. The harness then stops further actions and reconciles. It does
not claim atomic revocation across the network.

Commands that arrive while a model call is in flight take effect when the call returns. The returned
proposal is checked against the new versions (section 11).

## 11. Stale inference and dependency changes

The envelope carries a dependency version vector (CTX-10). On return from the model, and again just
before dispatch, `check_envelope_current` compares it with current versions of: entity revisions used,
permissions and grants, contract revision, policy version and revocation epoch, plan revision, goal
revision, capability descriptors, activation fingerprint, model profile.

- Any difference: the proposal is discarded as stale, the usage is settled, context is rebuilt.
- The discard is recorded as an event with the changed dependency kind, not its values.
- A rebuild limit (default 3 per step) prevents livelock against a constantly changing entity. Beyond
  it the run goes to a visible waiting or failed state.
- Internal policy and privacy checks always use current authoritative facts, even if the summarized
  context was valid when created (H§6).
- The final-authorization step repeats the check regardless of earlier results (INV-04).

## 12. Execution ordering, serial writes and parallel reads

- P0 executes write steps serially within a run (H§5). One write in flight per run.
- Across runs, a resource reservation with fencing token (H§7) and external version preconditions
  guard conflicting writes. Where the external system has no fencing or version support, the harness
  declares the weaker guarantee and restricts the write. It does not promise to stop outside writers.
- Bounded parallel read steps are allowed only if the contract and the adapter both allow them and
  deterministic dependency checks pass. Their budget is reserved together (section 9).
- No agent swarms and no independent delegated controllers. A future specialist agent would use the
  same proposal port, validation and limits (H§5).

## 13. Model profile pinning and fallback

- Each run pins an immutable model profile and prompt version through its contract revision (H§6). The
  profile holds provider and model ID, capability flags, region, context limit, temperature, output cap,
  tokenizer or estimation strategy, cost metadata.
- No hidden switch. The gateway and the harness use the pinned profile only.
- Fallback is an explicit, pre-declared compatible profile with an allowed destination and a valid
  activation for the equivalent profile (H§12). If none exists the run pauses or fails with a typed
  reason.
- Switching profile requires revalidation. Model fallback is a P1 feature (H§1). In P0 the code path is
  absent. A missing profile fails explicitly (INV-20).
- A provider that cannot produce acceptable structured output returns MODEL_UNSUPPORTED. The harness
  does not loosen parsing (H§5).

## 14. Failure taxonomy

Names marked "H" are in the handoff. Others are working names, final in API_CONTRACTS (ERR).

| Failure | Origin | Harness handling | Run effect |
|---|---|---|---|
| MODEL_UNSUPPORTED (H) | Provider or profile cannot return acceptable structured output | No retry, no silent profile change, no loosened parsing | Step fails. Run FAILED, or paused if an approved equivalent profile exists and is activated |
| PROPOSAL_SCHEMA_INVALID | Validation step 1 to 5, 9, 12 | Bounded repair once, then deny or fail | DENIED or FAILED after repair |
| PROPOSAL_STALE | Step 7, 10, or dependency vector mismatch | Discard and rebuild context. Not counted as model fault | Back to PLANNING |
| PROPOSAL_NOT_AUTHORIZED | Capability not in allowed set, policy hard deny | No repair | DENIED. Connector receives zero calls (T07) |
| NO_PROGRESS | Fingerprint repeat | Replan once, then fail | FAILED |
| CONTEXT_BUDGET_EXCEEDED (H) | Context engine, mandatory facts do not fit | Decompose the step or stop. Never truncate mandatory facts | Step decomposed or FAILED |
| PRIVACY_BLOCKED | Privacy component error or prohibited data | Fail closed, no unfiltered fallback | Step fails. Safe counters only |
| BUDGET_EXHAUSTED | Any budget dimension | Stop explicitly, reconcile outstanding effects | FAILED, with outstanding effects in NEEDS_RECONCILIATION |
| MODEL_PROVIDER_UNAVAILABLE | Outage, 5xx, connection error, rate limit | Bounded retry with backoff within retry budget, circuit breaker per provider, then RETRY_WAIT or fail. No fake success (T19) | RETRY_WAIT, then FAILED |
| MODEL_TIMEOUT | Timeout reached | Usage treated as unknown (section 9). One bounded retry at most | RETRY_WAIT or FAILED |
| MODEL_OUTPUT_OVERSIZE | Output cap or byte limit hit | Treated as schema invalid. Not repaired by raising the cap | As schema invalid |
| ACTION_OUTCOME_UNKNOWN | Dispatch timeout, lost response, crash after claim | Never blind retry (INV-13). Reconcile | NEEDS_RECONCILIATION |
| DISPATCH_DENIED_AT_FINAL_CHECK | Final authorization changed result | No dispatch | DENIED or replan |

## 15. Requirements table

Row format follows the README: ID, requirement, source, verification, owner role. INV links are in the
last column.

| ID | Requirement | Source (H§) | Verification | Owner role | INV |
|---|---|---|---|---|---|
| HAR-01 | There MUST be one governed loop under Temporal. No other orchestrator or independent agent controller exists in the code base. | H§5, ADR-04 | T01, T05 | Backend | INV-02 |
| HAR-02 | Pi MUST be called through the lower-level model API only. Pi Agent Core MUST NOT be a dependency of the gateway. A dependency check in CI MUST fail if it is added. | ADR-03, H§5 | T01, T04, T28 | Backend | INV-01 |
| HAR-03 | The gateway MUST accept only the sanitized envelope and a pinned profile, validate size and schema, and reject unexpected fields. | H§9 | T04, T08 | Security | INV-01, INV-05 |
| HAR-04 | The gateway MUST have egress only to the configured model endpoint and no access to DB, Temporal, connectors or arbitrary URLs. | H§9, ADR-03 | T07, T21, T28 | Security | INV-01, INV-11 |
| HAR-05 | Calls to the gateway MUST be authenticated per request with a mutual or scoped service credential. | H§9 | T22 | Security | INV-11 |
| HAR-06 | Workflow code MUST be deterministic. All DB, model, I/O policy, randomness, external time and connector work MUST be in activities. | H§7 | T05 | Backend | INV-02 |
| HAR-07 | Workflow history and activity payloads MUST carry only opaque IDs and sanitized bounded results. | H§7 | T05, T08 | Backend | INV-03, INV-11 |
| HAR-08 | Model, read and write activities MUST run on separate bounded pools with tenant fair quotas and backpressure. | H§7 | T19, T24 | SRE | INV-17 |
| HAR-09 | Retry policy MUST be set per activity. A non-idempotent write MUST NOT be auto-retried after an unknown outcome. Retries MUST count against one retry budget. | H§7 | T12, T19 | Backend | INV-13, INV-17 |
| HAR-10 | A proposal MUST be one of propose_action, clarify, finish, replan. Free-form text MUST NOT be executed. | H§5 | T04 | Backend | INV-01 |
| HAR-11 | Actor, tenant, scope, risk, authority, action ID and budgets MUST be supplied by the server. A proposal containing them MUST be invalid. | H§5, H§9 | T04, T07 | Backend | INV-01, INV-04 |
| HAR-12 | Validation MUST forbid extra fields, forbid coercion of identifiers, bound lengths, and check run, plan revision, step and capability against current state. | H§5 | T04, T10 | Backend | INV-01 |
| HAR-13 | A `finish` response MUST NOT complete a run without independent verification of required outcomes. | H§5, H§7 | T03, T12 | Backend | INV-12 |
| HAR-14 | Repair MUST be bounded and counted against budgets. Policy denials MUST NOT be repaired. | H§5 | T04, T19 | Backend | INV-17 |
| HAR-15 | The harness MUST detect repeated proposal fingerprints and stop with a typed reason after a bounded number of repeats. | H§5 | T19 | Backend | INV-17 |
| HAR-16 | Budgets for model calls, tokens, cost, wall time, steps, retries, tool calls, parallelism and output bytes MUST be reserved before use and settled after. | H§5, H§6 | T19, T24 | Backend | INV-17 |
| HAR-17 | Unknown usage MUST be charged conservatively and cost recorded as unknown, never zero. | H§6, H§13 | T19 | Backend | INV-17 |
| HAR-18 | Budget exhaustion MUST stop the run explicitly and MUST NOT skip reconciliation. | H§5 | T19, T14 | Backend | INV-12, INV-17 |
| HAR-19 | The model MUST NOT change budgets, ceilings or policy. An operator increase MUST be within an authorized ceiling. | H§5, H§9 | T04, T09 | Security | INV-04, INV-17 |
| HAR-20 | Steering commands MUST be authenticated, revision-checked, deduplicated by command ID, committed with an outbox row, then acknowledged. | H§5, H§7 | T14, T15 | Backend | INV-16 |
| HAR-21 | The UI and API MUST expose pending versus applied for each command. Outbox delivery MUST NOT be reported as application. | H§5, H§7 | T14, T15, T20 | Backend, UI | INV-16 |
| HAR-22 | Commands MUST apply at safe boundaries. After pause, cancel or revoke is applied, no new write MUST be dispatched. | H§5, H§7 | T14 | Backend | INV-04, INV-12 |
| HAR-23 | `revise_goal`, `replan` and `revoke_capability` MUST invalidate dependent plans, summaries and approvals. | H§5 | T10, T14, T17 | Backend | INV-06, INV-10 |
| HAR-24 | A late or duplicate command MUST NOT resurrect a terminal run or apply twice. | H§7 | T15 | Backend | INV-16 |
| HAR-25 | Pause MUST NOT hide an unresolved uncertain write. Reconciliation obligation survives pause. | H§7 | T14 | Backend | INV-12 |
| HAR-26 | A model result whose envelope dependencies changed MUST be discarded and context rebuilt. | H§6 | T18, T10 | Backend | INV-05, INV-06 |
| HAR-27 | Policy and privacy checks MUST use current authoritative facts, not the summarized context. | H§6 | T18 | Backend | INV-04 |
| HAR-28 | Writes MUST be serial within a run in P0. Parallel reads MUST need explicit contract and adapter permission. | H§5 | T13 | Backend | INV-08 |
| HAR-29 | The model profile MUST be pinned per run. Fallback MUST be explicit, activated and revalidated. No silent switch. | H§5, H§6, H§12 | T17, T19 | Backend | INV-15 |
| HAR-30 | A provider without acceptable structured output MUST yield MODEL_UNSUPPORTED. Parsing MUST NOT be loosened. | H§5 | T04 | Backend | INV-01 |
| HAR-31 | Model outage, timeout, oversize or malformed output MUST end as a typed failure with no fake success. | H§14 | T19 | Backend | INV-20 |
| HAR-32 | Every dispatch MUST pass final authorization, intent record, claim and approval consumption before the adapter is called. | H§7 | T09, T12 | Backend | INV-04, INV-09 |
| HAR-33 | Restart between receipt and progress signal MUST re-read the receipt and MUST NOT redispatch a verified action. | H§7 | T05, T12 | Backend | INV-12, INV-13 |
| HAR-34 | The harness MUST write no hidden reasoning. Only a short justification, labelled as model-provided, is stored. | H§5, H§13 | T08 | Backend | INV-05 |
| HAR-35 | Continue-As-New MUST occur only at a safe checkpoint and MUST carry pending command and dedupe references and the stable run ID. | H§7 | T05, T15 | Backend | INV-02, INV-16 |
| HAR-36 | Shadow and dry-run modes MUST expose no write capability to the harness, and a malicious write proposal MUST be denied. | H§4 RF-03 | T16 | Backend | INV-14 |

## Open issues for review

1. H§5 lists `proposal_id` as a proposal field without saying who issues it. This document assumes the
   server issues it in the envelope and the model echoes it. Owner to confirm (API_CONTRACTS schema).
2. H§5 sets budget dimensions but no default values or repair limits. Section 9.2 and section 7.1
   propose defaults. FRD or contract schema must confirm. H§5 says "request increase within authorized
   ceilings" without naming who authorizes the increase.
3. H§2 (ADR-03), H§3 and H§16 call the same component "Pi model gateway", "reasoning-worker" and
   "internal Node reasoning worker" (H§2 physical topology). One name should be chosen in HLD.
4. H§1 puts model fallback in P1, while H§5 and H§12 describe fallback to an "approved equivalent
   profile" without a P0/P1 tag. This document treats fallback as P1 and absent in P0.
5. H§7 says an action's idempotent retry "reuses the logical action ID". It does not say whether a
   Temporal-level retry of `dispatch_action` is allowed. This document disables Temporal retries for
   `dispatch_action` and drives retries through `RETRY_WAIT` so authorization is rechecked. LLD (DSP)
   must confirm.
6. H§16 phase 0 lists Pi, Temporal, DB, file/SQL/REST and hosting spikes but does not list MCP or
   Presidio. README adds them (SPK-04, SPK-05). Alignment needed.
7. Error code names other than MODEL_UNSUPPORTED and CONTEXT_BUDGET_EXCEEDED are working names (section
   14). API_CONTRACTS owns the final names.
8. H§5 allows "bounded parallel read steps". The bound is not specified. It must come from the
   capability descriptor concurrency limit (H§8).
9. Test IDs are limited to T01..T28. Finer cases (for example "second repair refused") need names in
   TEST_STRATEGY.

## Cross-references

- Source: H§1, H§2 (ADR-03, ADR-04), H§3 (ModelGateway, Planner ports), H§5, H§6, H§7, H§8, H§9, H§12, H§13, H§14.
- [README.md](README.md): INV-01, INV-02, INV-04, INV-05, INV-06, INV-08, INV-09, INV-10, INV-11, INV-12, INV-13, INV-14, INV-15, INV-16, INV-17, INV-19, INV-20.
- [CONTEXT_ENGINE.md](CONTEXT_ENGINE.md): envelope, dependency version vector, budgets (CTX).
- [SECURITY.md](SECURITY.md): gateway isolation, service authentication, prompt injection (SEC, THR).
- [API_CONTRACTS.md](API_CONTRACTS.md): proposal schema, ERR codes, PORT signatures.
- LLD.md: STM, DSP (state machine, dispatch protocol, outbox). DATA_MODEL.md: DATA (budget counters, commands).
- TEST_STRATEGY.md: T01..T28. TRD.md: SPK-01, SPK-02, SPK-07.

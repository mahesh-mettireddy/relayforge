# Round B review B1: architecture and runtime (deterministic execution mode)

| Field | Value |
|---|---|
| Reviewer | B1 |
| Persona | Design Critic Goldfish (`tools/egm-up/agents/design_critic.md`) |
| Mode | REVIEW |
| Standard | `tools/egm-up/resources/document_standards/implementation-readiness-standard.md` (zero-decision rule, test plan) |
| EGM revision | a05c9c7c53e92188ba2c10f8f63a59eab19a2572 |
| Reviewed SHA | 4b26605a029d340fc307eb4127255c41c997be79 (`git -C /projects/sandbox/wt/review-b rev-parse HEAD`) |
| Independence | Fresh-context Kiro reviewer subagent with no author conversation, scoped inputs |
| Perspective | Architecture boundaries, deterministic execution mode, state persistence, idempotency and recovery |

Paths below are relative to `backend/src/relayforge/` unless they start with `docs/` or `pyproject`.
Scope read: ADR-29 and ADR-22 in `docs/ADR.md`, `.kiro/steering/*.md`, import-linter contracts in
`backend/pyproject.toml:96-170`, `worker/workflows/run.py`, `worker/activities/{deterministic,shadow_binding,
shadow_privacy,validation_local,run_lifecycle,run_commands,run_db}.py`, `application/shadow/{plan,service}.py`,
`infrastructure/shadow/store.py`, `entrypoints/worker.py`, `worker/registry.py`. I did not run the test suite or
`lint-imports` (not installed in the worktree), so no finding below rests on a test run. `application/shadow/compare.py`
and the LLD run-workflow sections were not read in full; no verdict is given on them. `docs/LLD.md` was not compared with the code.

## Severity counts

Blocker 0, Major 8, Nit 3.

## What holds (short)

Workflow code (`worker/workflows/run.py`) does no I/O. Payloads are ids and codes. The new branch sits behind
`workflow.patched("run-deterministic-plan")` at one call site (`run.py:391`). The import-linter layers contract
matches the steering file. Artifact ids derive from (tenant, run, name) with `ON CONFLICT DO NOTHING`
(`infrastructure/shadow/store.py:64-90`). Event and audit rows are written once per `transition_keys` row in the same
transaction (`deterministic.py:99-109`). Each step reloads the binding, and a bound capability must be READ
(`shadow_binding.py:88-89`). The write gate stays closed in the composition root (`entrypoints/worker.py:148-162`).

## Findings

### B1-01 Major. A contract that declares `execution_mode: deterministic` silently discards its planner steps and AI settings

- Evidence: `application/shadow/plan.py:73-79` selects the mode on `execution_mode` alone. `parse_plan`
  (`plan.py:82-156`) never looks at `step_graph.steps`, `context`, the contract's `approval_policy`,
  `evaluation_requirements` or non-READ `capability_ids`. `infrastructure/db/contract_store.py:633-664` validates
  `steps` and the deterministic block independently and does not reject their coexistence. The API schema
  (`api/schemas_contracts.py:139-144`) allows both fields on one `StepGraph`. `shadow_binding.py:86-87` skips every
  contract capability that is not one of the three named roles, so a WRITE capability in the contract is ignored,
  not refused. ADR-29 decision 1 says "A contract that needs AI planning is never turned into a deterministic one",
  but the code has no marker for "needs AI planning" and enforces nothing.
- Counterexample: publish a revision whose `step_graph` has `steps: [{step_key: "draft", ...model-planned...},
  {step_key: "send", capability_ids: [<WRITE cap>], ...}]` plus `execution_mode: "deterministic"` and a valid block.
  `RunWorkflow` takes the deterministic branch (`run.py:391-394`), runs INPUTS, COMPUTE and COMPARE, and completes the run
  as AGREEMENT. The model step and the approval step never run, and nothing records that they were dropped.
  Any holder of `contract:publish` can turn a planner contract into a model-free one by adding one field.
- Failed requirement: ADR-29 decision 1; ADR-22 (write capability must not be bypassed); fail-closed on unsupported configuration.
- Proposed fix: in `parse_plan` and in the `ContractStore` check, reject a deterministic graph that has any `steps`,
  or any capability in the contract whose effect class is not READ, with `DETERMINISTIC_PLAN_INVALID`
  (reason `MIXED_MODE`). Make `load_binding` refuse a contract revision that has a non-READ capability with `CAPABILITY_NOT_READ`
  (the current `continue` at line 87 hides it).
- Acceptance test: unit test on `parse_plan` and a `ContractStore` publish test: a graph with `execution_mode: deterministic`
  and one `steps` entry gives 422 `DETERMINISTIC_PLAN_INVALID`; same for a contract that lists a WRITE capability.
  A run of such a revision published before the fix fails with `CAPABILITY_NOT_READ` and never reaches `run.finish`.
- Confidence: confirmed by reading the code paths cited.

### B1-02 Major. The explanation step is not idempotent: a retry repeats the model call and writes a second artifact

- Evidence: `shadow_explain.py` `_record` uses `artifact_id = uuid.uuid4()` and a plain `INSERT` with no existence
  check. `DeterministicActivities.explain` (`deterministic.py:450-515`) calls `self._explain.run(...)` outside any
  transaction and records the step state only afterwards in `finish`. The model call and the artifact insert therefore
  commit before the step leaves ACTIVE. `begin` accepts an ACTIVE step again (`deterministic.py:461`).
  ADR-29 decision 4 says every output is an artifact with a deterministic id.
- Counterexample: the worker is killed (or the 120 s `_PLANNER_TIMEOUT` expires) after `_record` commits and before
  `finish`. Temporal retries `run.deterministic_explain`. `begin` finds the step ACTIVE, a second model call is
  made, and a second `shadow_explanation` artifact with a different id is stored. The run now has two advisory
  explanations that may disagree, and the model-call count exceeds the reservation of 1.
- Failed requirement: ADR-29 decision 4 (idempotent persistence); persistence idempotency across retries and restarts.
- Proposed fix: write the explanation through `put_artifact(name="explanation")` (id derived from tenant, run, name), and
  check `get_artifact(...,"explanation")` at the start of `explain` before calling the model.
- Acceptance test: integration test that runs `explain` twice for one step id (second call after the first committed
  its artifact but before `finish`); assert one artifact, one model call, and the step ends DONE.
- Confidence: confirmed for the duplicate artifact; the second model call follows from `begin` accepting ACTIVE.

### B1-03 Major. An unhandled exception in a deterministic step retries forever and blocks pause, cancel and the deadline

- Evidence: `DeterministicStepExecutor.execute` catches only `BindingRefused` and `ForgeError`
  (`deterministic.py:146-152`). Other failures propagate: `ArtifactCorrupt` (`store.py:61,87`; no handler anywhere in
  `worker/`), `KeyError` from `left.doc["data"]["text"]` and `ledger.doc["data"]["rows"]` (`deterministic.py:224`),
  `StopIteration` from `next(...)` at line 213, and `StopIteration`/`AssertionError` in `_replay`. The workflow calls
  `run.execute_step` through `_call` with `_DB_RETRY` (`run.py:114-117, 305-308`), which has no `maximum_attempts`.
  Pause, cancel, deadline and budget are applied only in the loop top (`run.py:337-346`), which cannot run while one
  `execute_activity` is retrying.
- Counterexample 1: an artifact row is moved out of `ACTIVE` by retention or erasure after INPUTS ran. `get_artifact`
  filters `state = 'ACTIVE'`, so `put_artifact` hits `ON CONFLICT DO NOTHING`, then `get_artifact` returns None and raises
  `ArtifactCorrupt` (`store.py:78-80`). The step retries every 30 s without end. The operator's CANCEL command stays
  PERSISTED and `run_deadline` is never evaluated.
- Counterexample 2: a file adapter result that lacks `text` (for example a filter that returns `sanitized` data with another shape)
  raises `KeyError` at `deterministic.py:224` on every attempt.
- Failed requirement: pause, cancel and budget at boundaries; fail-closed with a typed code; ADR-29 decision 5.
- Proposed fix: in `execute`, catch `ArtifactCorrupt`, `KeyError`, `TypeError`, `ValueError` and map them to
  typed `ReadStepResult(False, "ARTIFACT_CORRUPT" | "STORED_INPUT_INVALID")`. Give `run.execute_step` and `run.deterministic_plan` a
  retry policy with `maximum_attempts` and `non_retryable_error_types` for these types, so a deterministic fault
  ends the run FAILED.
- Acceptance test: unit test that makes `get_artifact` raise `ArtifactCorrupt` and asserts the step result is
  `ARTIFACT_CORRUPT` and the run ends FAILED. Journey test: send CANCEL while a step is failing with a stored-data fault; the run ends CANCELLED.
- Confidence: confirmed for the missing handlers and the unbounded policy; the triggers are realistic but I did not execute them.

### B1-04 Major. Tool-call and output budgets are undercounted for multi-read steps

- Evidence: `run_lifecycle.py:326` reserves `TOOL_CALLS` 1 per READ step and settles 1 (`run_lifecycle.py:360`). The INPUTS step
  makes four `forge.read` calls (`deterministic.py:158-176`) and COMPUTE makes one. Four reads count as one tool call.
  `OUTPUT_BYTES` is settled only after the step returns (`run_lifecycle.py:361-362`) and only when `result.ok`
  (a FAILED INCONCLUSIVE report carries `size`, but the settle happens in the same block, so check at runtime).
- Counterexample: a run created with `TOOL_CALLS` limit 2 completes INPUTS (4 reads) and COMPUTE (1 read) and finishes
  AGREEMENT, with 5 reads against a limit of 2. `enforce_limits` sees consumed = 2 and does not fail the run.
- Failed requirement: budgets enforced at boundaries (the run's own `budgets` contract); ADR-29 decision 2 ("reservation, settlement ... are those of every run").
- Proposed fix: reserve `TOOL_CALLS` equal to the number of reads the role performs (4 for INPUTS, 1 for COMPUTE, 0 for COMPARE), keyed by step id; or reserve per read inside the executor.
- Acceptance test: integration test with `TOOL_CALLS` = 3: the run fails `BUDGET_EXHAUSTED` before the fourth read of INPUTS is stored.
- Confidence: confirmed for the count; the effect on `enforce_limits` follows from the settle code.

### B1-05 Major. The privacy filter exempts any field named `source`, `spec`, `counts`, `entries`, `sha256` or `result_sha256` from PII scanning

- Evidence: `shadow_privacy.py:37` defines `STRUCTURAL`, and `__init__` merges it into the exact set (line 68). `_walk`
  (line 70-76) returns the whole value unscanned when the key is in that set, at any depth. CSV cells are skipped by header name (lines 99-103).
  The check at line 126 means this path is active as soon as the contract declares any `exact_fields`. The
  contract author never sees these names; ADR-29 decision 6 says an operator reviews the declared list only.
- Counterexample: the approved query returns rows such as `{"trade_ref": "T1", "amount": "10.00", "spec": "call Jane Doe on 555-0100"}`,
  or the settlement CSV has a header `source`. With `exact_fields: ["trade_ref","amount","currency"]` those cells are stored in
  `artifacts` and passed to COMPUTE unmasked. With empty `exact_fields` the same data is scanned.
  The `entries` key also exempts the whole matched-record structure of the candidate, which echoes input rows.
- Failed requirement: INV-05 (output privacy filter on every read); ADR-29 decision 6 ("declared exact fields are the narrowest exception").
- Proposed fix: apply the structural exemption only to the known top-level keys of the adapter result envelope
  (depth 0 for `sha256`, `source`, `result_sha256`; the `counts` object of the match result), not to any nested key or
  CSV/JSON column. Reject a CSV header or ledger column that collides with a structural name unless the contract lists it in `exact_fields`.
- Acceptance test: `tests/unit/worker/test_shadow_privacy.py`: a ledger row with a nested `spec` value containing a phone number and a CSV with
  a `source` column both reach the inner filter and are masked (the comparison is INCONCLUSIVE `INPUT_ALTERED`).
- Confidence: confirmed by reading `_walk` and `__init__`.

### B1-06 Major. Derived artifacts are stored as CONFIDENTIAL whatever the input classification

- Evidence: INPUTS uses `strictest(_classification(cap))` (`deterministic.py:177`). The candidate (`deterministic.py:240`) and
  the comparison report (`deterministic.py:286`) are written with the literal `"CONFIDENTIAL"`. `_classification`
  defaults to RESTRICTED when the manifest declares none (`deterministic.py:323-325`), and the `strictest` helper in
  `store.py:41-42` exists for this purpose but is not used for derived outputs. The report holds disagreement rows (keys and amounts from the ledger).
- Counterexample: the ledger connector manifest declares `data_classification: RESTRICTED`. `input.ledger` is stored RESTRICTED. The candidate
  (which contains `result` with matched ledger rows) and the report are stored CONFIDENTIAL, so a principal cleared only for CONFIDENTIAL reads RESTRICTED
  content through the derived artifacts. The explain step also forwards that report to a model profile.
- Failed requirement: artifact sensitivity must be at least the strictest input (INV-05, SECURITY data classification).
- Proposed fix: compute `strictest(*input classifications)` from the stored `input.*` artifacts (or the bound capabilities) and use it for CANDIDATE and REPORT.
- Acceptance test: integration test with a RESTRICTED ledger manifest: all four `input.*` artifacts, `candidate` and `comparison.report` have `sensitivity = 'RESTRICTED'`.
- Confidence: confirmed.

### B1-07 Major. A failure of the optional explanation activity can fail the workflow and strand the run in PLANNING

- Evidence: `_deterministic` awaits `DETERMINISTIC_EXPLAIN` with `_PLANNER_RETRY` (3 attempts) and no `try/except`
  (`run.py:446-454`). The activity wraps `PlannerActivities.plan`, which talks to the gateway; any raised transport or
  database error becomes an `ActivityError` after the third attempt. The error leaves `RunWorkflow.run`, so the workflow
  execution fails while `runs.status` is still PLANNING with a finished report and an ACTIVE PLAN step. ADR-29 decision 7 says the step is advisory,
  "never changes the outcome", and an unavailable model ends SKIPPED. The skip path exists only for typed outcomes, not for raised errors.
- Counterexample: the gateway returns a connection error that `PlannerActivities.plan` does not turn into `MODEL_UNAVAILABLE`.
  After three attempts the workflow fails. The run row never reaches COMPLETED, although the deterministic verdict is stored.
  Recovery then depends on `RunRecoveryWorkflow`, which is outside this scope. I did not verify whether it restarts a run whose workflow already failed (possible).
- Failed requirement: ADR-29 decision 7; recovery.
- Proposed fix: catch `ActivityError` around the explain call in `_deterministic` and call a `run.skip_explain` activity (or reuse `run.deterministic_explain` with a `force_skip` flag)
  that marks the step SKIPPED with `EXPLANATION_UNAVAILABLE`, then continue to `run.finish`. This changes workflow commands, so it needs a new patch id.
- Acceptance test: Temporal test environment with the gateway client raising on every call: the run ends COMPLETED with the explain step SKIPPED and an audit row `shadow.explanation` with `status=EXPLANATION_UNAVAILABLE`.
  Add a replay test with a history recorded before the patch.
- Confidence: likely (depends on which exceptions `PlannerActivities.plan` raises; I did not trace every path).

### B1-08 Major. FILE validation row-limit check proves nothing about the real adapter

- Evidence: `validation_local.py:185-199` builds a new `FileReadAdapter(..., max_bytes=1)` and passes the check
  when that adapter refuses. The real adapter's `max_bytes` from the manifest is never exercised.
  The module docstring says validation uses "the same policy path as a run", but the target registers `_ValidationPolicies([_rule(...)])`
  (`validation_local.py:97-98`), a rule built for the validation call, not the run's `PinnedPolicy`.
  `shadow_binding.py:92` treats VALIDATED and SHADOW_READY as the only usable states, so these checks gate real runs.
- Counterexample: a FILE manifest with `max_bytes: 1000000000` passes `row_limit`, because the check constructs its own 1-byte adapter. The revision reaches SHADOW_READY with an unreasonable limit.
- Failed requirement: evaluation integrity of the validation gate (ADR-29 decision 8, "every required check against the real adapter").
- Proposed fix: probe the real adapter: compare the manifest `max_bytes` with a documented ceiling and fail when it is missing or above it, and read a sample generated to exceed the limit when the root allows. Correct the docstring about the policy path.
- Acceptance test: validation test with a manifest `max_bytes` above the ceiling gives `row_limit` FAILED; a manifest without `max_bytes` gives NOT_RUN.
- Confidence: confirmed for the code; the ceiling policy is a decision for the owner.

### B1-09 Nit. Explanation step skips the binding reload

`DeterministicActivities.explain` (`deterministic.py:450-515`) never calls `load_binding`. A revoked capability, REVOKED dependency, or inactive requester is not seen
before the report is sent to the model. The planner pipeline may re-check some of this (context stale checks); I did not trace it. Possible. Fix: call `load_binding` in `begin` and skip with the binding's code. Test: revoke the requester after COMPARE; the explain step ends SKIPPED without a model call.

### B1-10 Nit. Deterministic worker code reaches into private members of `run_lifecycle`

`deterministic.py:56` imports `_try_reserve` and calls `RunActivities._mark` and `RunActivities._settle_plan` (lines 465-503). `ROLE_KEY` is defined in both `run_lifecycle.py:103` and `deterministic.py:73`. A rename in one file breaks the other without a type error for the constant.
Fix: expose a small public step-state module in `worker/activities` and define `ROLE_KEY` once. Test: import-level unit test that both modules use the same constant. Confirmed.

### B1-11 Nit. Workflow header says the module imports nothing from infrastructure

`worker/workflows/run.py:6-7` states that, while `run.py:56-62` imports `relayforge.worker.activities.dispatch` under `imports_passed_through`. The import-linter contract (`pyproject.toml:165-170`) sets `allow_indirect_imports = true`, so the contract passes even when `dispatch` pulls in infrastructure transitively. I did not trace the `dispatch` imports. Possible. Fix: move `DISPATCH_ACTIVITY`, `DispatchInput`, `DispatchOutput` to a pure `worker/contracts` module, or set `allow_indirect_imports = false` for this contract. Test: `lint-imports` with the stricter contract passes.

## Replay and patch notes (no finding)

The new `workflow.patched` call is reached only after `run.next_step` finds no step (`run.py:385-394`). A history recorded before the marker replays on the planner branch.
A run that started on the old code, called `run.begin_plan` once and then retried will reach the marker on live execution and fail closed with `DETERMINISTIC_PLAN_CONFLICT` (`deterministic.py:430`) if its contract is deterministic. That outcome is fail-closed and typed, so I did not raise it. B1-07's fix needs its own patch id and replay fixture (`tests/fixtures/histories`).

## Verdict

**FAIL.** Eight Major findings (B1-01 to B1-08) and no Blocker. PASS needs no Blocker and no Major.
The most important are B1-01 (a deterministic declaration can silently drop AI and write steps), B1-03 (a stored-data fault blocks cancel and the deadline) and B1-05 (the privacy exemption by field name).

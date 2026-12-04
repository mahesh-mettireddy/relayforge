# Governed workflow wiring: decisions, interface requests and open items

Branch `feat/governed-wiring`. Nothing outside the files this branch owns was changed. No migration, `deploy/**`,
`.github/**` or `frontend/**` file was edited. Every request below names its owner.

## What is wired

| Area | Where | Evidence |
|---|---|---|
| Activation enforced in the DSP-03 claim transaction (INV-15, EVAL-25). `require_active_activation` runs inside the claim savepoint after the approval is consumed and before the reservation. A refusal rolls the consumption back and denies the action (`ACTIVATION_REQUIRED`, `ACTIVATION_STALE`). Its `revocation_epoch` is stored as `claim_epoch`. | `worker/activities/dispatch_db.py` `_require_activation` | `tests/reliability/dispatch/test_activation_at_claim.py` (valid epoch, revoked before claim, STALE without a sweep, expired, revoked after the claim) |
| `EvalRunWorkflow` (relay kind `START_EVAL_RUN`), `ActionReconciliationWorkflow` (`START_RECONCILIATION`), `ActivationSweepWorkflow` (Temporal Schedule `rf-activation-sweep`) | `worker/workflows/{eval_run,action_reconciliation,activation_sweep}.py`, `worker/schedule.py`, `worker/registry.py`, `entrypoints/worker.py` | `tests/integration/evaluation/test_governed_workflows.py`, `tests/reliability/dispatch/test_action_reconciliation_workflow.py`, `tests/unit/entrypoints/test_worker_composition.py` |
| Write capability gate (ADR-22, TASK-41) | `forge/write_gate.py`, `scripts/ci/check_write_gate.py`, `docs/interface-requests/task-41-gate.patch` | `tests/unit/forge/test_write_gate.py`, `tests/ci/test_write_gate_check.py` |
| API: policies, privacy policies, approvals, evaluations, activations (16 operations) | `api/governance.py`, `api/schemas_governance.py`, `infrastructure/db/{policy,approval_api,eval_api,activation_api}_store.py` | `tests/contract/test_api_conformance.py`, `tests/integration/api/test_governance_*.py` |

Operation IDs: `api_034 api_035 api_036 api_037` (policy, privacy policy), `api_050 api_051 api_052 api_053`
(approvals), `api_060 api_061 api_062 api_063 api_064` (evaluations), `api_070 api_071 api_072` (activations).

## Write capability: still unregistered

* `dispatch.action` is registered only when `build_registry` receives a `GateResult` that is open for the whole
  required list (T09, T12, T13, T14, T16, T17, T22). `dispatch.reconcile` and `dispatch.reconcile_request` read and
  verify only and are always registered.
* The worker's executor has no write adapter and no policy evaluator (`_NoWriteAdapter`, `_NoPolicy`). A worker
  started with `RELAYFORGE_ENABLE_WRITE_CAPABILITY=1` stops with `WriteGateClosed` while any required row is not
  VERIFIED with a run URL in `RELAYFORGE_WRITE_GATE_EVIDENCE_FILE`. With an open gate it still stops with a
  `ConfigError` until a production policy evaluator and write adapter are bound. No production path can dispatch.
* **Request (SRE)**: apply `task-41-gate.patch` (adds `scripts/ci/check_write_gate.py` to the ci-fast docs step). The
  script fails when a file under `deploy/` sets `RELAYFORGE_ENABLE_WRITE_CAPABILITY` truthy while the gate is closed.
* **Request (backend owner of TASK-31/TASK-36)**: bind a production `PolicyEvaluator` and the write adapter in
  `entrypoints/worker.py` `resolve_write_gate` once the gate can open.
* Reconcile-only mode: the worker binds no reconciler or verifier adapter, so a look-up ends as
  `NO_TRUSTWORTHY_LOOKUP` (REC-03). An authorized attestation still resolves an unknown outcome.

## Worker configuration (deploy owner, SRE)

* `pg_grader` secret file (role `rf_grader`) is required. The worker fails at start with a message naming the file when
  it is missing. Only the evaluation activity's grading store receives it (EVAL-06).
* `RELAYFORGE_EVAL_BASELINE_SCRIPT` and `RELAYFORGE_EVAL_BASELINE_FORMAT_FILE` name the customer's baseline process
  and its category map (OI-12). Without them a run fails explicitly with `ConfigError` when a case needs the baseline.
* `RELAYFORGE_ACTIVATION_SWEEP_INTERVAL_SECONDS` (default 60) and `RELAYFORGE_ACTIVATION_SWEEP_TENANTS` (optional).
* **Request (schema owner)**: `rf_worker` cannot list tenants (`tenants` and `activations` are tenant isolated), so the
  sweep cannot discover tenants from the database. Add a narrow discovery policy or view (tenant ids with an ACTIVE or
  STALE activation, like `sweep_discovery` on `reconcile_queue`). Until then set
  `RELAYFORGE_ACTIVATION_SWEEP_TENANTS`; without it the activity logs a warning each tick and sweeps nobody. The
  effective status check at the claim does not depend on the sweep.
* API process: `RELAYFORGE_EVAL_THRESHOLDS_FILE` (the owner's declared thresholds) and `RELAYFORGE_APP_VERSION`.
  Without the file `POST /v1/eval-runs` answers 503 `SERVICE_UNAVAILABLE`.

## API decisions the contract leaves open (DOC_DECISION_NEEDED)

1. **Dataset case input.** `input_artifact_id` names an `application/json` artifact holding the case definition
   document of the dataset format (category, executor, eligible, expected_outcome_class, snapshot, tolerance). The
   request supplies key, split, adversarial and `expected`. `assertions` become the expected reason codes.
   `artifact_id` names an artifact holding `{"cases": [...]}`.
2. **Counts.** `rf_api` cannot read holdout rows, so case and holdout counts are written into the dataset provenance
   under `_relayforge_counts` at creation (part of the content hash) and are not returned in `provenance`.
3. **Run kinds.** Only `OFFLINE` runs execute. Other kinds, `baseline_run_id` and `snapshot_ref` answer 422. A run
   covers both splits, so HOLDOUT evidence exists for activation. The thresholds are deployment configuration.
4. **Run summary.** `EvalSummary` has no verdict field. The verdict and its reasons are the first entries of
   `known_limitations` (`VERDICT:<verdict>`, `REASON:<code>`).
5. **Policy and privacy versions** are created `APPROVED`: the contract has no approval route. Nothing is live until a
   contract revision binds the version and an independent approver activates it. The base is an explicit
   `base_version_no`; a stale base is 409 `REVISION_CONFLICT`.
6. **Activation.** An activation covers every capability of the contract revision and live mode only. A request
   naming other capabilities or modes is 422. Evidence rules (passing HOLDOUT run, author different from activator,
   complete current vector) are the store's and answer 422 `EVIDENCE_INCOMPLETE`.
7. **Audit events.** The stores keep their own events (`approval.approved`, `approval.rejected`, `approval.revoked`,
   `activation.published`, `activation.revoked`). The API adds `*.accepted` and `*.refused` rows (reason code) next to
   them, and `approval.review_viewed` for the review read.
8. **Approval transaction.** `PgApprovalStore` commits on its own connection, so the idempotency key row and the
   decision are not one transaction (a crash between them leaves the decision applied and the key unclaimed; the
   retry then gets 409 `APPROVAL_NOT_PENDING`, never a second decision). Activation and evaluation writes share the
   key's transaction.
9. **Error codes** added to `STATUS_FOR_CODE`: `SELF_APPROVAL_FORBIDDEN` 403, `APPROVAL_STALE`, `APPROVAL_EXPIRED`,
   `APPROVAL_NOT_PENDING`, `APPROVAL_HASH_MISMATCH`, `ACTIVATION_EXPIRED`, `CONNECTOR_NOT_VALIDATED` 409,
   `EVIDENCE_INCOMPLETE` 422, as in API_CONTRACTS section on errors.

## Not done

* **API-055 `POST /v1/actions/{id}/reconcile`** is not implemented. `ActionReconciliationWorkflow` is ready for its
  `START_RECONCILIATION` outbox row: subject `ACTION`, `subject_id` the action, `run_id` set (the workflow refuses a
  start without it), `ref_id` the `reconciliations` row, workflow ID `recon:<tenant>:<action_id>:<n>` (D-A18).
* **TASK-45 observability: NOT_STARTED.** ADR-08 is accepted, but no OpenTelemetry package is a declared, pinned
  dependency: TRD section on dependencies marks the API, SDK, exporter and instrumentation versions "pin in SPK-08"
  (observability overhead not yet measured) and the instrumentation package names "to be confirmed". Only
  `opentelemetry-api` is present, transitively through FastAPI. Adding tracing hooks would need a new dependency
  decision, so no code was added. Owner: SPK-08, then TASK-45.
  Update (W3): versions are now pinned in the optional `telemetry` extra and `relayforge.infrastructure.telemetry`
  provides the no-op default, the attribute allowlist and the degraded-telemetry signal. Entrypoint wiring
  (`setup_telemetry()`, `instrument_fastapi(app, telemetry)`, health or operations exposure of `status()`) is not done yet.
* **Shadow and context suites** need the reasoning-worker build; see the verification notes of the final report.

# TASK-28 and TASK-37: interface requests and contracts

Owner of this file: the TASK-28/37 branch. Everything below is a request to the owner of the named area. Nothing
here was changed outside the files this task owns.

## Enforcement function for the executor (feat/task-34-executor, DSP-03)

```python
# relayforge.infrastructure.activation
def require_active_activation(
    uow: psycopg.Connection,        # open transaction, app.tenant_id already set to tenant_id (same convention as infrastructure.dispatch)
    tenant_id: UUID,
    contract_revision_id: UUID,
    mode: str,                      # "live" requires an activation. "shadow" and "dry_run" return None
    *, now: datetime | None = None,
) -> ActiveActivation | None        # ActiveActivation(activation_id, manifest_hash, revocation_epoch, expires_at)
```

* Read-only. It opens no transaction and writes nothing, so a refusal can roll the claim back.
* Takes `FOR SHARE` on the activation row. A concurrent revoke waits for the claim transaction, so a revoke
  committed before the claim refuses it and a revoke after the claim does not touch the claimed action (EVAL-25).
* Raises `ActivationRequired` (no activation names the contract revision) or `ActivationStale` (none is effective:
  REVOKED, EXPIRED, STALE, a bound revision or fingerprint changed, the revocation epoch changed, evidence malformed,
  or the transaction is not scoped to `tenant_id`). Both are `relayforge.domain.errors` types with API error codes.
* The effective status is recomputed from authoritative tables on every call (INV-15). It never trusts the stored
  status alone and never reads a projection.
* Call it in the DSP-03 transaction (step 1) and in admission. Store `revocation_epoch` as `claim_epoch`.

Related entry points (rf_api): `PgActivationStore.publish`, `.revoke`, `.record_dependency_change`.
rf_worker: `PgActivationStore(..., bump_revision=False).sweep`.

## Requests

1. **Publishers must call `record_dependency_change`** (API handlers for connector revisions, policy, privacy,
   model profile, prompt, capability and contract publication). It advances `dependency_versions`, revokes
   dependent approvals, marks affected activations STALE with the changed fields and signals live runs, in one
   transaction. Handlers that only update `dependency_versions` are still safe (the effective check refuses at once)
   but leave the stored status and dependents for the sweep.
2. **Dependency key convention** (`dependency_versions`): CONTRACT = contracts.id, CONNECTOR = connector_instances.id,
   CAPABILITY = capabilities.id, MODEL_PROFILE, PROMPT, POLICY, PRIVACY = id of the bound version row; the revision
   number is the contract revision number, connector revision number, capability version or version number.
   Publication creates these rows. An activation is refused (`IncompleteDependencyVector`) if one is missing.
3. **Worker sweep schedule**: run `PgActivationStore.sweep(ctx)` per tenant on a schedule (expiry, drift,
   unprocessed `invalidation_log`, context envelopes). It needs a registration in `worker/registry.py` and
   `worker/schedule.py`, which this task does not own.
4. **EvalRunWorkflow** (`START_EVAL_RUN` is already a relay start kind): register `worker.activities.eval_run`
   (`EvalActivities`, activity `eval.run_cases`) and a workflow, and have API-062 insert the outbox row. The
   activity must be composed with three connection factories: rf_worker (`PgRunLifecycle`), rf_grader
   (`PgGradingStore`) and a baseline provider (OI-12, the customer's process, never a RelayForge reimplementation).
   The grader credential must exist only in that process (EVAL-06, OI-11).
5. **API handlers** (api/** is owned elsewhere): API-061 `PgEvalAdmin.register_dataset`, API-062
   `PgEvalAdmin.create_run`, API-064 report from `eval_runs.summary`, API-071 `publish`, API-072 `revoke`.
   Holdout expected outcomes never appear in a response outside the grader path (EVAL-33).
6. **Schema gaps (no migration was edited)**
   * `eval_results.outcome` has no `UNKNOWN` or `SKIPPED`. A case the grader cannot decide is stored as `ERROR`
     (reason `NO_INDEPENDENT_EXPECTED`, `EXPECTED_INCONSISTENT`, `GRADER_ERROR`). Cases that need components outside
     the shadow path are not stored as results and are listed under `skipped` in the report.
   * `eval_runs.state` has no BLOCKED value. A run with an undefined threshold ends `COMPLETED` with
     `summary.decision_inputs.verdict = BLOCKED_THRESHOLD_UNDEFINED`. Activation recomputes the verdict from the stored
     results and the frozen thresholds and never trusts the summary.
   * `activations.status` has no `INVALIDATED`. `STALE` is used, which the LLD state machine already defines.
   * rf_worker has no UPDATE on `activations.revision` and `updated_at`, so the sweep changes status with a
     compare-and-set on the previous revision and does not bump it. Grant `revision, updated_at` to rf_worker if a
     revision bump on STALE and EXPIRED is wanted (STM-V-02, STM-V-04 are executed by rf_worker).
   * `artifacts` has no holdout policy. Holdout snapshots are therefore stored in `eval_cases.assertions`, where
     the restrictive `no_holdout` policy applies, and the `input_ref` artifact holds only a pointer. Keep it so.
7. **ci-eval trigger**: `scripts/ci/detect.sh` looks for `evals/datasets`. The dataset lives in
   `evals/financial-reconciliation/`, so ci-eval stays off. Decide the layout before enabling ci-eval.
8. **CI** (SRE owned): `task-28-37-ci.patch` appends job `evidence` to `ci-integration.yml`.
9. **Reviewer independence** (EVAL-04): `evals/financial-reconciliation/manifest.json` records that no independent
   reviewer is registered. Thresholds for business correctness, expected-INCONCLUSIVE detection and PII recall are
   undefined (OI-01, OI-08), so the shipped file yields `BLOCKED_THRESHOLD_UNDEFINED` until the owner declares them.

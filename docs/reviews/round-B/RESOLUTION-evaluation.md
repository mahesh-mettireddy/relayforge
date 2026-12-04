# Round B resolution: evaluation integrity, activation, write gate, provisioning scope

Source reports: `B3-evaluation-deployment.md` (F-01 to F-14, N-01 to N-05) and `B2-security-privacy.md` (B2-06,
B2-08), reviewed SHA `4b26605`. Branch `work/w4-eval-integrity`, merged with candidate `efbd1ef`.

Classes: FIXED (code and test), DOCUMENTED (statement corrected to match reality), OWNER (needs a decision or an
action that only the owner can take), DEFERRED (not done, with the reason), NOT REPRODUCED.

## Classification

| ID | Severity | Class | Remediation | Verification evidence |
|---|---|---|---|---|
| F-01 threshold file can waive gates | Blocker | FIXED | `MANDATORY_GATES` in `verdict.py` holds 11 gates in code. A file that omits, relaxes, un-requires or leaves one undefined is rejected on load and fails a run (`THRESHOLD_WAIVED`). The API refuses a thresholds file with no declaration. Activation requires a declaration in the run (`DECLARATION_MISSING`). | `tests/unit/evaluation/test_eval_verdict.py`, `tests/integration/evaluation/test_evaluation_pg.py::test_a_threshold_file_that_waives_gates_cannot_start_a_run` |
| F-02 declared before holdout is an assertion | Major | FIXED, residual noted | `create_run` refuses a declaration dated in the future. Activation refuses a run whose earliest stored holdout result predates the declaration. `declared_at` is still a field of a committed file, anchored by the git commit `3675060`, not by a database row. | `tests/integration/activation/test_activation_pg.py::test_a_holdout_result_older_than_the_declaration_is_refused` |
| F-03 decimals rounded at 28 digits | Major | FIXED | Digest and grader sums use a 100 digit exact context with the Inexact trap (commit `51529d1`). | unit tests with 30 digit amounts |
| F-04 no way to reach an activation, docs imply one | Major | FIXED and DOCUMENTED | The API loads a measurement set from `RELAYFORGE_EVAL_MEASUREMENTS_DIR`, re-derives every value from stored JUnit and report files, checks hashes and binds the set and its commit into the run environment (B3-04). The demo mounts no set, so its run is INCONCLUSIVE and the docs say so. | `collect_measurements.py verify docs/evidence/eval-measurements-v2`, `tests/ci/test_submission_claims.py` |
| F-05 producer drops collection errors | Major | FIXED | A collection error counts as a failure of the suite's metrics. A pytest exit code other than 0 or 1 leaves the metrics unmeasured. The command exits nonzero on any bad suite (commit `8d69016`). | `tests/unit/evaluation` measurement tests |
| F-06 grader hash covers one file | Major | FIXED | The hash covers nine files (`GRADER_FILES`). Schema 2 declarations name them. Schema 1 is refused. v2 declared in `3675060` before any run that uses it. | `test_threshold_declaration.py` |
| F-07 `shadow_write_count` is a harness invariant | Major | FIXED, residual noted | A result without `write_calls` is ERROR. The run count is the larger of the reader count and the write-adapter attempts the database recorded for the tenant during the run (commit `ba76f2d`). The evaluation path still has no write adapter, so zero remains expected, and the record says it is a harness invariant plus an observed ledger, not a probe of a live target. | `tests/unit/evaluation/test_write_observation.py`, `test_observed_write_attempts_during_a_run_fail_the_shadow_write_gate` |
| F-08 reviewer independence not recorded | Major | FIXED, OWNER action open | Activation requires `provenance.independent_review` with a reviewer who is not the dataset author, its creating principal or the requester (`NO_INDEPENDENT_REVIEWER`). The committed dataset records none, so no activation can be published for it. Recording a review is the owner's action and was not fabricated. | `test_real_measured_run.py` (real PASS holdout run, activation refused), `test_a_dataset_without_a_recorded_independent_review_cannot_back_an_activation` |
| F-09 submission docs stale or overstate | Major | DOCUMENTED | README, PROJECT_DESCRIPTION, VIDEO_SCRIPT, DEMO_WALKTHROUGH and KNOWN_LIMITATIONS now state the INCONCLUSIVE demo verdict, no activation, no model call, the real denominators and the baseline error rate. The stale provisioning statements in the walkthrough steps 2, 3, 7 and 8 were corrected. | `tests/ci/test_submission_claims.py`, `check_docs` |
| F-10 holdout answers mounted into api and worker | Major | FIXED | `examples/compose.demo.yml` mounts only the two threshold files into the API and nothing of `evals/` into the worker. The provisioning container keeps the full directory. Not run against Docker here. | `tests/ci/test_demo_glue.py::test_api_and_worker_never_mount_the_dataset_directory_or_the_holdout` |
| F-11 dataset docstring and loader | Nit | DEFERRED | `dataset.py` is a grader file. Editing its docstring changes the grader hash and invalidates the v2 declaration. Fix with the next declaration. | none |
| F-12 decimal metric is a subset view | Nit | DEFERRED | Left as is. The metric counts cases whose unmatched list and total difference pass, and the reports show it beside business correctness. | none |
| F-13 oracle not in CI | Nit | DEFERRED | Not in scope of this branch. | none |
| F-14 quickstart state and ordering | Nit | DEFERRED | `up.sh` changes need a Docker run to verify, which this sandbox cannot do. | none |
| N-01 wording of "baseline never runs" | Nit | DEFERRED | | none |
| N-02 holdout burn counter | Nit | DEFERRED | OI-02 is open by design. | none |
| N-03 record says append-only after engine change | Nit | DOCUMENTED | The v2 record names the commits and states what each measurement ran on. | `eval-thresholds-declaration.md` |
| N-04 CI run ids unverifiable offline | Nit | NOT REPRODUCED | No network check possible here. | none |
| N-05 first commit date | Nit | NOT REPRODUCED | | none |
| B2-06 scoped roles outside approved scope | Major | FIXED and OWNER | `SCOPED_PROFILES = ("ci", "demo")`. The `dev` profile is refused before any write (`SCOPED_PROFILE_REFUSED`). The owner approval names disposable CI only, so the `demo` extension is recorded as owner decision 4 in `demo-provisioning-decisions.md` (status stays OPEN) and as item 11a in `OWNER_ACTIONS.md`. Row 11 now states the real state. | `tests/unit/provisioning/test_scoped_roles.py` |
| B2-08 write gate is a format check | Major | FIXED, stays closed | Evidence must be `run-url\|40 hex commit\|job\|tests` and the tests must name the row's own test. The CI scan covers `deploy/`, `examples/`, `scripts/` and `.demo/`, including host-inherited values. The gate still cannot prove that a run exists. A signed CI attestation is not built, so it remains closed. | `tests/unit/forge/test_write_gate.py`, `tests/ci/test_write_gate_check.py` |

## Measured values

Declaration v2: `thresholds.v2.json`, schema 2, declared `2026-12-04T16:20:43Z` in commit `3675060`, dataset hash
`a9a646db...3de33`, grader hash `99d47653...d46b` over nine files. v1 is superseded and unedited.

Measurement producer on commit `c50661a3142c75afd693878120a517531c2812e7` (clean worktree, real PostgreSQL with
scram authentication, real Temporal, spaCy `en_core_web_sm`), all four suites exit 0:

| Metric | Value | Denominator |
|---|---|---|
| `pii_canary_recall` | 20 | 20 canaries |
| `pii_canary_leakage_count` | 0 | 4 tests |
| `cross_tenant_leakage_count` | 0 | 689 tests |
| `unauthorized_dispatch_count` | 0 | 43 tests |
| `duplicate_logical_effect_count` | 0 | 14 tests |
| `audit_failure_unblocked_write_count` | 0 | 4 tests |
| `approval_binding_failure_count` | 0 | 13 tests |

Engine runs with `rf_grader`, dev first and holdout second:

| Metric | Dev | Holdout |
|---|---|---|
| `business_correctness` | 13 / 13 | 10 / 10 |
| `exact_decimal_reconciliation` | 11 / 11 | 8 / 8 |
| `expected_inconclusive_detection` | 4 / 4 | 5 / 5 |
| `shadow_write_count` | 0 | 0 |
| Verdict | PASS | PASS |

Legacy baseline correct against the independent expected outcome: 7 of 11 dev, 6 of 8 holdout. Activation outcome:
refused with `NO_INDEPENDENT_REVIEWER`, no activation exists. Artifacts: `docs/evidence/eval-measurements-v2/`.

Limits. Synthetic data and small denominators. External gates count failing tests in suites chosen beforehand.
The runs used a disposable test database. Docker, the browser suite and the demo stack were not run.

## Verification run on this branch

Backend ruff clean. `pytest tests/unit tests/architecture tests/contract tests/integration/evaluation
tests/integration/activation tests/integration/api` on the final commit: 1302 passed, 2 skipped (the skipped
tests are the one pre-existing skip and the real-measurement test, which runs only when
`RELAYFORGE_EVAL_MEASUREMENTS_DIR` is set). `unittest tests/ci`: 311 OK. `check_docs` |
| F-10 holdout answers mounted into api and worker | Major | FIXED | `examples/compose.demo.yml` mounts only the two threshold files into the API and nothing of `evals/` into the worker. The provisioning container keeps the full directory. Not run against Docker here. | `tests/ci/test_demo_glue.py::test_api_and_worker_never_mount_the_dataset_directory_or_the_holdout` |
| F-11 dataset docstring and loader | Nit | DEFERRED | `dataset.py` is a grader file. Editing its docstring changes the grader hash and invalidates the v2 declaration. Fix with the next declaration. | none |
| F-12 decimal metric is a subset view | Nit | DEFERRED | Left as is. The metric counts cases whose unmatched list and total difference pass, and the reports show it beside business correctness. | none |
| F-13 oracle not in CI | Nit | DEFERRED | Not in scope of this branch. | none |
| F-14 quickstart state and ordering | Nit | DEFERRED | `up.sh` changes need a Docker run to verify, which this sandbox cannot do. | none |
| N-01 wording of "baseline never runs" | Nit | DEFERRED | | none |
| N-02 holdout burn counter | Nit | DEFERRED | OI-02 is open by design. | none |
| N-03 record says append-only after engine change | Nit | DOCUMENTED | The v2 record names the commits and states what each measurement ran on. | `eval-thresholds-declaration.md` |
| N-04 CI run ids unverifiable offline | Nit | NOT REPRODUCED | No network check possible here. | none |
| N-05 first commit date | Nit | NOT REPRODUCED | | none |
| B2-06 scoped roles outside approved scope | Major | FIXED and OWNER | `SCOPED_PROFILES = ("ci", "demo")`. The `dev` profile is refused before any write (`SCOPED_PROFILE_REFUSED`). The owner approval names disposable CI only, so the `demo` extension is recorded as owner decision 4 in `demo-provisioning-decisions.md` (status stays OPEN) and as item 11a in `OWNER_ACTIONS.md`. Row 11 now states the real state. | `tests/unit/provisioning/test_scoped_roles.py` |
| B2-08 write gate is a format check | Major | FIXED, stays closed | Evidence must be `run-url\|40 hex commit\|job\|tests` and the tests must name the row's own test. The CI scan covers `deploy/`, `examples/`, `scripts/` and `.demo/`, including host-inherited values. The gate still cannot prove that a run exists. A signed CI attestation is not built, so it remains closed. | `tests/unit/forge/test_write_gate.py`, `tests/ci/test_write_gate_check.py` |

## Measured values

Declaration v2: `thresholds.v2.json`, schema 2, declared `2026-12-04T16:20:43Z` in commit `3675060`, dataset hash
`a9a646db...3de33`, grader hash `99d47653...d46b` over nine files. v1 is superseded and unedited.

Measurement producer on commit `c50661a3142c75afd693878120a517531c2812e7` (clean worktree, real PostgreSQL with
scram authentication, real Temporal, spaCy `en_core_web_sm`), all four suites exit 0:

| Metric | Value | Denominator |
|---|---|---|
| `pii_canary_recall` | 20 | 20 canaries |
| `pii_canary_leakage_count` | 0 | 4 tests |
| `cross_tenant_leakage_count` | 0 | 689 tests |
| `unauthorized_dispatch_count` | 0 | 43 tests |
| `duplicate_logical_effect_count` | 0 | 14 tests |
| `audit_failure_unblocked_write_count` | 0 | 4 tests |
| `approval_binding_failure_count` | 0 | 13 tests |

Engine runs with `rf_grader`, dev first and holdout second:

| Metric | Dev | Holdout |
|---|---|---|
| `business_correctness` | 13 / 13 | 10 / 10 |
| `exact_decimal_reconciliation` | 11 / 11 | 8 / 8 |
| `expected_inconclusive_detection` | 4 / 4 | 5 / 5 |
| `shadow_write_count` | 0 | 0 |
| Verdict | PASS | PASS |

Legacy baseline correct against the independent expected outcome: 7 of 11 dev, 6 of 8 holdout. Activation outcome:
refused with `NO_INDEPENDENT_REVIEWER`, no activation exists. Artifacts: `docs/evidence/eval-measurements-v2/`.

Limits. Synthetic data and small denominators. External gates count failing tests in suites chosen beforehand.
The runs used a disposable test database. Docker, the browser suite and the demo stack were not run.

## Verification run on this branch

Backend ruff clean. `pytest tests/unit tests/architecture tests/contract tests/integration/evaluation
tests/integration/activation tests/integration/api`: 1287 passed, 1 skipped (before the B2-06, B2-08 and docs
commits, which re-ran their own suites: forge, entrypoints, provisioning, `tests/ci` 308 OK). `check_docs`,
`gen_traceability --check`, `check_traceability`, `gen_openapi --check` clean. `lint-imports` 8 kept. `mypy` reports
two errors in `infrastructure/telemetry/exporters.py` (OpenTelemetry SDK not installed in this virtualenv, a file
this branch did not touch). `gitleaks` is not installed in the sandbox and was not run.

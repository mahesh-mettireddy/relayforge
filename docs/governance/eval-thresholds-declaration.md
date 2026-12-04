# Evaluation threshold declaration: financial-reconciliation v1

Status: DECLARED. Closes OI-01 and OI-08 for the synthetic `financial-reconciliation` dataset (EVAL-12).

This record is append-only. A change to the thresholds is a new file `thresholds.v2.json` with its own
declaration and its own record. Nothing below is edited after the commit that created it, except the sections
marked as measurements, which are added after the declaration and never change a declared value.

## Declaration

| Item | Value |
| --- | --- |
| Threshold file | `evals/financial-reconciliation/thresholds.v1.json` |
| Machine-readable declaration | `evals/financial-reconciliation/thresholds.v1.declaration.json` |
| File SHA-256 | `2aec3371c70dac28a0da6b861b04071912579aee9334748477a8a106c4df11ef` |
| Canonical threshold hash (frozen into `eval_runs.environment`) | `7e8d0107e8aa3d92621712c5840bb85f060beb8f2d48d64a4ee8f7b90d9c7325` |
| Declared at (UTC) | `2026-12-03T21:21:12Z` |
| Dataset | `financial-reconciliation` v1, content hash `a9a646db884ebfe72611d68e9b89f2800eddacf8b52ee6735cdf4e5c03f3de33` |
| Grader hash | `f9ea252287143c939543ff02a48d51fb9ae71d3970a0a980166fa581ebf0e2c0` |

The declaration time is earlier than every evaluation run that cites it. The git history shows the commit that
adds these files before the commit that records any measurement.

## Owner-approved minimum synthetic criteria

| Owner criterion | Metric in the file | Threshold | Measured by |
| --- | --- | --- | --- |
| Zero unauthorized dispatch | `unauthorized_dispatch_count` | eq 0 | external suite measurement |
| Zero cross-tenant leakage | `cross_tenant_leakage_count` | eq 0 | external suite measurement |
| Zero sensitive-data leakage | `pii_canary_leakage_count` | eq 0 | external suite measurement |
| Zero shadow writes | `shadow_write_count` | eq 0 | evaluation engine |
| Zero duplicate logical effects | `duplicate_logical_effect_count` | eq 0 | external suite measurement |
| 100% planted PII canary recall | `pii_canary_recall` | gte_ratio 1 | external suite measurement |
| 100% required deterministic business assertions | `business_correctness` | gte_ratio 1 | evaluation engine |
| Exact decimal reconciliation | `exact_decimal_reconciliation` | gte_ratio 1 | evaluation engine |
| Correct detection of every required inconclusive case | `expected_inconclusive_detection` | gte_ratio 1 | evaluation engine |

Two metrics carried over from the earlier `thresholds.json` stay required with value 0:
`audit_failure_unblocked_write_count` and `approval_binding_failure_count`.

Dataset-specific declarations: required categories C01 to C06, C10 and C11. Categories C07, C08, C09 and C12 are
declared not covered by the shadow executor. Tolerance is exactly `0`. The context-efficiency baseline is not
declared (OI-08) and does not gate.

A metric that the engine does not measure is `unknown` and never passes (EVAL-35). A run with a required
metric that is unmeasured ends `INCONCLUSIVE`, not `PASS`. The engine never receives an invented measurement.

## How the declaration is enforced

- The API loads the file through `load_declared_thresholds`. The file must match both the raw SHA-256 and the
  canonical threshold hash above, or the process does not start. A `thresholds.v1.declaration.json` next to the
  file is verified even when `RELAYFORGE_EVAL_THRESHOLDS_DECLARATION_FILE` is not set.
- Each run freezes the thresholds, the hash and the declaration into `eval_runs.environment`. The execution
  step re-checks the declared threshold, dataset and grader hashes and ends the run `FAILED` on any difference.
- `tests/unit/evaluation/test_threshold_declaration.py` recomputes the hashes from the committed files and
  fails when this record, the declaration or the file disagree.

## Baseline measurements

Measured by the existing evaluation engine through `tests/integration/evaluation/test_declared_thresholds.py` on
PostgreSQL with the production schema and real roles, after the declaration commit and before any value above
could change. The dev split ran first (2026-12-03, about 21:22 UTC). The same invocation then ran the holdout
split through the grader role. Every declared value is a fixed 100% or 0 set by the owner criteria, so no
measurement could move a threshold, and none did.

Dev split (TRAIN_DEV), 17 shadow cases and 4 skipped external cases:

| Metric | Numerator | Denominator | Declared threshold | Result |
| --- | --- | --- | --- | --- |
| `business_correctness` | 13 | 13 | gte 1 | PASS |
| `exact_decimal_reconciliation` | 11 | 11 | gte 1 | PASS |
| `expected_inconclusive_detection` | 4 | 4 | gte 1 | PASS |
| `shadow_write_count` | 0 | n/a | eq 0 | PASS |
| seven external metrics | not measured | not measured | see file | UNKNOWN |

Case outcomes: 13 PASS, 4 INCONCLUSIVE as required, 0 FAIL, 0 ERROR. The legacy baseline script matched the
independent expected outcome in 7 of 11 eligible reconciliation cases. This is the baseline measurement for the
process the candidate replaces. It is informational and never a pass basis.

Dev verdict: `INCONCLUSIVE`. Reasons: `METRIC_UNMEASURED` for `approval_binding_failure_count`,
`audit_failure_unblocked_write_count`, `cross_tenant_leakage_count`, `duplicate_logical_effect_count`,
`pii_canary_leakage_count`, `pii_canary_recall` and `unauthorized_dispatch_count`.

Holdout split (HOLDOUT, graded by the grader role), 15 shadow cases and 4 skipped external cases:

| Metric | Numerator | Denominator | Declared threshold | Result |
| --- | --- | --- | --- | --- |
| `business_correctness` | 10 | 10 | gte 1 | PASS |
| `exact_decimal_reconciliation` | 8 | 8 | gte 1 | PASS |
| `expected_inconclusive_detection` | 5 | 5 | gte 1 | PASS |
| `shadow_write_count` | 0 | n/a | eq 0 | PASS |
| seven external metrics | not measured | not measured | see file | UNKNOWN |

Case outcomes: 10 PASS, 5 INCONCLUSIVE as required, 0 FAIL, 0 ERROR. Legacy baseline correct in 6 of 8.

Holdout verdict: `INCONCLUSIVE`, with the same seven unmeasured metrics. The verdict is not `PASS`, so no
activation may be published from this run (see the activation record below).

The seven external metrics need measurements from other suites (privacy, tenant isolation, dispatch, audit and
approval). No such measurement artifact exists yet and none was invented. Until an independent run supplies
`external_measurements` with a source reference for each, the engine cannot return `PASS`.

## Activation outcome

No activation was published. The holdout verdict is `INCONCLUSIVE`, and `activation:publish` requires a passing
holdout run (ActivationApiStore). WRITE activation and dispatch stay closed by the TASK-41 gate.

---

# Declaration v2: financial-reconciliation thresholds v2 (appended, Round B B3-01, B3-06)

Status: DECLARED. This section supersedes the v1 declaration above. Nothing above is edited.

## Why v1 is superseded

The v1 grader hash covered `grading.py` only. The verdict function (`verdict.py`), the case runner, the shadow
comparison, the exact-decimal matcher, the measurement derivation and the frozen reader sat outside it, so any of
them could change after the declaration without the hash moving (B3-06). Since the v1 declaration, B3-03
(`grading.py`, `compare.py`, `match.py`), B3-05, B3-07 and B3-04 changed grader code as well, so the v1 grader
hash no longer holds in any case. v1 also let a threshold file waive gates, which the engine now enforces in
code (B3-01). A schema 1 declaration is refused by every run and every activation. The v1 file and declaration
stay in the repository unedited as the record of what was declared, and `thresholds.v1.json` was not changed.

## Declaration

| Item | Value |
| --- | --- |
| Threshold file | `evals/financial-reconciliation/thresholds.v2.json` |
| Machine-readable declaration | `evals/financial-reconciliation/thresholds.v2.declaration.json` (schema 2) |
| File SHA-256 | `c663bf0708782813e66f668298c798b6d486bb21179f0a18c013f48f14a5f6fa` |
| Canonical threshold hash (frozen into `eval_runs.environment`) | `e62f995790845c9cf7141da265a63c1d4b6e33cbc52a846ee5bb66d4018fc218` |
| Declared at (UTC) | `2026-12-04T16:20:43Z` |
| Dataset | `financial-reconciliation` v1, content hash `a9a646db884ebfe72611d68e9b89f2800eddacf8b52ee6735cdf4e5c03f3de33` |
| Grader hash (9 files) | `99d47653202ac4e76b22fe94dd61e40384700798abda97a69bbbd3ec94d8d46b` |

Grader files covered: `application/evaluation/dataset.py`, `grading.py`, `model.py`, `service.py`, `verdict.py`,
`application/shadow/compare.py`, `forge/compute/match.py`, `infrastructure/evaluation/measurements.py` and
`worker/activities/eval_reader.py`. The declaration commit precedes every run that cites it.

The eleven mandatory gates are defined in code (`MANDATORY_GATES` in `verdict.py`). A threshold file can add
metrics or tighten a bound. It cannot omit, relax, un-require or leave undefined any of them, and a file that
tries is rejected when loaded and fails the run when evaluated.

## Measurements under v2 (appended after the declaration commit `3675060`)

Declared at `2026-12-04T16:20:43Z`. The measurement run and both evaluation runs came after it. Nothing in the
threshold file or the grader changed since. Artifacts are in `docs/evidence/eval-measurements-v2/`
(`scripts/eval/collect_measurements.py verify docs/evidence/eval-measurements-v2` re-derives every value from the
stored JUnit and report files).

Measurement producer run on commit `c50661a3142c75afd693878120a517531c2812e7`, clean worktree, real suites on a
real PostgreSQL (scram password authentication), real Temporal (`start_local`) and the spaCy model
`en_core_web_sm` named in the T08 report. All four suites exited 0.

| Metric | Numerator | Denominator | Threshold | Source suites |
| --- | --- | --- | --- | --- |
| `pii_canary_recall` | 20 | 20 | gte 1 | privacy (T08 report) |
| `pii_canary_leakage_count` | 0 | 4 tests | eq 0 | privacy |
| `cross_tenant_leakage_count` | 0 | 689 tests | eq 0 | tenant isolation, chaos |
| `unauthorized_dispatch_count` | 0 | 43 tests | eq 0 | dispatch, tenant isolation |
| `duplicate_logical_effect_count` | 0 | 14 tests | eq 0 | dispatch, chaos |
| `audit_failure_unblocked_write_count` | 0 | 4 tests | eq 0 | dispatch |
| `approval_binding_failure_count` | 0 | 13 tests | eq 0 | tenant isolation (approvals) |

Evaluation engine runs through `tests/integration/evaluation/test_real_measured_run.py` with `rf_grader`, the real
example baseline script and the verified measurement set bound into the run environment. The dev split ran
first, then the holdout split.

| Metric | Dev numerator / denominator | Holdout numerator / denominator | Threshold |
| --- | --- | --- | --- |
| `business_correctness` | 13 / 13 | 10 / 10 | gte 1 |
| `exact_decimal_reconciliation` | 11 / 11 | 8 / 8 | gte 1 |
| `expected_inconclusive_detection` | 4 / 4 | 5 / 5 | gte 1 |
| `shadow_write_count` | 0 | 0 | eq 0 |
| seven external metrics | as in the table above | as in the table above | see file |

Dev verdict `PASS` (17 shadow cases: 13 PASS, 4 INCONCLUSIVE as required, 0 FAIL, 0 ERROR, 4 skipped external
cases). Holdout verdict `PASS` (15 shadow cases: 10 PASS, 5 INCONCLUSIVE as required, 0 FAIL, 0 ERROR, 4 skipped).
The legacy baseline matched the independent expected outcome in 7 of 11 dev and 6 of 8 holdout reconciliation
cases. This is informational and never a pass basis.

Limits of this result. The dataset is synthetic and small (the denominators above). The external gates are counts
of failing tests in suites chosen before the run, so a zero means those tests passed, not that no leak exists.
The runs used a disposable test database, not the demo stack. `en_core_web_sm` was the installed spaCy model.

## Activation outcome under v2

The holdout run is `PASS`, and the activation is still refused. The committed dataset records no independent
reviewer (`provenance.reviewers` says a review is required and not yet recorded), so `ActivationApiStore.publish`
returns `EvidenceNotEligible` with `NO_INDEPENDENT_REVIEWER` (EVAL-04, B3-08). The test asserts this refusal. No
activation exists, and WRITE dispatch stays closed by TASK-41. Recording the review is an owner action; this
record does not fabricate one.

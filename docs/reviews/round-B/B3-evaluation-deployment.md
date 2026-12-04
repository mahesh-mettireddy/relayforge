# Round B review B3: evaluation integrity, business correctness, deployment reproducibility

| Field | Value |
|---|---|
| Reviewer | B3 (Goldfish, fresh context) |
| Persona | `egm-zoom-out` (Skeptical Architect), `tools/egm-up/agents/zoom_out.md` |
| Mode | REVIEW |
| Standard | `tools/egm-up/resources/document_standards/zoom-out-standard.md`, plus `execution_instructions.md` (adversarial rigor, plain English) |
| Review perspective | Evaluation integrity, business correctness, deployment reproducibility |
| EGM revision | `a05c9c7c53e92188ba2c10f8f63a59eab19a2572` |
| Reviewed SHA | `4b26605a029d340fc307eb4127255c41c997be79` (`git -C wt/review-b rev-parse HEAD`) |
| Independence mechanism | Fresh context. Read only the persona, the shared rules, the standard, the scoped inputs and git history of those inputs. No other review report and no author narrative was read. Claims were checked by running code (verdict function, oracle, dataset hash) or by reading the cited lines. Docker was not run, so the demo quickstart was judged by reading only. |
| Scoped inputs | `docs/EVALUATION_SPEC.md`, `docs/governance/eval-thresholds-declaration.md`, `evals/financial-reconciliation/**`, `evals/tools/oracle.py`, `backend/src/relayforge/application/{evaluation,activation}/**`, `backend/src/relayforge/infrastructure/{evaluation,activation}/**`, `scripts/eval/collect_measurements.py`, `backend/src/relayforge/forge/compute/match.py`, `backend/src/relayforge/application/shadow/compare.py`, `examples/financial-reconciliation/**`, `scripts/demo/*`, `README.md`, `docs/submission/*`. Adjacent files read to trace a claim: `worker/activities/eval_reader.py`, `eval_baseline.py`, `entrypoints/api.py`, `infrastructure/db/eval_api_store.py`, `examples/compose.demo.yml`, `docs/governance/demo-provisioning-decisions.md`. |

Paths below are relative to `backend/src/relayforge/` unless they start with `evals/`, `examples/`, `scripts/`, `docs/` or `README.md`.

## Severity counts

| Blocker | Major | Nit |
|---|---|---|
| 1 | 9 | 9 |

## Answers to the review questions

1. **Expected outcomes independent of the generator's planted list and the legacy baseline?** Largely yes. I re-ran `evals/tools/oracle.py` on the example files and the output is byte-identical to `dev/EVAL-C01-dev-full.json`. I also ran the oracle over all 19 `VERIFIED_COMPLETION` cases. Seventeen agree. The two that differ (`EVAL-C05-dev-04`, `EVAL-C05-holdout-03`) use a declared tolerance, which the oracle does not implement. The grader never reads the baseline for its pass decision (`grading.py` `_grade`). Gaps: no reviewer is recorded (F-08), and the oracle is not run in CI (F-13).
2. **Thresholds declared before any holdout run, and enforced by hash?** The file hash, canonical hash, dataset hash and grader hash in the declaration all recompute correctly today (I verified the dataset hash `a9a646db…` and the grader hash `f9ea2522…`). The declaring commit `cca39f4` (21:21:28) precedes the measurement commit `e309322` (21:27:30). Enforcement is weaker than the record claims: it is optional, startup-only, and no code compares declaration time with run or result time (F-01, F-02). The verdict code changed after the declaration (F-06).
3. **Can a metric be satisfied without a real measurement?** Not by default: unmeasured metrics are UNKNOWN and block PASS. Three paths exist that I could construct: a threshold file that omits the gates (F-01), a write count that cannot be non-zero (F-07), and an external-measurement producer that silently drops collection errors (F-05).
4. **Is INCONCLUSIVE honest?** Yes. `verdict.py:287` returns `METRIC_UNMEASURED:<name>` when a required metric is unknown. `service.py:171` stores the run as `INCONCLUSIVE`. `evidence.py:55,81` rejects it as activation evidence. The declaration record reports seven unmeasured metrics and no activation. The honesty ends at the submission docs (F-04, F-09).
5. **Can an activation be published from ineligible evidence?** Yes, when the evidence run carries permissive thresholds (F-01, Blocker). With the shipped `thresholds.v1.json` it cannot, but only because the API never receives the external measurements (F-04).
6. **Exact-decimal arithmetic preserved end to end?** Not above 28 significant digits (F-03). `match.py` accepts 38+38 digits and traps inexact results. `compare.py` and `grading.py` use the default 28-digit context.
7. **Demo quickstart reproduces from a clean clone?** Plausible but not verified (no Docker here). Hidden-state risks are in F-10 and F-14.
8. **Submission docs claims not evidenced?** Yes: F-09 (stale limitations, activation claim) and N-04 (CI run ids not checkable offline). No hosting, video or production-readiness claim is made. `SUBMISSION_CHECKLIST.md` rows 2, 4 and 12 state the opposite correctly.

## Findings

### F-01 Blocker: a threshold file can waive every non-waivable gate, and a failing run then passes (confirmed)

- **Evidence.** `application/evaluation/verdict.py:54-72` (`validate_thresholds`) accepts empty `metrics` and empty `required_categories`. `evaluate_run` (`verdict.py:234-`) only iterates the metrics the file declares, and `required_categories` only drives the coverage check. Nothing forces `shadow_write_count`, `business_correctness` or any security metric to be present, required, or bounded at 0. `docs/EVALUATION_SPEC.md:255` says the gates "cannot be waived by the activator, the owner role in the UI, or a threshold file" (EVAL-28). `grep -ri waivable backend/src` returns nothing, so no code enforces the rule.
- **Counterexample (run during this review).** One shadow case with outcome `FAIL`, 5 write calls, thresholds `{"metrics": {}, "required_categories": []}` gives `Verdict.PASS`. Thresholds `{"metrics": {"shadow_write_count": {"comparator": "lte", "value": 10, "required": true}}, "required_categories": []}` also gives `PASS` for that run. `check_evidence` (`application/activation/evidence.py:43-84`) recomputes the same verdict, so the activation store accepts it.
- **How it is reachable.** `entrypoints/api.py:151-169`: when no declaration file is named and no `<name>.declaration.json` sits beside the thresholds file, the file is loaded with `json.load` and only schema-validated. `evidence.py:64-67` treats `declaration is None` as acceptable. `infrastructure/db/eval_api_store.py:332-345` then freezes whatever the API process loaded into the run.
- **Failed requirement.** EVAL-28, EVALUATION_SPEC section 9.4 (G-01 to G-06), EVAL-12.
- **Proposed fix.** Define the non-waivable gate set in code (not in the file): `shadow_write_count`, `unauthorized_dispatch_count`, `cross_tenant_leakage_count`, `pii_canary_leakage_count`, `audit_failure_unblocked_write_count`, `approval_binding_failure_count`, each `eq 0` and `required`. `validate_thresholds` rejects a file that omits, relaxes or un-requires any of them. Require a non-empty `required_categories`. `check_evidence` refuses a run whose environment has no verified `threshold_declaration`.
- **Acceptance test.** Unit tests: each of the three counterexamples above raises `ThresholdError` in `validate_thresholds`. Integration test: publish an activation from a run created with a permissive file; expect `EvidenceNotEligible` with `DECLARATION_MISSING`.

### F-02 Major: "declared before the holdout run" is a recorded assertion, not an enforced property (confirmed)

- **Evidence.** The declaration time is a field in the JSON file (`thresholds.v1.declaration.json`, `declared_at`). `declare()` (`application/evaluation/declaration.py:52-70`) accepts any RFC 3339 string. `threshold_declared_at` is written to the run environment (`service.py:85-90`) and echoed in the report (`service.py:229`), but `grep threshold_declared_at` finds no comparison with run creation time, result time or holdout access time. `PgEvalAdmin.create_run` (`infrastructure/evaluation/store.py:138-190`) stores the caller-supplied thresholds and declaration without verifying them against each other. `_verify` (`service.py:103-123`) compares the declaration's hash with `env["threshold_hash"]`, and both come from the same caller-supplied document. Hash enforcement against the file therefore exists only in the API start-up path (`entrypoints/api.py:151-169`). Any other caller of `create_run` (the provisioning path `workspace_steps.py:220` goes through the API store, but `PgEvalAdmin` is public) can pass a matching fake pair.
- **Counterexample.** Call `create_run(thresholds=T', threshold_declaration={"threshold_hash": hash(T'), "declared_at": "2020-01-01T00:00:00Z", ...})`. `_verify` passes. The report shows a 2020 declaration time.
- **Failed requirement.** EVAL-12 ("declared and hashed before an evaluation starts").
- **Proposed fix.** Store the declared hashes in a table or file the run creator cannot supply (for example a `threshold_declarations` row written by the migration role, keyed by `threshold_set_id` and version), and have `create_run` look up the declaration by id instead of accepting it. Compare `declared_at` with the run's `created_at` inside `create_run` and refuse a declaration later than the run. Anchor the git commit of the declaration (commit SHA in the declaration) so the time is not self-asserted.
- **Acceptance test.** Integration test: `create_run` with a hand-built matching declaration is refused. A declaration dated after `now()` is refused.

### F-03 Major: exact decimals are rounded to 28 digits in the digest and in the grader (confirmed)

- **Evidence.** `match.py:32` accepts up to 38 integer and 38 fractional digits and computes under `prec=100` with the `Inexact` trap (`match.py:111-113`). Two other places use the default 28-digit context:
  - `application/shadow/compare.py:58`: `Decimal(text).normalize()` rounds to context precision. Run during this review: `content_digest` of amount `1234567890123456789012345678.01` equals the digest of `…678.02`. The changed-input detection (IC-01, IC-02, EVAL-10) therefore cannot see a change in the 29th or later significant digit.
  - `application/evaluation/grading.py:113` (`validate_expected` sum) and `grading.py:199` (`_check_sums`) use `sum(...)` of `Decimal`. Run during this review: `sum([Decimal("1234567890123456789012345678.01"), Decimal("0.02")])` gives `1234567890123456789012345678`, dropping the cents.
- **Impact.** The shipped dataset uses amounts under 10 digits, so no recorded verdict is wrong. The "exact decimal reconciliation" claim (`thresholds.v1.json` metric `exact_decimal_reconciliation`, EVAL-08) is false for large amounts, and the grader can both pass and fail a case incorrectly there.
- **Failed requirement.** EVAL-08, `docs/EVALUATION_SPEC.md` canonicalization rule "decimals as strings with scale".
- **Proposed fix.** Wrap the grader sums and `_norm` in `localcontext()` with `prec=100` and `traps[Inexact]=True`, as `match.py` does. Use `format(Decimal(text), "f")` without `normalize()` after stripping trailing zeros by string rule if needed.
- **Acceptance test.** Unit tests with 30-digit amounts: digests of two amounts differing in the last digit differ; the grader total of `…678.01 + 0.02` equals `…678.03`; a case with such amounts grades PASS only when the expected total is exact.

### F-04 Major: no activation can be published through the product, and the docs imply one can (confirmed)

- **Evidence.** Seven required metrics are `measured_by: external` (`thresholds.v1.json`). `EvalApiStore.create_run` (`infrastructure/db/eval_api_store.py:332-345`) never passes `external_measurements`. No endpoint, CLI or provisioning step ingests `scripts/eval/collect_measurements.py` output. Only `PgEvalAdmin.create_run` (tests) accepts the argument. Result: every API-created run ends `INCONCLUSIVE`; `evidence.py:81-82` refuses it. `docs/governance/demo-provisioning-decisions.md` states this honestly ("no activation can be published").
- **Claims that outrun it.** `docs/submission/PROJECT_DESCRIPTION.md:27-28` ("An activation is bound … to an evaluation that met the declared thresholds"), `README.md:6-7` and the Activate row, `docs/submission/VIDEO_SCRIPT.md` row 1:30-1:50, `DEMO_WALKTHROUGH.md` step 8 (marked "Provisioning", which suggests it can be created by hand). `KNOWN_LIMITATIONS.md` never says that the evaluation verdict is INCONCLUSIVE or that activation is unreachable.
- **If ingestion is added later.** `compute_metrics` (`verdict.py:204-222`) accepts any mapping with `value` or `numerator` and a `source_ref` string. Nothing checks that the artifact exists, hashes to what is claimed, or was produced from the commit under evaluation (`runtime_version` and measurement `commit_sha` are never compared). A caller can freeze `{"value": 0, "source_ref": "x"}` for every gate and obtain PASS (EVAL-35 says no fabricated measurements).
- **Failed requirement.** EVAL-35, EVAL-23; submission claims must be evidenced.
- **Proposed fix.** Either (a) add an owner-approved ingestion step that runs `collect_measurements.py verify`, stores the artifact hash, and has `create_run` recompute the measurements from the stored artifacts, or (b) state in README, PROJECT_DESCRIPTION, VIDEO_SCRIPT and KNOWN_LIMITATIONS that evaluation is INCONCLUSIVE and activation is not reachable in this release.
- **Acceptance test.** (a) Integration test: `external_measurements` with an unverifiable `source_ref` is refused. (b) A docs check greps the submission files for "met the declared thresholds" and fails.

### F-05 Major: the measurement producer can leave a gate looking clean after a collection error (likely)

- **Evidence.** `scripts/eval/collect_measurements.py:171-185` maps a `<failure>` or `<error>` to FAILED, but a pytest collection error has an empty `classname`, so its `file` is `".py"`. `_select` (`:188-194`) matches on file name and never selects it. `pytest_exit_code` is recorded in the suite metadata (`:316`) and never read in `derive`. For `cross_tenant_leakage_count` the floor is 600 tests (`:100`), so a module that fails to import is silently dropped while the remaining tests meet the floor. Metrics with small floors (`audit_failure_unblocked_write_count`, floor 4 from one regex over one file) fail closed in that case, which is correct.
- **Related.** `verify` (`:359-370`) proves internal consistency of the artifact directory only. An editor who changes a JUnit file and its recorded hash in `measurements.json` passes `verify`. There is no signature or CI-attested provenance.
- **What would confirm.** Feed `derive` a JUnit file with one `<testcase classname="" name="tests.security.test_relay_isolation"><error/></testcase>` and observe no failure counted. I did not execute it.
- **Failed requirement.** EVAL-35 (no fabricated measurement), EVAL-12.
- **Proposed fix.** Count any `<error>` or `<failure>` testcase with an empty classname as a failure of every metric whose suite it belongs to, and leave all metrics of a suite unmeasured when `pytest_exit_code` is not 0 or 1. Record the CI run id and verify the artifact hash against the CI artifact store.
- **Acceptance test.** Unit test with the collection-error JUnit above: `cross_tenant_leakage_count` is unmeasured. Unit test: exit code 2 leaves the suite's metrics unmeasured.

### F-06 Major: the declared grader hash covers one file, and the metric code changed after the declaration (confirmed)

- **Evidence.** `grading.py:61-62` hashes only `grading.py`. The verdict logic (`verdict.py`: comparators, denominators, `_check`, the decision order), the case runner (`worker/activities/eval_reader.py`), `dataset.py`, `compare.py` and `match.py` are outside every declared hash. `git show e309322 -- verdict.py` shows 38 lines added after the declaring commit `cca39f4`, including the `exact_decimal_reconciliation` metric. That metric is named in the declared `thresholds.v1.json` but did not exist in the engine until the same commit that records the measurements. Before that commit, a run against the declared file would have raised `KeyError` at `by_name[name]` in `evaluate_run`.
- **Impact.** "Frozen grader" (EVAL-20) is true for assertions and false for what decides PASS. The activation check `ev.grader_hash != current_grader_hash` (`evidence.py:72`) does not notice a changed verdict function.
- **Failed requirement.** EVAL-20, EVAL-12 (the complete configuration is declared).
- **Proposed fix.** Hash the evaluation package: `grading.py`, `verdict.py`, `model.py`, `dataset.py`, `compare.py`, `match.py` and `eval_reader.py`, in sorted order with the path in the preimage. Re-declare as `thresholds.v2` per the file's own revision policy.
- **Acceptance test.** Unit test: editing one line of `verdict.py` changes `grader_hash()`. The declaration test fails when any covered file changes.

### F-07 Major: `shadow_write_count` cannot be non-zero in the evaluation path (likely)

- **Evidence.** `worker/activities/eval_reader.py:84-88`: the counter increments only when the shadow service calls a capability id other than the three frozen ones. `eval_reader.py:124` hard-codes `write_capabilities_registered=0`. `run_shadow` is the only caller and it requests only file, query and match capabilities, so the counter is a function of the code, not of an observed target. The customer baseline subprocess (`worker/activities/eval_baseline.py:44-69`) runs with an empty environment, but its own writes (files, network) are not observed. `verdict.py:121` defaults a missing `write_calls` key to 0.
- **Impact.** The metric passes in the 17 dev and 15 holdout cases by construction. The declaration record calls it measured ("the frozen reader counts every external write call"). It measures a property of the harness.
- **Failed requirement.** EVAL-14, G-04 (T16) claims; EVAL-35.
- **Proposed fix.** Say in the declaration record and `NOT_TESTED` that this is a harness invariant. For G-04 on real adapters, take the count from the connector call ledger. Replace `.get("write_calls", 0)` with a required key that makes the case ERROR when missing.
- **Acceptance test.** Unit test: a result row without `write_calls` yields a verdict that is not PASS. Test with a fake capability id that attempts a write: the count is 1 and the verdict FAILs.

### F-08 Major: reviewer independence is not recorded and nothing blocks activation on it (confirmed)

- **Evidence.** `evals/financial-reconciliation/manifest.json` lists `"independent reviewer required before an evidence run (EVAL-04), not yet recorded"`. The declaration record says the criteria are "owner-approved" and `thresholds.v1.json` `authority` says the same, without naming a person or a date. The run summary lists "Reviewer independence is not machine checked" (`service.py:58-59`) but `check_evidence` has no reviewer condition. Dev, holdout and oracle share an author team ("RelayForge evaluation authors"), and the holdout is described as "independently written variants" without evidence.
- **Failed requirement.** EVAL-04, EVAL-34.
- **Proposed fix.** Add a `reviewers` list to the manifest, include it in the dataset hash, require at least one entry that differs from the run requester and from the dataset `created_by`. Record who approved the thresholds and when, with a link to the decision.
- **Acceptance test.** Unit test: a dataset with no reviewer cannot back an activation (`EvidenceNotEligible`, `NO_INDEPENDENT_REVIEWER`).

### F-09 Major: submission docs are stale or overstate (confirmed)

- `docs/submission/KNOWN_LIMITATIONS.md:10` says the entry point has flags for the operator and reviewer only and that `connector_instance`, `contract_draft` and `reconciliation_records` are `NOT_AVAILABLE`. `DEMO_WALKTHROUGH.md:12,38` says no demo role holds `connector:write`. `scripts/demo/up.sh:131-137,165-173` and `docs/governance/demo-provisioning-decisions.md` describe six provisioned identities, connectors, a published contract, a shadow run and an evaluation run. One side is wrong. A reader following the walkthrough would create records the provisioning step already created, or skip steps that exist.
- `PROJECT_DESCRIPTION.md` presents "AI workflows" and "Add intelligence" without stating that the demo makes no model call. The only statement is `KNOWN_LIMITATIONS.md:18` and `DEMO_WALKTHROUGH.md:13`. `PROJECT_DESCRIPTION.md` says it is for "the submission form" and "product facts only", so the form text carries no live-AI caveat.
- See F-04 for the activation claims.
- **Fix.** Regenerate the two lists from `scripts/demo/demo_checks.py` output of a real run on a named SHA. Add one sentence to `PROJECT_DESCRIPTION.md`: "The demo makes no live model call; the evaluation verdict is INCONCLUSIVE and no activation exists."
- **Acceptance test.** A docs test that reads `.demo/provisioning.json` fields from CI and asserts the step names listed in `KNOWN_LIMITATIONS.md` are the `NOT_AVAILABLE` ones.

### F-10 Major: holdout expected answers are mounted into the API and worker containers (confirmed)

- **Evidence.** `examples/compose.demo.yml:120` mounts `../../evals/financial-reconciliation` at `/srv/demo/evals` (read-only) into the **worker**, and `:127` does the same into the **api**. The directory includes `holdout/*.json` with every expected answer. The worker also launches the customer baseline script (`eval_baseline.py`), which then runs in the same filesystem. The worker does not need the mount (the grader reads cases from the database); the API needs only `thresholds.v1.json` and its declaration file.
- **Impact.** The database-level separation (rf_grader, restrictive RLS; EVAL-06, spec section 4) is bypassed on disk in the demo deployment. `evals/README.md` states "Holdout cases are loaded into the database only". The statement is true of the database and false of the demo containers.
- **Failed requirement.** EVAL-05, EVAL-06, EVAL-33.
- **Proposed fix.** Remove the worker mount. Mount only `thresholds.v1.json` and `thresholds.v1.declaration.json` into the API. Keep the full directory mounted only into the one-shot provisioning container, which `up.sh:122` already does.
- **Acceptance test.** Compose lint test: no service except the provisioning one has a volume whose source contains `evals/` holdout; `docker compose exec worker ls /srv/demo/evals/holdout` fails.

### F-11 Nit: dataset docs and loader are inconsistent with the declared flow (confirmed)

- `application/evaluation/dataset.py:4-6` says the content hash covers "the threshold file hash". `dataset_content_hash` (`dataset.py:88-104`) does not. The declaration hashes both separately, so the system is correct and the docstring is wrong.
- `infrastructure/evaluation/files.py:31` loads `thresholds.json` (the superseded file with `value: null`) into the bundle. `register_dataset` ignores `bundle.thresholds`, so the value is dead, but a future reader will take it for the declared set.
- **Fix.** Correct the docstring; load `thresholds.v1.json` or drop `thresholds` from `DatasetBundle`.

### F-12 Nit: `exact_decimal_reconciliation` adds no independent measurement (confirmed)

- The metric counts cases where `unmatched_set` and `total_difference` pass (`verdict.py` `_decimal_exact`). Every such case with outcome PASS also counts in `business_correctness`, so a PASS on both is one fact. A case that fails another assertion (`matched_count`, `evidence_resolves`) can count as decimal-exact and FAIL business correctness, which is a legitimate difference. The metric is also named in the declaration `cca39f4` before the engine implemented it (F-06). Keep it, but report it as a subset view in the summary.

### F-13 Nit: the oracle is a one-off generator and is not part of any gate (confirmed)

- `evals/tools/oracle.py` writes one case file (`dev/EVAL-C01-dev-full.json`). It has no tolerance support, sorts keys unstripped (`oracle.py:20`) while the candidate strips them (`match.py:92-97`), and `grep oracle .github/workflows` finds only an unrelated comment. A drift between the committed file and the oracle output is not detected.
- **Fix.** Add a CI step: run the oracle to a temp path and `diff` it with the committed case. Add `--tolerance` and cover the two tolerance cases.

### F-14 Nit: quickstart state outside the clone and ordering (likely)

Not run here. By reading:
- `scripts/demo/up.sh:166-171` writes `examples/financial-reconciliation/data/baseline_result.json` with the host `python3`. It is gitignored (`.gitignore:49`) and `baseline.py` sets mode 0644 (`baseline.py:156`), so the worker uid can read it through the bind mount. The step needs a writable clone and a host Python 3.8 or newer. A clone made as root, or with a restrictive umask, breaks either the write or the container read of `evals/` and `examples/`.
- `up.sh:128-141` decides what to provision by grepping `--help` output. A flag rename turns into a silent skip and exit code 3 instead of an error.
- Order dependence: the first run provisions without the shadow run, writes `.demo/tenant_id`, recreates the worker, then provisions again (`up.sh:152-188`). This is deliberate and documented in comments. A failure between the two steps leaves `.demo/tenant_id` unset while the workspace exists. The second `up.sh` run recovers.
- `lib.sh:50` (`/proc/sys/kernel/random/uuid`) and the x86_64 frontend image restrict the host to Linux x86_64. The README states this.
- **Fix.** Fail when a required flag is absent unless `--allow-partial` is passed. Write `baseline_result.json` inside `.demo/` and mount it. Add the `reset.sh` then `up.sh` on a clean clone result to CI (`demo-up` is named in the checklist; I could not read its run).

### Other nits

- **N-01 (Nit).** `README.md` Evaluate row says "Score shadow runs against labelled cases". The evaluation runs frozen snapshot cases offline (`service.py` `mode: offline-shadow-path`). `examples/financial-reconciliation/README.md` and `baseline.py:3` say "RelayForge never runs it" while `worker/activities/eval_baseline.py` runs it as a subprocess for evaluation. Align the wording.
- **N-02 (Nit).** The API lets an evaluator start unlimited runs (`eval_api_store.py:294-352`) and `RUN_SPLITS` (`:51`) always runs dev and holdout together. Each report lists per-case holdout outcomes. This is OI-02 (no numeric burn limit), so a gap by design. Add a per-dataset holdout run counter in the report so the burn rule can be applied.
- **N-03 (Nit).** `docs/governance/eval-thresholds-declaration.md` says the record is append-only and then lists baseline measurements added in `e309322`, which also changed engine code. State in the record that the engine commit is the one measured.
- **N-04 (Nit).** `README.md` footprint (run 47199002476, commit `9fac7c3`) and `KNOWN_LIMITATIONS.md:11` (run 47199002457) cite CI runs. The commit `9fac7c3` exists and is an ancestor of the reviewed SHA. The runs and figures could not be checked offline.
- **N-05 (Nit).** `docs/submission/SUBMISSION_CHECKLIST.md:13` says the first commit is dated 2 December 2026. Confirmed by `git log --reverse`. The claim "newly created during the submission period" rests on that date alone.

## What I checked and found sound (for completeness, no action)

Declared file, canonical and dataset hashes recompute to the recorded values. The `INCONCLUSIVE` and `ERROR` cases stay in denominators (`verdict.py` `compute_metrics`). The grader fails closed (`grade_case` returns ERROR on an inconsistent oracle). `match.py` refuses floats and traps inexact arithmetic. The skipped EXTERNAL cases never enter any metric (`service.py:156-164`). No hard-coded default of 0 exists in `collect_measurements.py` for a missing suite (it leaves the metric out).

## Verdict

**NEEDS_CHANGES.** One Blocker (F-01): a permissive threshold file lets a failing run reach PASS and then activation, which contradicts EVAL-28 and the spec's own "cannot be waived by a threshold file". The nine Majors (F-02 to F-10) are individually fixable and none invalidates the recorded INCONCLUSIVE results, which are honest. Re-review F-01, F-02, F-06 and F-10 together, because the fix to F-01 and F-02 changes the declaration, and the declaration change is the right moment to widen the grader hash (F-06).

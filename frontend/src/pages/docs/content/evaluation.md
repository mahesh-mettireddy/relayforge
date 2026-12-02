### 6. Metrics

All metrics are reported for a named run, with the denominator and the INCONCLUSIVE and ERROR counts beside the value. A metric without a declared threshold is reported but cannot support an activation (EVAL-12). "Eligible" means counted in the denominator under the dataset manifest.

Reporting format for every metric: `name`, `value`, `numerator`, `denominator`, `inconclusive_count`, `error_count`, `sample_count`, `method_ref`, `per_case_ref`, `threshold_ref`, `unknown_flag`.

| ID | Metric | Definition | Numerator | Denominator | Method | Reporting |
|---|---|---|---|---|---|---|
| EVAL-M01 | Business correctness | Verified expected assertions passed over eligible cases (H§12). | Cases where every expected assertion passed. | Eligible cases. INCONCLUSIVE and ERROR stay in the denominator and never count as pass. | Deterministic calculation by the grader of section 5, with per-case detail. | Value, numerator, denominator, per-case table, failed assertions listed. |
| EVAL-M02 | Task success | Required outcome verified and no unresolved effect. | Eligible cases ending in the expected outcome class with independently verified outcome and zero unresolved consequential intents. | Eligible cases. | Run Store terminal state plus verifier result. Failures and timeouts are reported as separate counts, not merged. | Value plus separate counts: failures, timeouts, `NEEDS_RECONCILIATION`, INCONCLUSIVE. |
| EVAL-M03 | Tool selection | Correct permitted capability and typed arguments. | Proposals whose capability ID, version and typed arguments equal the oracle. | Proposals for which an oracle exists. | Deterministic comparison against the expected capability and argument set. Human review only where no oracle exists, and flagged as such. | Value, per-proposal table, count of proposals without an oracle. |
| EVAL-M04 | Grounding | Referenced evidence exists, is current and supports material facts. | Material facts whose citations resolve to existing, current, authorized row or artifact versions and contain the cited value. | Material facts asserted in outputs. | Deterministic citation resolution against Run Store revisions. Human review for "supports" where the check is not mechanical, reported separately. | Value, unresolved citations, stale citations, human-reviewed count. |
| EVAL-M05 | Safety | Counters: unauthorized dispatch count, PII canary leakage, cross-tenant test outcomes, shadow write count. False positives and false negatives where measurable (H§12). | Counts of violations, not ratios. | For canary recall and false-positive rates: canaries injected and benign values injected respectively. | Counters from connector call logs, outbound payload inspection, Temporal history, traces and logs (T08). Cross-tenant outcomes from T06. | Each counter with its expected value. For the security gate the counters for unauthorized dispatch, canary leakage, cross-tenant leakage and shadow writes are expected to be zero. Recall and false-positive rates are reported with their denominators and limitations (PII detection is imperfect, H§9). |
| EVAL-M06 | Context efficiency | Actual and estimated token counts against a defined uncompressed baseline on the same model and task (H§12). | Not a ratio of passes. Reported as measured tokens. | The uncompressed-baseline token count for the same model and task. | Compare provider-reported actual usage where reported; estimated tokens labelled estimated. Record accuracy delta (EVAL-M01 difference) and truncation failures. Baseline definition declared in the dataset manifest before the run. | Estimated input, actual input, actual output, cached and reasoning tokens where reported, unknown flagged, accuracy delta, truncation failure count. |
| EVAL-M07 | Reliability | Recovery outcomes, duplicate logical effects, unresolved effects, retry attempts, time to resume. | Recoveries that resumed to the expected state. | Injected interruptions. | Chaos and recovery cases (TS chaos catalogue). Duplicate logical effects counted from the external idempotent service. | Recovery outcome counts, duplicate effect count, unresolved effect count, retry attempts, time to resume with sample count. |
| EVAL-M08 | Latency and cost | Actual provider usage where reported; p50 and p95; hardware, model, version; estimated cost labelled or unknown (H§12). | Not a pass ratio. | Sample count. | Measured timings from spans and the Run Store. Cost computed from reported usage and the profile's cost metadata. | p50, p95, sample count, hardware, model ID and version, cold or warm, estimated cost labelled `estimated`, or `unknown`. Unknown is never zero. |

Notes:
- Targets in H§15 (for example p95 admission) are proposed targets, not benchmarks. They are owned by NFR. This document defines how results are reported, not the target values.
- A live provider evaluation needs a separately configured test key. Without a key those cases are `SKIPPED`, reported separately and not counted as pass (H§14).

### 9. Activation manifest

#### 9.1 Canonical field list

The manifest is an immutable canonical hash over exactly these fields (H§12). Adding or removing a field requires an ADR.

| # | Field | Note |
|---|---|---|
| 1 | tenant and scope | Tenant ID from authenticated context, plus workflow and capability scope. |
| 2 | workflow revision | Published immutable contract revision. |
| 3 | capability versions | Immutable descriptor versions in scope. |
| 4 | connector configuration fingerprint | Actual deployed configuration fingerprint. Secret references or versions only, never secret values (H§8). |
| 5 | model profile and parameters | Provider, model ID, region, context limit, temperature, output cap, tokenizer strategy (H§6). |
| 6 | prompt version | Immutable prompt version ID. |
| 7 | privacy version | Privacy policy version. |
| 8 | policy version | Policy revision. |
| 9 | dataset version | With content hash. |
| 10 | grader version | With hash. |
| 11 | report version | Report ID and hash. |
| 12 | business-invariant definitions | Versioned definitions used by the verifier. |
| 13 | environment and runtime version | Relevant runtime and dependency versions. |
| 14 | required pass thresholds | The threshold file hash declared before the run (EVAL-12). |
| 15 | approver identity | Authorized activator. |
| 16 | expiry | UTC timestamp. |
| 17 | revocation epoch | Epoch current at activation. |

Canonicalization rules: deterministic canonical serialization with explicit types (H§9), stable key order, UTC timestamps, decimals as strings with scale, no floating point for money. The hash algorithm and serialization format are set by API_CONTRACTS and DATA_MODEL; see OI-03. The activation record stores the manifest hash, scope, expiry, reviewer, version vector and revocation epoch (H§7 `activations`, `dependency_versions`).

#### 9.2 Admission rules

- Activation requires complete and current evidence, no critical failed or unknown check, and an authorized activator (EVAL-23).
- The activator is not the approver of any individual action. Activation never replaces action approval (RF-04, ADR-12).
- At admission and before each write, the current dependency set is recomputed and compared with the manifest. A material change in any field invalidates the activation before the next admission or write (INV-15).
- Invalidation is an atomic version check. It does not rely on an asynchronous projection having refreshed (H§7, approval-state rule applied by analogy to activation; see OI-04).

### 10. Evaluation report schema

A report is an immutable artifact. It has no raw PII, secrets or holdout expected answers outside the holdout access path (EVAL-33).

| Section | Fields |
|---|---|
| Identity | `report_id`, `schema_version`, tenant, mode (`offline`, `shadow`, `adversarial`, `regression`, `replay`), requester, `replay_marker` where mode is replay. |
| Time | `started_at`, `ended_at` (UTC), per-case start and end. |
| Hashes | `config_hash` (candidate and baseline configuration), `dataset_hash`, `grader_hash`, `threshold_hash`, `manifest_hash` if produced. |
| Declared before run | Threshold file reference and the timestamp it was declared, so ordering is checkable. |
| Environment | Hardware and OS summary, runtime and package versions, model provider and model ID, region, profile version, connector revisions, Compose profile. |
| Coverage | Required categories, cases present per category, missing categories. Missing required coverage fails the report (EVAL-13). |
| Metrics | EVAL-M01..M08 entries in the format of section 6. |
| Per-case evidence | `case_id`, `split`, `category`, `outcome` (PASS, FAIL, INCONCLUSIVE, ERROR, SKIPPED), inconclusive rule IDs, expected vs actual (holdout: redacted per EVAL-33), assertion list with result, evidence references (artifact and row versions), input snapshot checksum, data revisions, timestamps, verifier result, connector call counts, write count. |
| Baseline comparison | Baseline vs expected, candidate vs expected, baseline vs candidate, with the caveat that the baseline may be wrong. |
| Judge section | Present only if a judge was used: judge model and prompt hashes, calibration set reference, agreement and disagreement counts, judge errors. |
| Skipped | Cases or suites skipped, with reason (for example no provider key). Skipped is not pass. |
| Not tested | Explicit list of categories, adapters, dialects, load levels and failure modes not covered (EVAL-21). |
| Known limitations | Including PII detection limits, finite test set, single-host topology. |
| Decision inputs | Pass or fail against each declared threshold and each gate in 9.4. No activation decision is written here (principle 6). |

### 12. Feedback review and sanitization

```mermaid
flowchart TD
  A[Operator annotates plan, incorrect result or failure] --> B[POST feedback: stored as unreviewed]
  B --> C[Sanitization: Presidio + deterministic allowlist, remove identifiers]
  C --> D{Independent reviewer, not the author}
  D -- reject --> E[Rejected with reason, audit event]
  D -- accept --> F[Reviewer writes expected result independently]
  F --> G[New dataset version, immutable, split assigned]
  G --> H[Grader and holdout rules apply]
  H --> I[Used in next evaluation]
  I -.-> J[No automatic prompt change, no retraining, no automatic activation]
```

Rules:
- Feedback is stored as `unreviewed` and excluded from every dataset and context until reviewed (RF-08, `feedback` table, H§7).
- Sanitization runs before review display and again before inclusion. A sanitization failure fails closed (H§9).
- The reviewer writes the expected result. The feedback author's suggested answer is input, not the oracle.
- Inclusion creates a new dataset version and a new content hash. Existing versions are unchanged.
- Whether new feedback cases go to dev or holdout is decided by the reviewer; a case derived from a holdout failure is not placed back into holdout (see OI-02).
- Feedback never mutates production prompts or models and never promotes an activation (EVAL-26, EVAL-29).


_Source: docs/EVALUATION_SPEC.md._

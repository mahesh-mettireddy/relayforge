# Known limitations

State of the integration candidate on 4 December 2026. Each item names its evidence. Nothing here is hidden
behind a skip: the CI jobs named below fail while the item is open.

## Demo initialization

| Item | Effect | Evidence |
|---|---|---|
| Native ARM64 startup passed for `d958272`. | A clean GitHub ARM64 runner built the demo, bootstrapped its workspace, completed the deterministic Shadow run, checked a real login, built the backup image and reset the stack. OCI host verification is pending. | [Native ARM64 CI](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47331579610) |
| The mandatory browser gate remains open. | Required governed journeys need genuine persisted approval, activation and live-run records. The L1 profile keeps these operations gated, and the distinct hosted L1 browser suite cannot satisfy the full gate. | [Full browser CI](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47287823205) |

## Evaluation and activation

| Item | Effect |
|---|---|
| The demo's evaluation run is `INCONCLUSIVE`, not `PASS`. | Seven gates are measured by other suites (privacy canaries, tenant isolation, dispatch, audit, approval binding). The demo stack mounts no measurement set (`RELAYFORGE_EVAL_MEASUREMENTS_DIR` is unset), so those gates are unmeasured and unmeasured never passes. By construction (code reading, not a recorded demo run), the provisioned run reports business correctness, exact decimals, inconclusive detection and zero shadow writes, and an overall `INCONCLUSIVE`. |
| No activation exists in the demo, and none can be published for the committed dataset. | Activation needs a passing holdout run and a recorded independent review of the dataset (EVAL-04). The committed dataset records no reviewer. In the test harness the holdout run under `thresholds.v2.json` is `PASS` with real measurements and the activation is still refused with `NO_INDEPENDENT_REVIEWER`. Recording the review is an owner action. |
| The evaluation numbers come from a small synthetic dataset. | Dev: 13 of 13 business cases, 11 of 11 exact decimal, 4 of 4 expected inconclusive. Holdout: 10 of 10, 8 of 8, 5 of 5. The seven external gates are counts of failing tests in suites chosen in advance (for example 0 of 689 for cross-tenant, 20 of 20 canaries detected). A zero means those tests passed, not that no leak exists. See `docs/governance/eval-thresholds-declaration.md`. |
| The legacy baseline script is wrong on some cases. | It matched the independent expected outcome in 7 of 11 dev and 6 of 8 holdout reconciliation cases. Agreement with it is never used as correctness. |
| Threshold declaration v1 is superseded. | Its grader hash did not cover the verdict code. `thresholds.v2.json` and its schema 2 declaration cover nine grader files. The provisioning-scoped publisher, evaluator and activator exist only under the `ci` and `demo` profiles, and the `demo` extension awaits an owner decision (`docs/governance/demo-provisioning-decisions.md`). |

## Gated features

| Item | Effect |
|---|---|
| Governed writes (L2) are behind the write-capability registration gate (ADR-22, `scripts/ci/check_write_gate.py`). | No deployment profile enables a write capability until T09, T12, T13, T14, T16, T17 and T22 are verified in CI. The executor, approvals, reconciliation and recovery are tested against the example ticket service in the reliability suites, not in the demo deployment. |
| Live model inference needs a provider key that is not in the repository. | Without a key, planning steps fail with a model-unavailable code and no plan is invented. Model latency, provider throttling and live evaluation (`ci-eval`) are not measured. |
| The demo makes no live model call. | The shadow run and the evaluation are deterministic. No AI response is shown or scored in the demo, and the evaluation does not measure model answer quality. |
| The write gate checks a committed file, not GitHub. | `check_write_gate.py` requires `run-url\|commit-sha\|job\|tests` evidence that names each required test. It cannot show that a run exists or passed, so it stays closed here and an open gate would still need a CI attestation (B2-08, `docs/SECURITY.md` section 14). |
| A threshold declaration dates itself. | `create_run` refuses a declaration dated before the dataset's creation or registration time or more than five minutes in the future (B3-02). A date inside that window is trusted as written; the Git history of the declaration file is the record (`docs/SECURITY.md` section 14). |

## Deployment

| Item | Effect |
|---|---|
| Single Docker host, one PostgreSQL and the Temporal server in Compose. | No high availability, no failover, no measured recovery time objective. Backup and restore are a documented drill (`docs/operations/T25_RECOVERY_DRILL.md`), not automatic. |
| Session cookies are Secure. | The demo works on `http://localhost:8080` (directly or through an SSH tunnel). Any other address needs HTTPS through a TLS proxy run by the operator. |
| OCI deployment is unverified. | The [OCI runbook](../runbooks/OCI_MOBILE_OPERATIONS.md) covers the private bootstrap and mobile SSH access. Stable DNS, public TLS, the protected deployment workflow and hosted browser acceptance remain open. |
| No hosted public URL exists. | The demo runs on the operator's own host. |

## Supply chain

| Item | Effect | Evidence |
|---|---|---|
| api and worker images: `aws-smithy-json` 0.62.3 (CVE-2026-18140, HIGH) inside the temporalio 1.37.0 wheel, the newest release. | The CRITICAL,HIGH gate of `ci-supply-chain` fails for these images until temporalio ships a build with 0.62.7 or later. | [IMAGE_VULNERABILITY_REMEDIATION.md](../operations/IMAGE_VULNERABILITY_REMEDIATION.md) |
| Frontend, gateway and Caddy passed the image gate. | The latest completed scan reviewed for the native ARM build still failed on API and worker. | [Supply-chain CI](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47331579534) |
| `THIRD_PARTY_NOTICES.md` lists two packages with an UNKNOWN licence field (colorama, tzdata). | Manual review before a release. | `THIRD_PARTY_NOTICES.md` |

## Measurements

| Item | Effect |
|---|---|
| Performance figures come from `tests/performance` on one development host and exclude inference. | They are not a capacity claim. Concurrency above 25 admissions and more than 100 accepted workflows were not measured. |
| The demo footprint is an idle measurement. | Memory and CPU under load are not measured; disk use is recorded by the `demo-up` job once it runs. |
| Chaos tests cover worker and relay SIGKILL, authority changes during an interrupted dispatch, duplicate delivery and cross-tenant probes. | Database and Temporal server crashes, network partitions and clock skew are not injected. |

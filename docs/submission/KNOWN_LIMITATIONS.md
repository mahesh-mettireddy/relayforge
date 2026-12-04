# Known limitations

State of the integration candidate on 4 December 2026. Each item names its evidence. Nothing here is hidden
behind a skip: the CI jobs named below fail while the item is open.

## Demo initialization

| Item | Effect | Evidence |
|---|---|---|
| Native ARM64 startup passed for `d958272`. | A clean GitHub ARM64 runner built the demo, bootstrapped its workspace, completed the deterministic Shadow run, checked a real login, built the backup image and reset the stack. OCI host verification is pending. | [Native ARM64 CI](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47331579610) |
| The mandatory browser gate remains open. | Required governed journeys need genuine persisted approval, activation and live-run records. The L1 profile keeps these operations gated, and the distinct hosted L1 browser suite cannot satisfy the full gate. | [Full browser CI](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47287823205) |

## Gated features

| Item | Effect |
|---|---|
| Governed writes (L2) are behind the write-capability registration gate (ADR-22, `scripts/ci/check_write_gate.py`). | No deployment profile enables a write capability until T09, T12, T13, T14, T16, T17 and T22 are verified in CI. The executor, approvals, reconciliation and recovery are tested against the example ticket service in the reliability suites, not in the demo deployment. |
| Live model inference needs a provider key that is not in the repository. | Without a key, planning steps fail with a model-unavailable code and no plan is invented. Model latency, provider throttling and live evaluation (`ci-eval`) are not measured. |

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

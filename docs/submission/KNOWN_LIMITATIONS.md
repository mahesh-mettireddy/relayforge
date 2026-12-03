# Known limitations

State of the integration candidate on 3 December 2026. Each item names its evidence. Nothing here is hidden
behind a skip: the CI jobs named below fail while the item is open.

## Demo initialization

| Item | Effect | Evidence |
|---|---|---|
| The provisioning entry point (`ensure-demo-workspace`) reports `connector_instance`, `connector_revision`, `contract_draft` and `reconciliation_records` as `NOT_AVAILABLE`, and has flags for the operator and reviewer only. | `scripts/demo/up.sh` starts the stack and provisions those two users, then exits 3 and lists the missing steps. The publisher, evaluator and activator logins exist in Dex but have no workspace membership. The connector, workflow template and reconciliation data must be created through the application, not by the script. | `backend/src/relayforge/application/provisioning/service.py` (`DEMO_STEPS`); `ci-integration` job `demo-up` |
| Browser journeys that need a real run, an approval, an evaluation or an activation skip with a named precondition. | `auth.runs.spec.ts` (14 tests) and the activation test in `auth.config.spec.ts` do not pass until the stack holds those records, created through application workflows. | ci-browser run [47199002457](https://github.com/mahesh-mettireddy/relayforge/actions/runs/47199002457) |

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
| The frontend image installs a pinned nginx package for x86_64. | The images build on x86_64 hosts only. |
| No hosted public URL exists. | The demo runs on the operator's own host. |

## Supply chain

| Item | Effect | Evidence |
|---|---|---|
| api and worker images: `aws-smithy-json` 0.62.3 (CVE-2026-18140, HIGH) inside the temporalio 1.37.0 wheel, the newest release. | The CRITICAL,HIGH gate of `ci-supply-chain` fails for these images until temporalio ships a build with 0.62.7 or later. | [IMAGE_VULNERABILITY_REMEDIATION.md](../operations/IMAGE_VULNERABILITY_REMEDIATION.md) |
| Caddy: `go-jose/v3` v3.0.5 (CVE-2026-116587, HIGH), no fixed release. | The Caddy image fails the same gate. | same |
| The move of the backend images to Alpine 3.24 and the Caddy rebuild were verified on reproduced image filesystems, not yet by a CI image build. | The next `ci-supply-chain` run is the measurement. | same |
| `THIRD_PARTY_NOTICES.md` lists two packages with an UNKNOWN licence field (colorama, tzdata). | Manual review before a release. | `THIRD_PARTY_NOTICES.md` |

## Measurements

| Item | Effect |
|---|---|
| Performance figures come from `tests/performance` on one development host and exclude inference. | They are not a capacity claim. Concurrency above 25 admissions and more than 100 accepted workflows were not measured. |
| The demo footprint is an idle measurement. | Memory and CPU under load are not measured; disk use is recorded by the `demo-up` job once it runs. |
| Chaos tests cover worker and relay SIGKILL, authority changes during an interrupted dispatch, duplicate delivery and cross-tenant probes. | Database and Temporal server crashes, network partitions and clock skew are not injected. |

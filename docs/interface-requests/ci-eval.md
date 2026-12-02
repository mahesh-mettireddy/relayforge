# SRE interface requests from the Pi gateway work (TASK-08, TASK-12, TASK-26, TASK-55)

CI and the deployment images are SRE-owned, so these are requests, not edits. Nothing here was applied.

## 1. `ci-eval` spikes job (`ci-eval.patch`)

Apply with `git apply docs/interface-requests/ci-eval.patch`. The patch passes `actionlint`.

* Triggers: `workflow_dispatch` and pushes to `chore/ci-strategy` and `integration/**` only. The nightly schedule
  and the `main` push trigger are removed. There is no `pull_request` trigger, so fork and PR code never reaches
  the `model-eval` environment.
* New job `spikes`, `environment: model-eval`, runs only when the `gate` job found the secret. It builds the
  gateway, starts the repository's squid egress proxy (`deploy/squid/squid.conf`) with the model host as the only
  allowed destination, and starts the gateway with `HTTPS_PROXY` and `NODE_USE_ENV_PROXY=1`.
* `RELAYFORGE_MODEL_API_KEY` reaches one step only, as the env variable `KEY`. The step writes it to a 0600 file,
  unsets it, then starts the gateway, which reads the file. The key is never an argument and never echoed. The
  secret directory is removed and the outputs pass `scripts/ci/redact_logs.py` before upload.
* Model profile: provider, model and host come from the environment variables `RELAYFORGE_MODEL_PROVIDER`,
  `RELAYFORGE_MODEL_ID` and `RELAYFORGE_MODEL_HOST` of `model-eval` (variables, not secrets). They must be set by
  the owner; the job fails if any is empty.
* Steps: `scripts/eval/spk01_proposal.py` (SPK-01 strict proposal with provider-reported usage, SPK-07
  availability) and `scripts/eval/token_calibration/calibrate.py` (estimator against provider usage). Both exit
  0 only on a real measurement and 2 (BLOCKED) without a credentialed gateway. The `result` job fails when the
  spikes job does not succeed while credentials are present.
* Artifacts: `spk01-result.json`, `token-calibration.md` and `gateway.log` (counters and codes only).

## 2. Gateway image Node.js version

`deploy/docker/gateway.Dockerfile` and `reasoning-worker/.nvmrc` pin Node 22.19.0. Node uses `HTTPS_PROXY` for
`fetch` only with `NODE_USE_ENV_PROXY=1`, and only from 22.21.0 (or 24.5.0). On 22.19.0 the proxy would be bypassed
silently, so the gateway now refuses to start with a provider key on such a runtime
(`reasoning-worker/src/config.ts`, `supportsEnvProxy`). Without a key nothing changes and the image keeps working.
Request: bump the image and `.nvmrc` to 22.21.0 or later before a key is mounted in Compose.

## 3. Compose gateway environment

`deploy/compose/compose.yml` sets `HTTPS_PROXY` for the gateway but not `NODE_USE_ENV_PROXY=1`, `MODEL_PROVIDER`,
`MODEL_ID` or `MODEL_ALLOWED_HOST`. With a key mounted the gateway refuses to start until all are set (fail closed).
Request: add them together with the key secret when Compose gets a model profile.

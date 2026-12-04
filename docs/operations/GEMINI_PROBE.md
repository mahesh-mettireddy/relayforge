# Gemini live probe: dispatch, approval and evidence

Status on 4 December 2026: **live inference has not been executed.** No Gemini response exists in this repository,
in any CI run of the candidate, or in any submission text. The deterministic Shadow run and the evaluation never
call a model. Do not describe the demo as AI inference until the artifact described below exists and has been read.

## What the probe does

Workflow: `.github/workflows/gemini-probe.yml` (read on `75b5f9e`). Manual dispatch only.

| Job | What it enforces |
|---|---|
| `validate` | The run is on `refs/heads/integration/relayforge-candidate`, and the input `reviewed_sha` equals `GITHUB_SHA`, the tip of that branch at dispatch time. A later push to the branch makes an older dispatch invalid. |
| `probe` | Runs in the protected environment `model-eval`. Checks out the SHA, builds the pinned gateway image, starts the gateway and the egress proxy with only `generativelanguage.googleapis.com` allowed, mounts the key as a read-only file, and runs `scripts/eval/spk01_proposal.py` once from a pinned, read-only container that is attached only to the internal model network. Provider `google`, model `gemini-3.1-flash-lite`. |
| artifact | `gemini-probe-result` holds `result.json` only. |

The request is one synthetic proposal: a trusted instruction, a task state and a synthetic evidence section. No
tenant, customer or demo data is sent. The probe sends one request and retries nothing.

`ci-eval.yml` is a different, broader workflow (it also runs in `model-eval`). Do **not** use it for this check:
its `live-evals` job runs `pytest -m "live_provider"` and `python -m relayforge_evals.run`, and neither a test with
that marker nor a `relayforge_evals` module exists on the candidate (searched on `75b5f9e`). Dispatching it with a
key would send the key into a job that cannot produce the evidence. Without a key it reports `BLOCKED`, which is
honest and harmless.

## Environment protection (read from the GitHub API on 4 December 2026)

| Rule | Value |
|---|---|
| Deployment branches | custom policy, one entry: `integration/relayforge-candidate` |
| Required reviewers | `mahesh-mettireddy`; `prevent_self_review` is false |
| Admin bypass | not allowed (`can_admins_bypass` false) |

The secret `RELAYFORGE_MODEL_API_KEY` is held in this environment. This pass did not read it, and the API refuses
to list it to this identity.

## Exact commands (owner, from a clone with `gh` authenticated)

1. Pick the SHA to approve. It must be the current tip of the candidate branch, and the owner must have reviewed it:

   ```
   SHA=$(gh api repos/mahesh-mettireddy/relayforge/commits/integration/relayforge-candidate --jq .sha)
   echo "$SHA"
   ```

   Compare it with the SHA in the latest comment on PR #46.

2. Dispatch (the only input is `reviewed_sha`):

   ```
   gh workflow run gemini-probe.yml \
     --repo mahesh-mettireddy/relayforge \
     --ref integration/relayforge-candidate \
     -f reviewed_sha="$SHA"
   ```

3. Find the run: `gh run list --repo mahesh-mettireddy/relayforge --workflow gemini-probe.yml --limit 1`.

4. Approve. `validate` runs by itself. The `probe` job then waits for the environment. In the run page choose
   **Review deployments**, tick `model-eval`, and approve only after checking the SHA, provider `google`, model
   `gemini-3.1-flash-lite` and host `generativelanguage.googleapis.com` against the workflow file at that SHA.
   This is the step that releases the key. The key is not available to any job before it.

5. Download the evidence (`gh run download <run-id> --repo mahesh-mettireddy/relayforge -n gemini-probe-result`).

## Expected sanitized evidence

`result.json` holds codes and counts only, never prompt or answer text:

| Field | Meaning |
|---|---|
| `status` | `PASSED`, `FAILED` or `BLOCKED` (no gateway or no configured credential) |
| `checks` | six booleans: `status_ok`, `kind_valid`, `input_tokens_actual`, `output_tokens_actual`, `model_id_reported`, `availability_available` |
| `proposal_kind` | one of `propose_action`, `clarify`, `finish`, `replan` |
| `input_tokens`, `output_tokens` | provider-reported counts |
| `model_id_reported` | must match `gemini-...` |
| `latency_ms` | one request, one network path |
| `build_sha`, `run_id`, `run_attempt`, `provider` | must equal the approved SHA and this run |
| on failure | `failure_code`, `provider_http_status`, `provider_google_reason`, `provider_diagnostic` from fixed lists |

## How to verify the result

- `build_sha` equals the SHA you approved, `provider` is `google`, `status` is `PASSED` and all six checks are true.
- `grep -E "AIza|Bearer|api[_-]?key" result.json` finds nothing. The artifact must not contain the key.
- `PASSED` proves one protocol round trip through the gateway on that SHA. It does **not** show answer quality,
  throughput, quota, or that a RelayForge workflow uses a model. The demo profile still makes no model call.
- A `FAILED` or `BLOCKED` result is evidence too. Record it as it is. Do not rerun until it passes without recording
  the earlier attempts.
- After a `PASSED` run, record the run URL and SHA in `docs/operations/OWNER_ACTIONS.md` item 1. Only then may a
  document say the provider path was checked live, and only for that probe.

## What stays out of scope

Provider keys are never put in the repository, a pull request, a log or a screenshot. This pass did not dispatch the
probe, approve the environment or read the key.

# Model provider configuration (DEPLOYMENT section 5, D-A05, H§15)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- A provider key the owner is entitled to use. Kiro credits are not a model inference entitlement (DEPLOYMENT.md section 11). None is configured on the planning host.
- The provider hostname is on the egress allowlist `deploy/squid/allowed-hosts.txt`. The gateway reaches the internet only through `egress-proxy`.

## Commands

```
cat deploy/squid/allowed-hosts.txt
docker compose -f deploy/compose/compose.yml --profile demo up --wait -d egress-proxy gateway
curl -fsS http://127.0.0.1:8081/health/ready   # from inside the model-internal network, for example with docker exec
```
To enable a provider: add the key file to the secrets directory, set `MODEL_PROVIDER_KEY_FILE` for `gateway` in a compose override (the base file leaves it unset on purpose), and recreate only `gateway`. Do not edit the base compose file in this runbook.

## Expected

- Without a key the gateway is live and ready and reports `model_available=false`. Model steps fail with the typed failure `MODEL_UNAVAILABLE`. With a key it reports `model_available=true` without spending tokens.

## Verification

- A readiness check must not spend provider tokens. Verify with the gateway's own tests: `npx vitest run` in `reasoning-worker`. A real provider call is a separate, owner-approved action.

## Recovery

- On provider errors the circuit breaker opens and deterministic steps continue. Remove the key file and recreate `gateway` to return to `MODEL_UNAVAILABLE` mode.

## Known limitations

- No provider call has been made from this deployment. Provider rate limits and cost are unknown.
- Whether the allowlist file contains the intended provider host must be checked by the owner.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

## Bounded evaluation on an owner-controlled machine

Use an existing machine and a separate Gemini test project with billing disabled and a confirmed free quota for the selected model. If those conditions cannot be verified, stop before making a request. Keep the GitHub environment secret in GitHub. Provision a separate key through the provider on the owner machine, keep it in a private local file outside the checkout, and mount it read-only into the gateway only.

Review the exact checkout first. Set the model provider and model ID in the local override, allow only `generativelanguage.googleapis.com` through Squid, and require `NODE_USE_ENV_PROXY=1`. Use synthetic input only. Run the existing `scripts/eval/spk01_proposal.py` probe once with its bounded proposal request against the local gateway, using its separate gateway token signer. Stop on an error or quota refusal. Record the commit, provider, model, measured usage and verdict. Retain sanitized results only and revoke the disposable key after the run. The synthetic protocol test remains separate evidence. This local probe does not satisfy the GitHub release gate.

## GitHub manual Gemini probe

Use the Gemini protocol probe workflow only on `integration/relayforge-candidate` and enter the full SHA reviewed by the owner. GitHub must make the workflow available for manual dispatch, which normally requires the workflow file on the default branch. Approve the `model-eval` deployment only after matching the run SHA to the reviewed commit and confirming the Gemini quota and spend limits. The job uses `google`, `gemini-3.1-flash-lite` and `generativelanguage.googleapis.com`. It makes one synthetic proposal call with a declared 2,048-input-token budget, a 512-output-token cap and a 30-second deadline. It executes no tools and makes no application writes.

The probe requires actual reported usage and a single valid provider-reported Gemini model version from the response stream. The gateway leaves the model version unknown if it is absent, invalid or conflicting. Offline protocol tests exercise the configured model and this metadata handling. Live authentication and inference still require owner approval and execution. The mandatory live evaluation suite has separate acceptance requirements.

For application acceptance, first prepare the existing disposable CI workspace with the
`ensure-demo-workspace --prepare-gemini-shadow` provisioning flag, the separate engineer and
publisher identities, and `RELAYFORGE_RELEASE_PROFILE=l1-shadow`. The guard requires the exact
`ci-workspace` and `http://localhost:8080/dex` issuer. Omit the evaluator, activator and
`--start-shadow-run` flags for this operation. It publishes a separate advisory contract when a
publisher is supplied. It does not start a run or configure a credential.

After approval and successful provider verification, configure the protected gateway with the same
provider and model and have the synthetic operator start exactly one Shadow run of
`settlement-reconciliation-gemini-advisory`. The contract reserves at most one model call with a
4,096-token context ceiling and a 512-token output ceiling. Existing privacy and policy checks
still determine what is sent. Verify the persisted report, the separate report-bound advisory,
and the provider usage. A missing advisory is a failed or unavailable live check. The separate
deterministic contract remains available for reconciliation.

If the workflow is missing on the default branch, the owner may review a dispatch-only bootstrap at the same workflow path. Its sole job should fail with a message directing the operator to the candidate branch. It needs no checkout, environment binding, credentials or token permissions. Once GitHub registers the path, select the candidate branch and confirm that the run has the reviewed candidate SHA before approving the environment job.

### Diagnose Gemini without inference

Run this preflight from the gateway network with the deployed `HTTPS_PROXY`
configuration and Node 22.23.5. Leave `GOOGLE_METADATA_APPROVED` unset for the
credential-free run. Any HTTP response distinguishes a reachable HTTPS route
from a transport failure. The unauthenticated status cannot establish entitlement.

For the authenticated metadata check, obtain separate owner approval first.
Then set `GOOGLE_METADATA_APPROVED=1` and point `MODEL_PROVIDER_KEY_FILE` at the
existing mounted secret. The command issues a single five-second GET for the
configured model, follows no redirects, discards the response body and prints
only the status or a fixed transport failure message. It does not generate content.

```sh
NODE_USE_ENV_PROXY=1 node --input-type=module <<'JS'
import { readFile } from "node:fs/promises";
const headers = {};
if (process.env.GOOGLE_METADATA_APPROVED === "1") {
  try {
    const key = (await readFile(process.env.MODEL_PROVIDER_KEY_FILE, "utf8")).trim();
    if (!key) throw new Error();
    headers["x-goog-api-key"] = key;
  } catch {
    console.error("Model metadata credential unavailable");
    process.exit(2);
  }
}
try {
  const response = await fetch(
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite",
    { headers, redirect: "error", signal: AbortSignal.timeout(5000) },
  );
  console.log(response.status);
  void response.body?.cancel().catch(() => {});
  if (process.env.GOOGLE_METADATA_APPROVED === "1" && !response.ok) process.exitCode = 1;
} catch {
  console.error("Model metadata transport failed");
  process.exitCode = 2;
}
JS
```

A metadata 200 confirms access to the model resource. Streaming inference still
requires its own evidence. Compare request fields with the
[Gemini thinking guide](https://ai.google.dev/gemini-api/docs/thinking) and
[GenerateContent API](https://ai.google.dev/api/generate-content).

Google's [API key guidance](https://ai.google.dev/gemini-api/docs/api-key)
describes rejection of unrestricted standard API keys and service-account binding
for new AI Studio authorization keys. This is a possible cause of the earlier
probe failure. The recorded evidence does not establish the key type or policy.
Google documents the non-inference endpoint in the
[Models API](https://ai.google.dev/api/models). Authenticated metadata checks
and live inference remain deferred until the owner is available.

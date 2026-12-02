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

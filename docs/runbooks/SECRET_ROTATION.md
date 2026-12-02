# Secret rotation (DEP-RB-06, T28)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- The secret inventory: names and consumers only, never values (DEPLOYMENT.md DEP-RB-06 step 1).
- A maintenance window if the target system cannot hold two credentials at once.

## Commands

```
umask 077
head -c 32 /dev/urandom | base64 | tr -d '\n=+/' > "$SECRETS_DIR/<name>.new"
```
Database role password: change the role password with an administrative session, then replace the secret file (`mv "$SECRETS_DIR/<name>.new" "$SECRETS_DIR/<name>"`), then recreate only the consumers one at a time, for example `docker compose -f deploy/compose/compose.yml up -d --force-recreate worker`. After each, check readiness. Never place the value on a command line.

## Expected

- The consumer is ready with the new value. The old value is rejected after revocation.

## Verification

- An authenticated operation works with the new secret and fails with the old one. The audit log records the secret name, version reference and operator, not the value.
- `python scripts/ci/redact_logs.py` over recent logs finds no value.

## Recovery

- If a consumer fails after rotation, restore the previous file for that consumer only if the old credential is still valid and not leaked. If it may have leaked, rotate again and follow [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md).

## Known limitations

- The rotation period is a customer policy value and is not set here.
- Signing key overlap (old tokens valid until expiry) depends on application support that is not implemented yet.
- The gateway token secret `gateway_hs256` is shared by `gateway` and `worker`, so both must be recreated together.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

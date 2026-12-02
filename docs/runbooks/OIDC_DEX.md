# OIDC with Dex (DEPLOYMENT 4.2, DEP-25)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- `SECRETS_DIR` set. A `dex_config.yaml` rendered outside the repository from `deploy/dex/config.yaml.example` (the template has `staticClients: []` and `staticPasswords: []`).
- The issuer URL in the config matches the URL users reach through `caddy` (`/dex/*` is proxied to `dex:5556`).

## Commands

```
docker compose -f deploy/compose/compose.yml --profile dev --profile demo config --quiet
docker compose -f deploy/compose/compose.yml --profile demo up --wait -d dex caddy
docker compose -f deploy/compose/compose.yml logs --tail 50 dex
curl -fsS http://127.0.0.1:8080/dex/.well-known/openid-configuration
```
Password hashes are bcrypt and are written by the admin script into the secrets directory only. For CI, `scripts/ci/make_ci_secrets.sh` renders a config with a `mockCallback` connector and no users.

## Expected

- The discovery document is returned and its `issuer` equals the configured issuer. The key set endpoint lists at least one key.

## Verification

- The identity code that consumes it is covered by tests under `tests/unit/identity` (identity config, JWKS, login state). Run `python -m pytest tests/unit/identity -q` in the backend environment. That tests the library code, not this deployment.
- Separate operator, reviewer and admin accounts exist and none of their passwords is in the repository.

## Recovery

- If the issuer differs from the public URL, tokens are rejected. Fix `issuer` in the rendered config and restart `dex` only. Revoke sessions after a config leak.

## Known limitations

- The admin script that renders the Dex user config with the three account roles is not in the repository.
- Dex uses `storage: memory` in the template, so sessions and refresh tokens are lost when `dex` restarts.
- The login route is in `backend/src/relayforge/api/auth/router.py`. It is not served by any process until the `api` entry point exists.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

# Demo initialisation (DEPLOYMENT 8.3, DEP-RB-01 step 4, DEP-25)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- [INSTALL.md](INSTALL.md) and [CONFIG_SECRETS.md](CONFIG_SECRETS.md) are done and the `demo` profile config validates.
- Operator, reviewer and admin accounts are decided. Judge credentials go only in the private submission form, never in the repository, logs or screenshots.

## Commands

```
docker compose -f deploy/compose/compose.yml --profile demo config --quiet
docker compose -f deploy/compose/compose.yml --profile demo up --build --wait -d
docker compose -f deploy/compose/compose.yml ps
```
Seed data for the example ticket service and example database, and the admin script that renders the Dex user config, are specified in DEPLOYMENT.md but are not in the repository. Do not invent them. Until they exist the demo cannot be initialised beyond the infrastructure above.

## Expected

- Infrastructure services healthy as in [INSTALL.md](INSTALL.md). No demo application data exists yet.

## Verification

- List what is missing: `ls deploy/` shows no example service, no demo seed and no admin script. Record each as NOT IMPLEMENTED in the release record.

## Recovery

- Return to a clean state with `docker compose -f deploy/compose/compose.yml --profile demo down`.

## Known limitations

- The `api`, `relay` and `worker` entry points (`backend/src/relayforge/entrypoints/api.py`, `relay.py`, `worker.py`) contain only a docstring at the time of writing, so the `app` profile cannot start a working application yet. Steps that need them are written from DEPLOYMENT.md and cannot be run.
- The compose file defines no `example-tickets`, `example-postgres`, `example-mcp` or `otel-collector` service, although DEPLOYMENT.md lists them.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

# Safe demo reset (DEP-RB-02, DEP-15)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- The profile is `demo`. The reset must never run in another profile. No real external effect is possible from the demo example services.
- A clean demo baseline backup taken after first-time setup, or a reset command that recreates scoped demo resources.

## Commands

```
docker compose -f deploy/compose/compose.yml --profile demo stop caddy
docker compose -f deploy/compose/compose.yml --profile demo ps
```
Then, in order: revoke demo activations and sessions through the admin actions, let in-flight runs finish or cancel them through normal commands (an unknown outcome is reconciled or recorded, never dropped), restore the baseline for the application database ([BACKUP_RESTORE.md](BACKUP_RESTORE.md)) or run the documented reset command, reseed the example services, rotate exposed demo credentials, restart, check health, run the smoke journey, restart `caddy`.

## Expected

- The demo returns to the baseline. Health passes before `caddy` is started again.

## Verification

- Health per [STARTUP_HEALTH.md](STARTUP_HEALTH.md). The reset is recorded in the operations log.

## Recovery

- If the reset fails halfway, leave `caddy` stopped and report. Do not delete `pg-data` without a backup.

## Known limitations

- The reset command and the demo baseline do not exist. This runbook is a procedure shell until they do. It must live under demo tooling and must not be in production images (INV-20).
- The `api`, `relay` and `worker` entry points (`backend/src/relayforge/entrypoints/api.py`, `relay.py`, `worker.py`) contain only a docstring at the time of writing, so the `app` profile cannot start a working application yet. Steps that need them are written from DEPLOYMENT.md and cannot be run.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

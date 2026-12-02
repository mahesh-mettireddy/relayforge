# Roll forward and rollback (DEPLOYMENT section 6, ADR roll-forward default)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- A release record with the previous image digests and a backup identifier for any destructive migration.
- The release gate result: `python scripts/ci/release_gate.py` and `scripts/ops/release_gate_extension.py` (see [CI_INTEGRATION_PATCH.md](../operations/CI_INTEGRATION_PATCH.md)).

## Commands

```
docker compose -f deploy/compose/compose.yml --profile app run --rm migrate
docker compose -f deploy/compose/compose.yml --profile app up -d --build api relay worker
docker compose -f deploy/compose/compose.yml ps
```
Roll forward is the default: fix the defect and release again. Rollback of code only is allowed when the schema is still inside the supported range of the older release (expand and contract migrations). Rollback of schema means restore from the pre-migration backup with reconciliation ([BACKUP_RESTORE.md](BACKUP_RESTORE.md)) or a down migration that was tested.

## Expected

- The `api` readiness check passes only when the schema version is inside the range the release declares.

## Verification

- Health per [STARTUP_HEALTH.md](STARTUP_HEALTH.md). Record the version, schema revision and result.

## Recovery

- If readiness fails on a version mismatch, do not start `relay` or `worker`. Choose roll forward or restore, never an ad hoc schema edit.

## Known limitations

- The `api`, `relay` and `worker` entry points (`backend/src/relayforge/entrypoints/api.py`, `relay.py`, `worker.py`) contain only a docstring at the time of writing, so the `app` profile cannot start a working application yet. Steps that need them are written from DEPLOYMENT.md and cannot be run.
- In `deploy/compose/compose.yml` the `migrate` service sets no `RELAYFORGE_MIGRATE_DSN` and mounts no database secret, so `relayforge.entrypoints.migrate` exits with code 2 as the file stands. Fixing that is a change to `deploy/`, which is outside this session's scope.
- Down migrations were not tested for production data in this session.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

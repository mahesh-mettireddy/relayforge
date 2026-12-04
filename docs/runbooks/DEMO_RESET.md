# Safe demo reset (DEP-RB-02, DEP-15)

Part of the [runbook index](README.md). The demo reset is `scripts/demo/reset.sh`. It exists only under `scripts/demo/` and is never part of a production image (INV-20).

## Preconditions

- The profile is `demo`. The reset deletes everything the demo created: never run it against a production Compose project.
- Take a backup first if the data matters ([BACKUP_RESTORE.md](BACKUP_RESTORE.md), `backup` profile).

## Commands

```
scripts/demo/down.sh          # stop, keep data and secrets
scripts/demo/reset.sh --yes   # delete volumes (pg-data, example data, backups), .demo/ secrets, users and tenant id
scripts/demo/up.sh            # a new install with new secrets and new passwords
```
Without `--yes` the reset refuses. `reset.sh` runs `docker compose down --volumes --remove-orphans` for the demo project and removes `.demo/`. Because the secrets are regenerated, every credential of the old install is void, which covers the rotation of exposed demo credentials.

## New session for the next audience

- The reset is a host operation by design. The application has no global reset button and no API route that deletes a workspace, so a signed-in demo user can never erase another user's data. Authorization is possession of the Docker host and a typed `--yes`. Each demo user is a separate identity with a separate role (`scripts/demo/lib.sh`, `DEMO_ROLES`), and workspace isolation is enforced by row-level security, not by the reset.
- To hand the demo to a new audience without waiting for a rebuild, keep the install and start from the Overview card "Explore Financial Reconciliation". It walks the existing records read-only. Use `reset.sh --yes` and `up.sh` only when you need new credentials or a clean database.

## Expected

- No `relayforge` volumes or containers remain. `up.sh` then provisions a fresh workspace, and starts a new shadow run when supported.

## Verification

- `scripts/demo/check.sh` after `up.sh`. The reset is recorded in the operations log.

## Recovery

- If `reset.sh` stops halfway, run it again. To keep the database, use `down.sh` instead and restore from a backup only into an empty target ([BACKUP_RESTORE.md](BACKUP_RESTORE.md)).

## Known limitations

- There is no partial reset to a stored baseline: a reset recreates the install. The backup volume is deleted with the others.

## Exercised

NO. Not run in the authoring session (no Docker). `down.sh`, then `up.sh` is exercised by the `demo-up` job of `.github/workflows/ci-integration.yml`; `reset.sh` is covered by static tests in `tests/ci/test_demo_scripts.py`.

# Temporal schema initialisation (DEPLOYMENT section 6, DEP-RB-01)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- `postgres` healthy. The databases `temporal` and `temporal_visibility` and the roles `temporal` and `temporal_schema` exist (`deploy/postgres/01-roles.sh`).
- The secret file `pg_temporal_schema` is present.
- The pinned image `temporalio/admin-tools:1.26.2` and `temporalio/server:1.26.2` match each other (see `deploy/compose/compose.yml`).

## Commands

```
docker compose -f deploy/compose/compose.yml --profile demo up --wait -d postgres
docker compose -f deploy/compose/compose.yml --profile demo up temporal-schema
docker compose -f deploy/compose/compose.yml --profile demo up --wait -d temporal
```
`temporal-schema` runs `temporal-sql-tool setup-schema` and `update-schema` for both databases with the `temporal_schema` role. The application `migrate` job has no Temporal credentials.

## Expected

- `temporal-schema` exits 0 and is not restarted (`restart: no`). `temporal` then reports healthy on port 7233 inside the `control` network.

## Verification

- `docker compose -f deploy/compose/compose.yml ps -a temporal-schema` shows exit code 0.
- Tables exist in both Temporal databases and are owned by `temporal_schema`. The `temporal` role has DML only.
- Record the Temporal server version. The restore tooling needs it (`--expected-temporal-version`).

## Recovery

- Read `docker compose -f deploy/compose/compose.yml logs temporal-schema`. The tool is safe to run again for `update-schema`. If `setup-schema` fails halfway, drop and recreate the two Temporal databases on a disposable stack only, never on one holding workflow history.

## Known limitations

- Not exercised: no Docker in the writing session, so the exact tool output was not observed.
- The exact health tool for the pinned Temporal release was an open SPK-02 item. The compose file uses a TCP probe on port 7233.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

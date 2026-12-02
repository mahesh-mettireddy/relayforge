# Connector registration and secret references (DEPLOYMENT 4.2, D-A11)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- A running `api` and an admin session. Neither exists in the repository yet, see Known limitations.
- The connector credential as a file in the worker's secrets directory, named by its `secretref://<name>`. Separate read and write references (`read_secret_ref`, `write_secret_ref`). The read reference maps to a read-only database role or read-only token.

## Commands

```
umask 077
head -c 32 /dev/urandom | base64 | tr -d '\n=+/' > "$SECRETS_DIR/<secret name>"   # example for a generated credential only
```
Then register the connector revision that points at the reference through the admin API. The API route and request schema are not implemented, so no command is given. The domain rules are in `backend/src/relayforge/domain/connector.py` and `activation.py`.

## Expected

- The secret file exists with mode 600 and the worker resolves it on each use with no restart. A missing file gives a typed failure and no partial dispatch.

## Verification

- Validation, shadow and evaluation runs resolve only the read reference.
- The `api` container has no connector secret mount (`deploy/compose/compose.yml`: `api` mounts `pg_api` and `session_signing` only). Check with `config --format json` and `check_config.py`.

## Recovery

- Reconfiguring a connector creates a new revision and may invalidate the activation. Revalidate before enabling writes. To withdraw a credential, remove the file and revoke the activation.

## Known limitations

- The adapters (`backend/src/relayforge/forge/{files,mcp,rest,sql}/__init__.py`) are empty packages. No connector can be registered or resolved yet.
- `worker` mounts `pg_worker`, `pg_grader` and `gateway_hs256` only. A connector secrets mount is not in the compose file.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

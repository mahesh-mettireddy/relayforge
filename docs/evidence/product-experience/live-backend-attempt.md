# Live backend attempt (FEAT-001)

Integration base: merge of `origin/chore/ci-strategy` (b690bdd) into `feat/product-experience`.
Date of run: 2026-12-02. Host: Python 3.11.15, Node 22, root user, no docker/podman/postgres/temporal on PATH.

## Container runtimes

`docker ps` and `podman ps` both fail: `could not find a working conmon binary`. Compose-based stack is not usable here.

## Native backend: result

PostgreSQL 16.2 and the real API run natively. Temporal is not available and was not started.

Commands (venv and data dir are outside the repo, in `/projects/sandbox/`):

```
python3 -m venv /projects/sandbox/.rfvenv
/projects/sandbox/.rfvenv/bin/pip install pgserver -e ./backend pytest pytest-asyncio==1.5.0 hypothesis respx
```

Note: a non-editable `pip install ./backend` breaks Alembic, which resolves `backend/migrations` relative to the
package location. Use the editable install.

`pgserver.get_server()` fails when running as root (`useradd pgserver` cannot lock /etc/passwd). Workaround: use its
bundled binaries directly, as the `nobody` user:

```
B=/projects/sandbox/.rfvenv/lib/python3.11/site-packages/pgserver/pginstall/bin; D=/projects/sandbox/.pgdata
mkdir -p $D && chown nobody $D && chmod 700 $D
runuser -u nobody -- $B/initdb -D $D -U postgres --auth=trust
runuser -u nobody -- $B/pg_ctl -D $D -o "-p 54329 -k $D -c listen_addresses=127.0.0.1" -l $D/log start
```

Background processes do not survive between tool calls in this sandbox, so Postgres must be started and stopped in the
same shell invocation as the consumer.

Verification, run with the production Alembic revisions 0001 to 0003 applied by the test fixtures (as rf_admin) and the
real `create_app` served by uvicorn over loopback:

```
RELAYFORGE_TEST_ADMIN_DSN=postgresql://postgres@127.0.0.1:54329/postgres \
  /projects/sandbox/.rfvenv/bin/python -m pytest tests/integration/api -q
=> 47 passed
```

This covers run admission, idempotency replay/conflict, commands (pause durability), cancel, `GET /v1/runs`,
`GET /v1/runs/{id}`, SSE `/v1/runs/{id}/events`, `/health/live` and `/health/ready`, without Temporal.

## Not done: serving the API to the browser

`python -m relayforge.entrypoints.api` needs `RELAYFORGE_API_DSN` (role rf_api) plus `RF_OIDC_*`,
`RF_ALLOWED_ORIGINS` and `RF_SESSION_SIGNING_KEY_FILE`, which require an OIDC provider (Dex in compose). No identity
provider is available here, so the Playwright `stack` and `stack-auth` projects were not run. No menu is marked
INTEGRATION_VERIFIED on the strength of this attempt. The backend integration tests above exercise the API, not the
frontend.

## Frontend baseline after merge

- `npm ci`: ok. `npm run gen:api`: no diff against the committed schema.
- `npm run typecheck`, `npm run lint`: clean.
- `npx vitest run`: 26 files, 309 tests passed.
- `npm run build`: ok ("dist is free of test fixtures").
- Playwright: without a stack base URL the config exposes only the `chromium` project (shell.spec.ts). `npx playwright test
  --project=chromium`: 35 passed.

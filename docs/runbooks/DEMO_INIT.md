# Demo initialisation (DEPLOYMENT 8.3, DEP-RB-01 step 4, DEP-25)

Part of the [runbook index](README.md). The demo is synthetic data only and is initialised by one script, `scripts/demo/up.sh`. Settings are optional overrides: copy `deploy/demo/.env.example` to a gitignored `.env` in the same directory. Generated secrets, users and passwords live in `.demo/` (gitignored, mode 0700 or 0600).

## Preconditions

- A Linux Docker host with the Compose v2 plugin, `python3` (3.10 or newer), `curl` and a user that can reach the Docker daemon.
- Network access to build the images (first run takes several minutes). Port 8080 on the bind address is free.
- Judge credentials go only in the private submission form, never in the repository, logs or screenshots.

## Commands

```
scripts/demo/up.sh        # build, start, migrate, provision, wait for health
scripts/demo/check.sh     # health checks and a real login as the demo operator
```
`up.sh` runs the Compose files `deploy/compose/compose.yml` and `examples/compose.demo.yml` with the profiles `app` and `demo`. In order it:

1. creates random per-install secrets and one Dex user per demo role under `.demo/`;
2. builds and starts the stack: PostgreSQL, Temporal (schema job, server, namespace job), the migration job, API, relay, worker, gateway, egress proxy, Dex, Caddy, frontend and the synthetic example systems;
3. checks that Caddy is the only service with a published port;
4. waits for `/healthz`, `/health/ready` and the Dex discovery document;
5. provisions the workspace through `python -m relayforge.entrypoints.provisioning ensure-demo-workspace` and, when that entry point supports `--start-shadow-run`, starts the shadow run and waits (up to 300 seconds) for it to finish;
6. recreates the worker once with `RELAYFORGE_ACTIVATION_SWEEP_TENANTS` set to the demo workspace id (stored in `.demo/tenant_id`);
7. prints the URL, the users and the run id and result URL of the shadow run.

Demo-only wiring is in `examples/compose.demo.yml`, not in the base file: the worker gets `RELAYFORGE_FILE_ROOTS=example-exports=/srv/demo/exports` and the baseline script and category map; the API and worker get `evals/financial-reconciliation` read-only, and the API gets `RELAYFORGE_EVAL_THRESHOLDS_FILE`. The image build contexts exclude `examples/` and `evals/`, so the production images contain none of it. The `pg_grader` secret is mounted on the worker only. The gateway runs with no model provider key, so model calls answer `MODEL_UNAVAILABLE`.

## Expected

- Exit code 0. Exit code 3 means the stack runs and a provisioning step or the shadow run reported `NOT_AVAILABLE` or did not complete. Any other code is a failure.
- Only Caddy publishes a port, on `DEMO_BIND` (default `127.0.0.1`). On a remote host use `ssh -L 8080:127.0.0.1:8080 user@host`.

## Verification

- `scripts/demo/check.sh` exits 0. `docker compose ps` shows every long-running service healthy and the one-shots exited 0.
- The users and passwords are in `.demo/demo-users.txt`. Passwords are never printed.

## Recovery

- Run `scripts/demo/up.sh` again: secrets, users and data are kept. `scripts/demo/down.sh` stops the demo and keeps the data. Full reset: [DEMO_RESET.md](DEMO_RESET.md).

## Capacity profile

- `deploy/demo/.env.example` documents the capacity keys: one concurrent run per workspace, a small API connection pool (1 to 4), bounded event streams. They are demo starting values. Production keeps the application defaults. The measured baseline and what is still unmeasured are in [RESOURCE_MEASUREMENTS.md](../operations/RESOURCE_MEASUREMENTS.md).
- A run admitted while the workspace is at its limit is refused with HTTP 429 `QUOTA_EXCEEDED` and a `Retry-After` header. Nothing is queued without bound.

## Known limitations

- Steps that `ensure-demo-workspace` reports as `NOT_AVAILABLE` are listed by `up.sh` and must be created through the application.
- The demo roles are those in `scripts/demo/lib.sh` (`DEMO_ROLES`). An install created before a role was added keeps its old users file until it is reset.
- Telemetry (TASK-45) is not started: no OpenTelemetry package version is pinned in the TRD (ADR-08, "pin in SPK-08").

## Exercised

NO. Not run in the authoring session, which had no Docker. The `demo-up` job of `.github/workflows/ci-integration.yml` exercises it (clean clone, `up.sh`, `check.sh`, port check, footprint, backup, `down.sh` then `up.sh`).

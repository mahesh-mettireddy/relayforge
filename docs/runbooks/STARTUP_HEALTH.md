# Startup order and health checks (DEPLOYMENT section 5, D-A10)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Secrets present, config validates, images built ([INSTALL.md](INSTALL.md)).

## Commands

```
docker compose -f deploy/compose/compose.yml --profile demo up --build --wait -d
docker compose -f deploy/compose/compose.yml ps
docker compose -f deploy/compose/compose.yml logs --tail 100 temporal
docker compose -f deploy/compose/compose.yml logs --tail 100 gateway
curl -fsS http://127.0.0.1:8080/healthz
```
Order from `depends_on`: `postgres` healthy, then `temporal-schema` completes, then `temporal`. `gateway` waits for `egress-proxy`. With the `app` profile: `migrate` completes, then `api`, `relay` and `worker`. `caddy` has no `depends_on`.

## Expected

- Each service with a health check reports healthy: `postgres` (`pg_isready`), `temporal` (TCP 7233), `egress-proxy` (TCP 3128), `gateway` (`GET /health/ready` on 8081), `caddy` (`/healthz` on 8080), `api` (`GET /health/ready` on 8000, app profile).
- `gateway` stays ready with `model_available=false` when no provider key is configured.

## Verification

- `docker compose -f deploy/compose/compose.yml ps` and `docker inspect --format '{{.Name}} Restarts={{.RestartCount}}' $(docker ps -q)` show no restart loop. A readiness failure must not hide behind restarts.
- `dex`, `relay` and `worker` define no health check in the compose file, so a running state is not proof of readiness.

## Recovery

- Do not proceed while a service is unhealthy. Read its log, fix the cause, restart that service only. `restart: always` is never used for one-shot jobs.

## Known limitations

- The `api`, `relay` and `worker` entry points (`backend/src/relayforge/entrypoints/api.py`, `relay.py`, `worker.py`) contain only a docstring at the time of writing, so the `app` profile cannot start a working application yet. Steps that need them are written from DEPLOYMENT.md and cannot be run.
- `GET /health/live` is specified for `api` but no API process exists yet to serve it.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.

# Install from a fresh clone (DEP-RB-01, DEP-02, T26)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Docker Engine with Compose v2 on the host. Check `docker version` and `docker compose version`.
- Free host memory above the sum of the container memory limits plus a reserve. The limits in `deploy/compose/compose.yml` are provisional placeholders (TASK-13 has not measured them), so this runbook gives no size that is known to be enough.
- A checkout with LF line endings for shell scripts and Dockerfiles (`.gitattributes`).
- Secrets created outside the repository, see [CONFIG_SECRETS.md](CONFIG_SECRETS.md).

## Commands

```
git clone https://github.com/mahesh-mettireddy/relayforge.git
cd relayforge
docker version
docker compose version
docker info
# CI-only throwaway secrets (random, gitignored). Real demos use secrets from CONFIG_SECRETS.md.
bash scripts/ci/make_ci_secrets.sh
chmod -R a+rX .ci-secrets
docker compose -f deploy/compose/compose.yml --profile demo config --quiet
docker compose -f deploy/compose/compose.yml --profile demo config --format json | python deploy/compose/check_config.py
docker compose -f deploy/compose/compose.yml --profile demo up --build --wait -d
docker compose -f deploy/compose/compose.yml ps
```

## Expected

- `config --quiet` prints nothing and exits 0.
- `check_config.py` reports no violated network or secret invariant.
- `ps` shows `postgres`, `temporal`, `egress-proxy`, `gateway`, `dex` and `caddy` healthy. `temporal-schema` exited 0.

## Verification

- Only `caddy` publishes a port, bound to `CADDY_BIND` (default 127.0.0.1) port 8080. From outside the Compose networks no other service answers (DEP-04).
- `curl -fsS http://127.0.0.1:8080/healthz` returns HTTP 200 (the Caddyfile answers `/healthz` itself).
- The journey smoke test (T26) is not available yet. Record that it was skipped.

## Recovery

- Read the log of the unhealthy service with `docker compose -f deploy/compose/compose.yml logs <service>`. Logs must not contain secrets. Stop and report instead of editing the stack.
- Remove a failed attempt with `docker compose -f deploy/compose/compose.yml --profile demo down` (keeps the `pg-data` volume). Add `-v` only for a disposable stack, it deletes the database.

## Known limitations

- The `api`, `relay` and `worker` entry points (`backend/src/relayforge/entrypoints/api.py`, `relay.py`, `worker.py`) contain only a docstring at the time of writing, so the `app` profile cannot start a working application yet. Steps that need them are written from DEPLOYMENT.md and cannot be run.
- The `demo` profile starts `dex` and `caddy` only. The caddy upstream `api` is absent, so `/` answers 503 `upstream unavailable`.
- Docker is not installed in the session that wrote this runbook.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
